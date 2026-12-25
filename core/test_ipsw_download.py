"""IPSW 下载：续传、核对、改名、只认 Apple 地址。网络换成 urllib 里的假传输层和几百 KB 的假文件，不联网、不监听端口。"""
import email.message
import hashlib
import io
import os
import plistlib
import re
import tempfile
import threading
import unittest
import urllib.request
import urllib.response
import zipfile
from unittest import mock

os.environ.setdefault("REFRACT_DEVICE", "n56")   # core.context 导入时就绑定设备
from core import context, ipsw_download, log
from ports.ipsw_sources import SOURCES

DATA = os.urandom(300_000)
SHA256 = hashlib.sha256(DATA).hexdigest()


BASE = "https://updates.cdn-apple.com"


class FakeCdn(urllib.request.HTTPSHandler):
    """代替真正的 HTTPS 连接；重定向和错误码仍由 urllib 处理。"""

    def __init__(self):
        super().__init__()
        self.data, self.resume, self.redirect = DATA, True, None
        self.status, self.cut, self.ranges = [], [], []

    def https_open(self, request):
        wanted = request.get_header("Range")
        self.ranges.append(wanted)
        if request.selector == "/redirect":
            return self.answer(request, 302, b"", {"Location": self.redirect})
        if self.status:
            return self.answer(request, self.status.pop(0), b"", {})
        start, headers = 0, {}
        if wanted and self.resume:
            start = int(re.match(r"bytes=(\d+)-", wanted)[1])
            headers["Content-Range"] = f"bytes {start}-{len(self.data) - 1}/{len(self.data)}"
        body = self.data[start:]
        if self.cut:                         # 只发一截就断开
            body = body[:self.cut.pop(0)]
        return self.answer(request, 206 if headers else 200, body, headers)

    @staticmethod
    def answer(request, status, body, headers):
        message = email.message.Message()
        for key, value in headers.items():
            message[key] = value
        response = urllib.response.addinfourl(io.BytesIO(body), message, request.full_url, status)
        response.msg = str(status)
        return response


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.server = FakeCdn()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = os.path.join(tmp.name, "ipsw", "Fake_Restore.ipsw")
        self.part = self.dest + ".part"
        for patch in (mock.patch.object(ipsw_download, "_opener", lambda: urllib.request.build_opener(
                          ipsw_download._Redirect, self.server)),
                      mock.patch.object(ipsw_download, "RETRY_DELAY", 0)):
            patch.start()
            self.addCleanup(patch.stop)

    def fetch(self, path="/file", **kw):
        ipsw_download.fetch(self.dest, BASE + path, **{"sha256": SHA256, "size": len(DATA), **kw})

    def write(self, path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as out:
            out.write(data)

    def read(self, path):
        with open(path, "rb") as stream:
            return stream.read()

    def assertDownloaded(self):
        self.assertEqual(self.read(self.dest), DATA)
        self.assertFalse(os.path.exists(self.part))

    def assertRefused(self, *args, **kw):
        with self.assertRaises(log.Die):
            self.fetch(*args, **kw)
        self.assertFalse(os.path.exists(self.dest))

    def test_plain_download(self):
        self.fetch()
        self.assertDownloaded()

    def test_resumes_previous_run_and_broken_connections(self):
        self.write(self.part, DATA[:1000])
        self.server.cut = [5000, 7000]
        self.fetch()
        self.assertDownloaded()
        self.assertEqual(self.server.ranges, ["bytes=1000-", "bytes=6000-", "bytes=13000-"])

    def test_server_without_range_restarts(self):
        self.write(self.part, b"x" * 1000)
        self.server.resume = False
        self.fetch()
        self.assertDownloaded()

    def test_complete_part_needs_no_request(self):
        self.write(self.part, DATA)
        self.fetch()
        self.assertDownloaded()
        self.assertEqual(self.server.ranges, [])

    def test_range_not_satisfiable_restarts(self):
        self.write(self.part, DATA[:1000])
        self.server.status = [416]
        self.fetch()
        self.assertDownloaded()
        self.assertEqual(self.server.ranges, ["bytes=1000-", None])

    def test_mismatch_is_discarded_and_next_run_starts_over(self):
        self.write(self.part, b"x" * 1000)
        self.assertRefused()
        self.assertEqual(os.path.getsize(self.part), 0)
        self.fetch()
        self.assertDownloaded()

    def test_oversized_answer_is_discarded(self):
        self.server.data = DATA + b"more"
        self.assertRefused()
        self.assertEqual(os.path.getsize(self.part), 0)

    def test_gives_up_but_keeps_part(self):
        self.write(self.part, DATA[:1000])
        self.server.status = [503] * 99
        self.assertRefused()
        self.assertEqual(len(self.server.ranges), ipsw_download.RETRIES)
        self.assertEqual(self.read(self.part), DATA[:1000])

    def test_missing_file_is_not_retried(self):
        self.server.status = [404] * 99
        self.assertRefused()
        self.assertEqual(len(self.server.ranges), 1)

    def test_no_space(self):
        with mock.patch.object(ipsw_download.shutil, "disk_usage", return_value=mock.Mock(free=1000)):
            self.assertRefused()
        self.assertEqual(self.server.ranges, [])

    def test_existing_file_untouched(self):
        self.write(self.dest, b"user file")
        self.fetch()
        self.assertEqual(self.read(self.dest), b"user file")
        self.assertFalse(os.path.exists(self.part))
        self.assertEqual(self.server.ranges, [])

    def test_two_at_once_download_once(self):
        threads = [threading.Thread(target=self.fetch) for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertDownloaded()
        self.assertEqual(self.server.ranges, [None])

    def test_redirect(self):
        self.server.redirect = BASE + "/file"
        self.fetch("/redirect")
        self.assertDownloaded()

    def test_redirect_elsewhere_refused(self):
        for url in ("https://example.org/file", BASE.replace("https", "http") + "/file"):
            with self.subTest(url):
                self.server.redirect, self.server.ranges = url, []
                self.assertRefused("/redirect")
                self.assertEqual(len(self.server.ranges), 1)


class SourceTests(unittest.TestCase):
    def test_real_opener_checks_redirects(self):
        self.assertTrue(any(isinstance(h, ipsw_download._Redirect) for h in ipsw_download._opener().handlers))

    def test_only_apple_https(self):
        for url in ("https://updates.cdn-apple.com/a.ipsw", "https://secure-appldnld.apple.com/a.ipsw"):
            self.assertTrue(ipsw_download.allowed(url), url)
        for url in ("http://updates.cdn-apple.com/a.ipsw", "https://evil-apple.com/a.ipsw",
                    "https://apple.com.example.org/a.ipsw", "https://updates.cdn-apple.com@example.org/a.ipsw"):
            self.assertFalse(ipsw_download.allowed(url), url)

    def test_table(self):
        for name, source in SOURCES.items():
            with self.subTest(name):
                self.assertTrue(ipsw_download.allowed(source["url"]))
                self.assertTrue(source["url"].endswith("/" + name))
                self.assertRegex(source["sha256"], r"^[0-9a-f]{64}$")
                self.assertGreater(source["size"], 1 << 30)


class ContextTests(unittest.TestCase):
    """ipsw_input：缺了才下，用户指定的路径和 dry-run 不下。"""
    NAME = "Fake_1.0_1A1_Restore.ipsw"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.fetch = mock.Mock(side_effect=lambda path, **_: self.make(path))
        for patch in (mock.patch.object(context, "IPSW_DIR", self.dir),
                      mock.patch.dict(context.SOURCES, {self.NAME: {"url": "u", "sha256": "0" * 64, "size": 1}}),
                      mock.patch.object(ipsw_download, "fetch", self.fetch),
                      mock.patch.dict(os.environ, {"REFRACT_DOWNLOAD_IPSW": "1"})):
            patch.start()
            self.addCleanup(patch.stop)

    def make(self, path):
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("Restore.plist", plistlib.dumps({"ProductBuildVersion": "1A1"}))

    def context(self, name=NAME, **kw):
        ctx = context.Context({"name": "fake", "source_profiles": {"n66": {"build": "1A1", "ipsw": name}}},
                              workdir=os.path.join(self.dir, "work"), **kw)
        return ctx

    def test_missing_is_fetched(self):
        path = os.path.join(self.dir, self.NAME)
        self.assertEqual(self.context().ipsw_input("n66"), path)
        self.fetch.assert_called_once_with(path, url="u", sha256="0" * 64, size=1)

    def test_not_confirmed_is_not_downloaded(self):
        with mock.patch.object(ipsw_download, "confirmed", return_value=False), self.assertRaises(log.Die):
            self.context().ipsw_input("n66")
        self.fetch.assert_not_called()

    def test_existing_is_kept_with_warning(self):
        self.make(os.path.join(self.dir, self.NAME))
        with mock.patch.object(log, "warn") as warn:
            self.context().ipsw_input("n66")
        self.fetch.assert_not_called()
        warn.assert_called_once()

    def test_custom_path_dry_run_and_unknown_file(self):
        custom = self.context()
        custom.set_ipsw_input("n66", os.path.join(self.dir, "mine.ipsw"))
        for ctx in (custom, self.context(dry_run=True), self.context("Unknown_Restore.ipsw")):
            with self.assertRaises(log.Die):
                ctx.ipsw_input("n66")
        self.fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
