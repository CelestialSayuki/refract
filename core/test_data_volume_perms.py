"""Data 卷 firmlink 目录：属主/权限不能被 cp -Rp 盖回源目录的值；认不清是不是同一个目录时不搬不删。"""
import contextlib
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from core import log
from patches.system.macos12.rootfs import data_volume
from patches.system.macos12.rootfs.data_volume import DataVolume, FIRMLINKS, TEMPLATE, TOOL


class Session:
    manifest = b"/Applications\tApplications\n"

    def __init__(self, where=b"different\n", summary=b"firmlinks: 1 set, 0 failed\n"):
        self.where = where                      # src 和 dst 是不是同一个目录
        self.summary = summary
        self.differ = b""
        self.commands = []
        self.deployed = []

    def sh(self, command, check=True, timeout=None):
        self.commands.append(command)
        if command == f"cat {FIRMLINKS}":
            return self.manifest
        if command.startswith('touch "'):
            return self.where
        if command.startswith(('test -d "/mnt6/Applications"', f'test -d "{TEMPLATE}/Applications"')):
            return b"yes\n"
        if command.startswith(f"{TOOL} --compare"):
            return self.differ
        if command.startswith(f"chmod 755 {TOOL} &&"):
            return self.summary
        if command.startswith("cd \"") and "echo \"$p\"" in command:
            return b""
        return b""

    def deploy_path(self, *args, **kwargs):
        self.deployed.append((args, kwargs))

    def sync(self):
        pass


