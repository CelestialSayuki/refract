"""macOS 11 的 disks.sh：别的系统的卷没锁好就绝不打开 diskarbitrationd。命令都用假的，不碰真磁盘。"""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "patches/device/s5l8960x/macos11/rootfs/startup/disks.sh"
UUID = "0000000{}-1111-2222-3333-444444444444"


class Disks(unittest.TestCase):
    def run_script(self, volumes=(1, 2, 7), uuid=True, automount="true", mounted="", fstab="", writable=True):
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            for name in ("bin", "dev"):
                (work / name).mkdir()
            for number in volumes:
                (work / f"dev/disk0s1s{number}").touch()
            (work / "dev/disk0s2").touch()
            tools = {
                "mount": f'echo "{work}/dev/disk0s1s7 on / (apfs, local)"; {mounted.replace("DEV", str(work / "dev")) or ":"}',
                "umount": f'echo "umount $1" >> {work}/log',
                "launchctl": f'echo "launchctl $1" >> {work}/log',
                "chown": ":", "sync": ":", "sleep": "/bin/sleep 0.01",
                "PlistBuddy": f'case "$2" in Add*) touch "$3";; *) echo {automount};; esac',
                "apfs.util": f'n=${{2##*s}}; {"echo " + UUID.format("$n") if uuid else "echo error"}',
            }
            for name, body in tools.items():
                (work / "bin" / name).write_text(f"#!/bin/sh\n{body}\n")
                (work / "bin" / name).chmod(0o755)
            text = SCRIPT.read_text()
            for old, new in (("/dev/disk*s*s*)", f"{work}/dev/disk*s*s*)"), ("/usr/libexec/PlistBuddy", f"{work}/bin/PlistBuddy"),
                             ("/System/Library/Filesystems/apfs.fs/Contents/Resources/apfs.util", f"{work}/bin/apfs.util"),
                             ("P=/Library/Preferences/SystemConfiguration", f"P={work}"), ("T=/etc/fstab", f"T={work}/fstab"),
                             ("SECONDS+40", "SECONDS+1")):
                self.assertIn(old, text)
                text = text.replace(old, new)
            if fstab or not writable:
                (work / "fstab").write_text(fstab)
            if not writable:
                (work / "fstab").chmod(0o444)
            done = subprocess.run(["/bin/sh", "-c", text], capture_output=True, text=True, env={**os.environ, "PATH": f"{work}/bin:/usr/bin:/bin"})
            log = (work / "log").read_text() if (work / "log").exists() else ""
            table = (work / "fstab").read_text() if (work / "fstab").exists() else ""
            return done.returncode, log, table

    def test_locks_every_other_volume(self):
        code, log, table = self.run_script()
        self.assertEqual((code, log), (0, "launchctl bootstrap\n"))
        self.assertEqual(table, "".join(f"UUID={UUID.format(n)} none apfs ro,noauto\n" for n in (1, 2)))

    def test_does_not_repeat_lines(self):
        line = f"UUID={UUID.format(1)} none apfs ro,noauto\n"
        self.assertEqual(self.run_script(volumes=(1, 7), fstab=line)[2], line)

    def test_refuses(self):
        mounted = 'echo "DEV/disk0s1s1 on /Volumes/iOS (apfs)"'
        for case in (dict(uuid=False), dict(automount="false"), dict(mounted=mounted)):
            code, log, _ = self.run_script(**case)
            self.assertEqual((code, log), (1, ""), case)

    @unittest.skipIf(os.geteuid() == 0, "root 不受只读权限限制")
    def test_refuses_when_fstab_is_read_only(self):
        self.assertEqual(self.run_script(writable=False)[:2], (1, ""))


if __name__ == "__main__":
    unittest.main()
