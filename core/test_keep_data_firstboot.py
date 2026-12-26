"""--keep-data：跳过模板铺入（避免 firmlink 遍历超时）、保住 Data 内容、异步卸载。"""
import os

os.environ.setdefault("REFRACT_DEVICE", "j81")   # core 模块导入时就绑定设备
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from core.installation import IndependentInstallation
from patches.system.macos12.impl.rootfs import firstboot
from patches.system.macos12.rootfs import macos_data

CP_TEMPLATE = "cp -Rpn /mnt6/System/Library/Templates/Data/. /mnt6/"


class FakeSsh:
    def __init__(self, same_dir=False, firmlinks="", tool_out=b"0 failed\n",
                 keep_paths=()):
        self.calls = []
        self.deployed = []
        self.same_dir = same_dir
        self.firmlinks = firmlinks
        self.tool_out = tool_out
        self.keep_paths = set(keep_paths)

    def sh(self, cmd, data=None, check=True, timeout=120):
        self.calls.append((cmd, dict(data=data, check=check, timeout=timeout)))
        if ".refract-same-dir" in cmd:
            return b"same\n" if self.same_dir else b"different\n"
        for path in self.keep_paths:
            if cmd == f'test -e "/mnt7/{path}" && echo yes || true':
                return b"yes\n"
        if cmd.startswith("cat /mnt6/usr/share/firmlinks"):
            return self.firmlinks.encode()
        if "/bin/ls -A" in cmd:
            return b"yes\n"
        if ".refract-firmlinks" in cmd:
            return self.tool_out
        return b""

    def deploy_path(self, source, dest, uid=None, gid=None, skip=()):
        self.deployed.append((source, dest, uid, gid))

    def read_tar(self, remote_path_expr):
        self.calls.append((f"read_tar {remote_path_expr}", {}))
        return b"SUDOERS-TAR"

    def deploy_tar_bytes(self, tar_bytes, dest_mnt):
        self.calls.append((f"deploy_tar_bytes {dest_mnt}", dict(data=tar_bytes)))

    def sync(self):
        self.calls.append(("sync", {}))


class FakeInstallation:
    def __init__(self):
        self.mounted = []

    def mount_system(self):
        self.mounted.append("system")

    def mount_data(self):
        self.mounted.append("data")


def _prepare(keep_data, tmp):
    pub = Path(tmp) / "id_ed25519.pub"
    key = Path(tmp) / "host_ed25519"
    pub.write_text("ssh-ed25519 AAAA test\n")
    key.write_bytes(b"KEY")
    ssh = FakeSsh()
    installation = FakeInstallation()
    ctx = mock.Mock(keep_data=keep_data, installation=installation, ssh=ssh)
    ctx.state_dir.return_value = tmp
    with mock.patch.object(firstboot, "ssh_key", return_value=str(pub)), \
            mock.patch.object(firstboot, "ssh_host_key", return_value=str(key)), \
            mock.patch.object(firstboot.oobe_keyboard, "install"), \
            mock.patch.object(firstboot.touchid_enroll, "install"), \
            mock.patch.object(firstboot.akd_identity, "install"), \
            mock.patch.object(firstboot.hwvol, "install"):
        firstboot.prepare(ctx, 3)
    return ssh, installation


class KeepDataFirstbootTests(unittest.TestCase):
    def test_fresh_install_copies_template_with_long_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            ssh, installation = _prepare(False, tmp)
            copies = [kw for cmd, kw in ssh.calls if cmd.startswith(CP_TEMPLATE)]
            self.assertEqual(len(copies), 1)
            self.assertGreaterEqual(copies[0]["timeout"], 600)
            self.assertEqual(installation.mounted, ["system"])

    def test_keep_data_skips_template_and_mounts_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            ssh, installation = _prepare(True, tmp)
            self.assertFalse(any(cmd.startswith(CP_TEMPLATE) for cmd, _ in ssh.calls))
            self.assertEqual(installation.mounted, ["system", "data"])
            cmds = [cmd for cmd, _ in ssh.calls]
            # 跳过模板后要显式备好 firmlink 目标目录，仍需写入本项目文件
            self.assertTrue(any("/mnt7/Library/LaunchDaemons" in c for c in cmds))
            self.assertTrue(any(firstboot.MOBILEASSET_PLIST in c for c in cmds))
            self.assertTrue(any(firstboot.CONSOLE_PLIST in c for c in cmds))
            self.assertTrue(any(dest.endswith("/authorized_keys") for _, dest, *_ in ssh.deployed))


