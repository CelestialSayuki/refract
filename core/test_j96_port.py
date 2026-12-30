"""J96 / J97（iPad mini 4）的离线端口配置和内核地址换算。换算那几项要本地有两个 15.8.8 内核，没有就跳过。"""
import importlib
import unittest
from types import SimpleNamespace

from core import bootlogo, firmware, target
from patches.lib.kernel.same_build import locator
from patches.lib.devicetree import pack, parse, props
from patches.shared.dt import memory_thresholds
from patches.system.macos12.dt import bluetooth_uart, smart_cover, soc_identity
from patches.system.macos12.kc import kc_sites, xnu_sites
from patches.system.macos12.rootfs import ipados
from ports.ipsw_sources import ipsw_for

KERNELS = [firmware.ROOT / f"{board}-19H422/kernel.raw" for board in ("j81", "j96")]


class J96PortTests(unittest.TestCase):
    def test_targets(self):
        for board, product, slices in (("j96", "iPad5,1", 5), ("j97", "iPad5,2", 6)):
            t = target.load(f"{board}-macos12")
            self.assertEqual((t["device"]["model"], t["device"]["product"]), (f"{board}ap", product))
            self.assertEqual((t["device"]["soc"], t["gpu_source"], len(t["slices"])), ("t7000", board, slices))
            self.assertEqual(t["derived"]["kernel"], f"{board}-19H422/KernelCache")
            self.assertTrue(t["experimental"])
            self.assertEqual(ipsw_for(board, "19H422"), ipsw_for("j81", "19H422"))
            self.assertTrue(bootlogo.art_path(board).endswith("1536x2048.png"))

    def test_iphone_with_the_same_chip_is_another_model(self):
        """iPhone 6 的 CPID 也是 0x7000：核对型号才分得开。"""
        self.assertEqual(len({target.device(name)["model"] for name in ("j96", "j97", "n56", "n61")}), 4)

    def test_only_air2_uses_the_reference_kernel(self):
        for board, moved in (("j81", False), ("j82", False), ("j96", True), ("j97", True)):
            self.assertEqual("kernel_reference" in target.load(f"{board}-macos12"), moved)

    def test_each_chip_has_its_gpu_driver_sites(self):
        seen = []
        for board in ("j81", "j96"):
            t = target.load(f"{board}-macos12")
            sites = importlib.import_module(t["agx_sites"])
            self.assertEqual(set(sites.SELECTORS.values()), ipados.KERNEL_PASSTHROUGH)
            self.assertEqual(len(sites.SELECTORS), 25)
            seen.append((set(sites.SELECTORS), ipados.agx_driver(SimpleNamespace(t=t))))
        self.assertFalse(seen[0][0] & seen[1][0])
        self.assertEqual(seen[1][1], "/System/Library/Extensions/AGXMetalA8.bundle/AGXMetalA8")
        self.assertIn(seen[1][1], ipados.libraries(SimpleNamespace(t=t)))

    def test_device_tree_steps_stop_on_the_wrong_board(self):
        node = lambda name, *items: [{"name": "name", "length": len(name) + 1, "flags": 0, "value": name}, *items]
        cpus = lambda count: node("device-tree", node("product"), node("chosen"), node("cpus", *(node(f"cpu{i}") for i in range(count))),
                                  node("arm-io", node("uart3", node("debug"))))
        ctx = SimpleNamespace(t={"device": target.device("j96")})
        soc_identity.SocIdentity().edit(ctx, cpus(2))
        with self.assertRaises(ValueError):
            soc_identity.SocIdentity().edit(ctx, cpus(3))
        with self.assertRaises(ValueError):
            bluetooth_uart.BluetoothUART().edit(ctx, cpus(2))

    def test_memory_thresholds(self):
        named = lambda name, *items: [{"name": "name", "length": len(name) + 1, "flags": 0, "value": name}, *items]
        defaults = named("defaults")
        tree = named("device-tree", defaults)
        memory_thresholds.MemoryThresholds().edit(None, tree)
        self.assertEqual({k: v for k, v in props(defaults).items() if k != "name"}, memory_thresholds.THRESHOLDS)
        with self.assertRaises(ValueError):
            memory_thresholds.MemoryThresholds().edit(None, tree)

    def test_smart_cover_sensors_are_dropped(self):
        for board, wanted in (("j81", False), ("j82", False), ("j96", True), ("j97", True)):
            self.assertEqual(target.load(f"{board}-macos12").get("kernel_ignore_cover", False), wanted)
        named = lambda name, *items: [{"name": "name", "length": len(name) + 1, "flags": 0, "value": name}, *items]
        tree = lambda *names: named("device-tree", named("buttons", {
            "name": "button-names", "length": sum(len(name) + 1 for name in names), "flags": 0,
            "value": "".join(name + "\\x00" for name in names)}))
        keys = ("hold", "menu", "voldown", "volup")
        done = tree(*keys, "halleffect", "halleffect1")
        smart_cover.SmartCover().edit(None, done)
        self.assertEqual(pack(done), pack(tree(*keys)))
        parse(pack(done))
        for names in (keys, ("hold", "halleffect", "menu"), ("halleffect",)):   # 没有传感器、不在最后、少了键
            with self.assertRaises(ValueError):
                smart_cover.SmartCover().edit(None, tree(*names))


@unittest.skipUnless(all(path.exists() for path in KERNELS), "本地没有 J81、J96 的 15.8.8 内核")
class SameBuildTests(unittest.TestCase):
    def setUp(self):
        self.at = locator(target.load("j96-macos12"))

    def test_kernel_body_keeps_its_addresses(self):
        self.assertEqual(self.at(kc_sites.ROOT_AUTH), kc_sites.ROOT_AUTH)

    def test_shared_kext_moves_by_segment(self):
        self.assertEqual(self.at(kc_sites.APFS_UNENC["site"]), 0xfffffff006794cb4)

    def test_agx_vtable_agrees_with_the_moved_table(self):
        """虚表的两槽分别由换算和 moved 表得到，和目标内核里的内容一致。"""
        from patches.lib.kernel.image import Kernel
        kernel = Kernel(KERNELS[1])
        for slot, method in self.at.translate(tuple(xnu_sites.QWORDS.values())):
            self.assertEqual(int.from_bytes(kernel.read(slot, 8), "little"), method)

    def test_address_in_a_replaced_driver_is_refused(self):
        with self.assertRaises(ValueError):
            self.at(0xfffffff00666c000)                     # AGXG4G 的代码，moved 里没有这一条

    def test_small_numbers_are_left_alone(self):
        self.assertEqual(self.at.translate({"n": (1, 0x540007a0, b"x")}), {"n": (1, 0x540007a0, b"x")})


if __name__ == "__main__":
    unittest.main()