class DataVolumeDirectoryPermissions(unittest.TestCase):
    def apply(self, session, keep_data=False, in_image=False):
        with tempfile.TemporaryDirectory() as tmp:
            mac = Path(tmp) / "macos"
            origin = mac / "Applications"
            origin.mkdir(parents=True)
            (mac / "usr/share").mkdir(parents=True)
            (mac / "usr/share/firmlinks").write_text("/Applications\tApplications\n")
            os.chmod(origin, 0o775)
            expected = os.stat(origin)

            ctx = types.SimpleNamespace(
                t={"firmlinks_in_image": in_image, "mounts": {"system_b": 3}},
                installation=types.SimpleNamespace(mount_system=lambda: None,
                                                   mount_data=lambda: None),
                ssh=session,
                data_mount="/mnt7",
                keep_data=keep_data,
                mount_userland=lambda: str(mac),
            )
            with mock.patch("patches.lib.keys.systembag.ensure_systembag"), \
                    mock.patch.object(data_volume.keep_data, "open_root", lambda ctx: contextlib.nullcontext()), \
                    mock.patch.object(data_volume, "build_firmlinks", return_value="tool"), \
                    mock.patch.object(data_volume, "build", return_value=("layer", None)):
                DataVolume().apply(ctx)
        return expected

    def test_prebuilt_links_checked_before_moving(self):
        session = Session(summary=b"firmlinks: 1 verified, 0 failed\n")
        self.apply(session, in_image=True)
        helper, = [c for c in session.commands if c.startswith(f"chmod 755 {TOOL} &&")]
        self.assertIn(" --verify", helper)
        self.assertLess(session.commands.index(helper),
                        next(i for i, c in enumerate(session.commands) if "/mnt7/" in c))

    def test_missing_links_set_on_raw_device(self):
        """System 是逐个文件写的、镜像里没有 firmlink：搬完再卸卷离线设，最后核对。"""
        session, order = Session(), []
        answers = iter([b"firmlinks: 0 verified, 1 failed\n", b"firmlinks: 1 verified, 0 failed\n"])
        sh = session.sh

        def answer(command, **kw):
            sh(command)
            order.extend(word for word in ("--verify", "--move", "--mark", "--raw") if word in command)
            return next(answers) if "--verify" in command else b"firmlinks: 1 marked, 0 failed\n" if "--mark" in command \
                else "firmlinks: 1 set, 0 failed（改了 2 块）\n".encode() if "--raw" in command else sh(command)
        session.sh = answer
        with mock.patch.object(data_volume, "Apfs") as apfs:
            apfs.return_value.unmount_all.side_effect = lambda: order.append("unmount")
            self.apply(session, in_image=True)
        self.assertEqual(order, ["--verify", "--move", "--mark", "unmount", "--raw", "--verify"])
        self.assertIn("--raw /dev/rdisk0s1 3", next(c for c in session.commands if "--raw" in c))

    def test_stale_image_stops_before_data_changes(self):
        for summary in (b"firmlinks: 0 verified, 18 failed\n", b"firmlinks: 0 verified, 0 failed\n",
                        b"firmlinks: 2 verified, 0 failed\n", b""):
            session = Session(summary=summary)
            with self.subTest(summary=summary), self.assertRaises(log.Die):
                self.apply(session, in_image=True)
            self.assertFalse(any("/mnt7/" in c or "rm -rf" in c for c in session.commands))

    def test_ten_failures_are_not_zero(self):
        with self.assertRaises(log.Die):
            self.apply(Session(summary=b"firmlinks: 8 set, 10 failed\n"))

    def test_stale_manifest_stops_even_with_matching_count(self):
        session = Session(summary=b"firmlinks: 1 verified, 0 failed\n")
        session.manifest = b"/Applications\tOther\n"
        with self.assertRaises(log.Die):
            self.apply(session, in_image=True)
        self.assertEqual(session.commands, [f"cat {FIRMLINKS}"])

    def test_sources_kept_when_copy_differs(self):
        session = Session()
        session.differ = b"/refract.plist\nrc=1\n"
        with self.assertRaises(log.Die):
            self.apply(session, keep_data=True)
        self.assertFalse(any('cd "/mnt6/Applications"' in c and "rm -rf" in c for c in session.commands))
        self.assertFalse(any("--move" in c for c in session.commands))         # Data 上的旧文件也没动

    def test_staged_copy_checked_then_swapped_in(self):
        session = Session()
        self.apply(session, keep_data=True)
        staging = f"/mnt7/{data_volume.STAGING}"
        steps = (f'/bin/cp -Rp "/mnt6/Applications/." "{staging}/"', f'{TOOL} --compare "/mnt6/Applications" "{staging}"',
                 f'{TOOL} --move "{staging}" "/mnt7/Applications"', f'{TOOL} --compare "/mnt6/Applications" "/mnt7/Applications"',
                 'cd "/mnt6/Applications" && for p in * .[!.]* ..?*; do { [ -e "$p" ] || [ -L "$p" ]; } || continue; /bin/rm -rf')
        where = [next(i for i, c in enumerate(session.commands) if text in c) for text in steps]
        self.assertEqual(where, sorted(where))

    def test_user_launchd_choices_survive(self):
        for keep in (False, True):
            session = Session()
            with mock.patch.object(data_volume, "USER_OWNED", ("/Applications/disabled.plist",)):
                self.apply(session, keep_data=keep)
            self.assertEqual(any('rm -f "/mnt6/Applications/disabled.plist"' in c for c in session.commands), keep)

    def clear(self, summary, in_image=False):
        session = Session(summary=summary)
        sh = session.sh
        session.sh = lambda c, **kw: (sh(c), b"yes\n")[1] if c.startswith("test -s") else sh(c)
        ctx = types.SimpleNamespace(t={"firmlinks_in_image": in_image}, ssh=session)
        with mock.patch.object(data_volume, "build_firmlinks", return_value="tool"):
            return data_volume.clear_firmlinks(ctx), session

    def test_firmlinks_cleared_before_rerun(self):
        count, session = self.clear(b"firmlinks: 17 cleared, 0 failed\n")
        self.assertEqual(count, 17)
        self.assertTrue(any(" --clear" in c for c in session.commands))
        self.assertEqual(self.clear(b"firmlinks: 0 cleared, 0 failed\n")[0], 0)   # 新写的 System
        count, session = self.clear(b"", in_image=True)
        self.assertEqual((count, session.commands), (0, []))

    def test_failed_clear_stops(self):
        for summary in (b"firmlinks: 16 cleared, 1 failed\n", b""):
            with self.subTest(summary=summary), self.assertRaises(log.Die):
                self.clear(summary)

    def test_attributes_restored_after_copy(self):
        session = Session()
        expected = self.apply(session)
        copied = next(i for i, c in enumerate(session.commands) if "/bin/cp -Rp" in c)
        restored = f'/usr/sbin/chown {expected.st_uid}:{expected.st_gid} "/mnt7/Applications" && ' \
                   f'/bin/chmod 775 "/mnt7/Applications"'
        after = [c for c in session.commands[copied + 1:] if "Applications" in c]
        self.assertIn(restored, after)

    def test_template_only_fills_gaps_in_new_data(self):
        for keep in (False, True):
            session = Session()
            self.apply(session, keep)
            copies = [c.split("/bin/cp ")[1].split(" 2>")[0] for c in session.commands if "/bin/cp " in c]
            template = [] if keep else [f'-Rpn "{TEMPLATE}/Applications/." "/mnt7/Applications/"']
            self.assertEqual(copies, [f'-Rp "/mnt6/Applications/." "/mnt7/{data_volume.STAGING}/"', *template])
            self.assertFalse([c for c in session.commands if "rm -rf" in c and TEMPLATE in c])

    def test_nothing_moved_unless_known_to_be_another_directory(self):
        for where in (b"same\n", b""):
            session = Session(where)
            try:
                self.apply(session)
            except log.Die:
                self.assertEqual(where, b"")
            self.assertFalse([c for c in session.commands if "/bin/cp -Rp" in c or "rm -rf" in c])


if __name__ == "__main__":
    unittest.main()