class MacosDataSameDirTests(unittest.TestCase):
    def _apply(self, same_dir=False, keep_data=False, keep_paths=()):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "userland" / "private").mkdir(parents=True)
            ssh = FakeSsh(same_dir=same_dir, firmlinks="/private\tprivate\n",
                          keep_paths=keep_paths)
            ctx = mock.Mock(dry_run=False, keep_data=keep_data, ssh=ssh,
                            installation=FakeInstallation())
            ctx.mount_userland.return_value = str(root / "userland")
            with mock.patch("patches.lib.systembag.ensure_systembag"), \
                    mock.patch("patches.system.macos12.impl.rootfs.data_volume.build_firmlinks",
                               return_value=root / "tool"), \
                    mock.patch("patches.system.macos12.impl.rootfs.data_volume.build",
                               return_value=(root / "layer", [])):
                macos_data.MacosData().apply(ctx)
            return ssh

    def test_same_dir_mark_does_not_wipe_data(self):
        ssh = self._apply(same_dir=True)
        self.assertFalse(any("/bin/cp -Rp" in cmd or "/bin/rm -rf" in cmd for cmd, _ in ssh.calls))

    def test_different_dirs_still_moved(self):
        ssh = self._apply(same_dir=False)
        self.assertTrue(any("/bin/cp -Rp" in cmd for cmd, _ in ssh.calls))
        self.assertTrue(any("/bin/rm -rf" in cmd for cmd, _ in ssh.calls))

    def test_unconfirmable_same_dir_aborts_before_rm(self):
        class DieSsh(FakeSsh):
            def sh(self, cmd, data=None, check=True, timeout=120):
                if ".refract-same-dir" in cmd:
                    return b"error\n"
                return super().sh(cmd, data=data, check=check, timeout=timeout)

        ssh = DieSsh(same_dir=False, firmlinks="/private\tprivate\n")
        root = Path(tempfile.mkdtemp())
        (root / "userland" / "private").mkdir(parents=True)
        ctx = mock.Mock(dry_run=False, keep_data=False, ssh=ssh,
                        installation=FakeInstallation())
        ctx.mount_userland.return_value = str(root / "userland")
        with mock.patch("patches.lib.systembag.ensure_systembag"), \
                mock.patch("patches.system.macos12.impl.rootfs.data_volume.build_firmlinks",
                           return_value=root / "tool"), \
                mock.patch("patches.system.macos12.impl.rootfs.data_volume.build",
                           return_value=(root / "layer", [])):
            with self.assertRaises(SystemExit):
                macos_data.MacosData().apply(ctx)
        self.assertFalse(any("/bin/rm -rf" in cmd for cmd, _ in ssh.calls))

    def test_keep_data_restores_sudoers_after_move(self):
        paths = ("private/etc/sudoers", "private/etc/sudoers.d",
                 "private/var/db/dslocal/nodes/Default", "private/var/db/.AppleSetupDone")
        ssh = self._apply(same_dir=False, keep_data=True, keep_paths=paths)
        cmds = [cmd for cmd, _ in ssh.calls]
        read_at = cmds.index("read_tar -C /mnt7 " + " ".join(paths))
        restore_at = next(i for i, c in enumerate(cmds) if c.startswith("deploy_tar_bytes /mnt7"))
        copy_at = next(i for i, c in enumerate(cmds) if "/bin/cp -Rp" in c)
        wipe_at = next(i for i, c in enumerate(cmds) if "/bin/rm -rf" in c)
        self.assertLess(read_at, copy_at)
        self.assertGreater(restore_at, wipe_at)
        restore_kw = ssh.calls[restore_at][1]
        self.assertEqual(restore_kw["data"], b"SUDOERS-TAR")

    def test_skip_move_does_not_rewrite_sudoers(self):
        ssh = self._apply(same_dir=True, keep_data=True,
                          keep_paths=("private/etc/sudoers",))
        self.assertTrue(any("read_tar" in cmd for cmd, _ in ssh.calls))
        self.assertFalse(any("deploy_tar_bytes" in cmd for cmd, _ in ssh.calls))

    def test_fresh_install_does_not_touch_sudoers_backup(self):
        ssh = self._apply(same_dir=False, keep_data=False,
                          keep_paths=("private/etc/sudoers",))
        self.assertFalse(any("read_tar" in cmd or "deploy_tar_bytes" in cmd for cmd, _ in ssh.calls))


class CloseAsyncUnmountTests(unittest.TestCase):
    def test_unmount_is_backgrounded_with_short_timeout(self):
        ssh = FakeSsh()
        installation = IndependentInstallation(mock.Mock(ssh=ssh))
        installation.mounted.append("/mnt6")
        installation.close()
        self.assertEqual(installation.mounted, [])
        umounts = [(cmd, kw) for cmd, kw in ssh.calls if "umount" in cmd]
        self.assertEqual(len(umounts), 1)
        cmd, kw = umounts[0]
        self.assertIn("setsid", cmd)
        self.assertIn("&", cmd)
        self.assertLessEqual(kw["timeout"], 10)


if __name__ == "__main__":
    unittest.main()
