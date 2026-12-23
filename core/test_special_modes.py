"""用户态改写层的 setuid/setgid：按原版镜像还原，不看层里的权限。"""
import os
import types
import unittest
from unittest import mock

from core import log
from patches.system.macos12.impl.rootfs import userland


class Session:
    def __init__(self, answer=b"yes\n"):
        self.answer, self.commands = answer, []

    def sh(self, command, **_):
        self.commands.append(command)
        return self.answer


class SpecialModes(unittest.TestCase):
    def test_taken_from_original_image(self):
        original = {"usr/bin/login": (0o104555, 0, 0), "usr/bin/write": (0o102555, 0, 4), "bin/ls": (0o100755, 0, 0)}

        def lstat(path):                         # 权限位用假的：Windows 没有，沙盒里 chmod 也会悄悄去掉
            rel = os.path.relpath(path, "/original").replace(os.sep, "/")
            if rel not in original:
                raise FileNotFoundError(path)
            mode, uid, gid = original[rel]
            return types.SimpleNamespace(st_mode=mode, st_uid=uid, st_gid=gid)

        tree = [("/layer/usr/bin", [], ["login", "write"]), ("/layer/bin", [], ["ls"]), ("/layer", [], ["added"])]
        with mock.patch.object(userland.os, "walk", return_value=tree), mock.patch.object(userland.os, "lstat", lstat):
            self.assertEqual(userland.special_modes("/original", "/layer"),
                             [("usr/bin/login", 0, 0, 0o4555), ("usr/bin/write", 0, 4, 0o2555)])


class Restore(unittest.TestCase):
    def test_chown_before_chmod(self):
        session = Session()
        userland.restore_special_modes(session, [("usr/bin/write", 0, 4, 0o2555)])
        self.assertEqual(session.commands[0],
                         '/usr/sbin/chown 0:4 "/mnt6/usr/bin/write" && /bin/chmod 2555 "/mnt6/usr/bin/write"')
        self.assertIn("test -g", session.commands[1])

    def test_missing_bit_aborts(self):
        with mock.patch("sys.stderr"), self.assertRaises(log.Die):
            userland.restore_special_modes(Session(b""), [("usr/bin/login", 0, 0, 0o4555)])


if __name__ == "__main__":
    unittest.main()
