"""HTTP 服务：标准库实现，默认只监听本机。

防护：页面里嵌一个每次启动随机生成的 token，POST 必须带回来，且只收同源的 JSON；
Host 头只认白名单，防 DNS rebinding（恶意域名解析到本机时，浏览器带的 Host 是那个域名）。
"""
import argparse
import hmac
import ipaddress
import json
import mimetypes
import os
import secrets
import sys
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from web import about, cache, commands, devices, firmware, systems
from web.paths import REPO
from web.runner import RUNNER

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
LOGO = os.path.join(REPO, "docs", "assets", "logo.png")
TOKEN = secrets.token_urlsafe(32)
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
LISTEN = {"host": "127.0.0.1", "port": 8756}        # main() 按参数填写
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("font/woff2", ".woff2")


def _is_ip(name):
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def host_allowed(header):
    """- 回环名一律放行，不比端口：ssh -L 等转发后浏览器看到的端口会变；
    - --host 指定的值：主机名和端口都要对上；
    - --host 是 0.0.0.0 / :: 时放行端口对得上的 IP：DNS rebinding 要靠域名，用 IP 直连不受影响。"""
    try:
        url = urlparse("//" + (header or "").strip())
        name, port = url.hostname, url.port or 80
    except ValueError:
        return False
    if name in LOOPBACK:
        return True
    listen = LISTEN["host"].strip("[]").lower()
    if not name or port != LISTEN["port"]:
        return False
    return _is_ip(name) if listen in ("0.0.0.0", "::") else name == listen


def api_log(query):
    lines, off = RUNNER.since(int(query.get("off", 0)))
    running = RUNNER.running()
    return {"lines": lines, "off": off, "running": running, "started": RUNNER.started if running else 0,
            "ask": RUNNER.question if running else None,
            "session_identified": systems.identified_now()}


def api_stop(_body):
    RUNNER.stop()
    return {"ok": True}


def api_answer(body):
    return {"ok": RUNNER.answer(body.get("id"), bool(body.get("yes")))}


def api_targets(_query):
    from core import target
    return target.names()


GET = {
    "/api/device": lambda q: devices.current(),
    "/api/targets": api_targets,
    "/api/features": lambda q: systems.features(q.get("target", "n56-ios13")),
    "/api/log": api_log,
    "/api/slots": lambda q: systems.systems_payload(),
    "/api/about": about.info,
    "/api/firmware": firmware.listing,
    "/api/cache": cache.listing,
}
POST = {
    "/api/run": commands.run_stage,             # 跑一个阶段
    "/api/slots/run": commands.run_action,      # 系统与分区、LLB 的设备操作
    "/api/stop": api_stop,
    "/api/answer": api_answer,
    "/api/systems/new": systems.new,
    "/api/systems/update": systems.update,
    "/api/firmware/get": firmware.get,
    "/api/firmware/verify": firmware.verify,
    "/api/firmware/cancel": firmware.cancel,
    "/api/firmware/delete": firmware.delete,
    "/api/cache/delete": cache.delete,
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, data, ctype="application/json; charset=utf-8", **headers):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(code)
        for key, value in {"Content-Type": ctype, "Content-Length": len(data),
                           "Cache-Control": "no-cache", **headers}.items():
            self.send_header(key, str(value))
        self.end_headers()
        self.wfile.write(data)

    def _call(self, fn, arg):
        """出错带原因返回，页面原样显示；不在预料之中的（不是参数不对、core 的 die）另外打印堆栈。"""
        try:
            result = fn(arg)
        except (Exception, SystemExit) as exc:
            if not isinstance(exc, (ValueError, SystemExit)):
                traceback.print_exc()
            result = {"ok": False, "error": getattr(exc, "message", None) or str(exc)}
        self._send(200, result)

    def do_GET(self):
        if not host_allowed(self.headers.get("Host")):
            return self._send(403, {"error": "forbidden host"})
        url = urlparse(self.path)
        if url.path in GET:
            return self._call(GET[url.path], {k: v[0] for k, v in parse_qs(url.query).items()})
        if url.path == "/volumes":              # 旧的独立页面，已并入主页面
            return self._send(302, b"", Location="/#volumes")
        self._static(url.path)

    def _static(self, path):
        file = LOGO if path == "/logo.png" else os.path.realpath(os.path.join(STATIC, path.lstrip("/") or "index.html"))
        if file != LOGO and not file.startswith(STATIC + os.sep) or not os.path.isfile(file):
            return self._send(404, {"error": "not found"})
        with open(file, "rb") as f:
            data = f.read()
        if file.endswith("index.html"):
            data = (data.replace(b"%TOKEN%", TOKEN.encode())
                    .replace(b"%SUDO%", b"1" if commands.NEEDS_SUDO else b""))
        ctype = mimetypes.guess_type(file)[0] or "application/octet-stream"
        self._send(200, data, ctype + ("; charset=utf-8" if ctype.startswith("text/") else ""))

    def _post_allowed(self):
        host, origin = self.headers.get("Host") or "", self.headers.get("Origin")
        return (host_allowed(host)
                and (origin is None or origin.lower() == "http://" + host.strip().lower())
                and self.headers.get_content_type() == "application/json"
                and hmac.compare_digest(self.headers.get("X-Refract-Token") or "", TOKEN))

    def do_POST(self):
        if not self._post_allowed():
            return self._send(403, {"error": "forbidden"})
        handler = POST.get(urlparse(self.path).path)
        if not handler:
            return self._send(404, {"error": "not found"})
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self._call(handler, json.loads(body or b"{}"))


def main():
    if "--demo" in sys.argv:
        from web import demo
        demo.install()
    devices.init(sys.argv)
    ap = argparse.ArgumentParser(description="Refract 本地网页界面")
    ap.add_argument("--port", type=int, default=8756)
    ap.add_argument("--host", default="127.0.0.1",
                    help="默认 127.0.0.1；Host 头只认回环名和这里给的值（0.0.0.0 / :: 时认 IP 直连），仍需页面 token")
    ap.add_argument("--device", help="固定操作这台设备；不给就跟着连接的设备走")
    ap.add_argument("--demo", action="store_true", help="演示数据：不碰设备、串口和本机记录")
    args = ap.parse_args()
    LISTEN.update(host=args.host, port=args.port)
    if args.host not in LOOPBACK:
        print(f"⚠ 监听在非回环地址 {args.host}：同一网络里能打开页面的人都能操作设备")
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    host = f"[{args.host}]" if ":" in args.host else args.host
    url = f"http://{host}:{args.port}"
    print(f"Refract GUI: {url}  (Ctrl-C 退出)")
    if not args.demo:
        from web.serial_tap import SerialTap
        SerialTap().start()
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n退出。")
