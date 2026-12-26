"""用启动设备树和机型表验证最终内核中的硬件匹配项和供电关系。"""
from patches.device.s8000.impl.dt.dt_patch import compatibles, process_bytes, properties

PREFIX = "com.apple.driver."


def check_links(tree, links):
    for source, key, dest, selector in links:
        # phandle 0x5c 的首字节是反斜杠。只解码 DT 的 \xNN，避免把相邻字节当成转义。
        raw = process_bytes(properties(tree, source)[key])
        handle = properties(tree, dest)["AAPL,phandle"]
        if raw[:8] != handle.to_bytes(4, "little") + selector[::-1]:
            raise ValueError(f"{source}/{key} 与 {dest} 的 {selector.decode()} 不符")


def check(tree, kexts, model, *, pcie=True, inactive=()):
    found = {}
    checks = model.MATCHES + model.PCIE_MATCHES if pcie else model.MATCHES
    for path, compatible, driver, provider in checks:
        if driver in inactive:
            continue
        node = properties(tree, "arm-io/" + path)
        if "compatible" not in node or compatible not in compatibles(node):
            raise ValueError(f"{path} 与 {compatible} 不匹配")
        entries = kexts[PREFIX + driver]["IOKitPersonalities"]
        names = []
        for name, item in entries.items():
            match = item.get("IONameMatch", [])
            if item.get("IOProviderClass") == provider and compatible in (
                    match if isinstance(match, list) else [match]):
                names.append(name)
        if len(names) != 1:
            raise ValueError(f"{path} 的 {driver} 匹配项不唯一：{names}")
        found[path] = dict(driver=driver, compatible=compatible, personality=names[0])
    if pcie:
        # S3E 的三个映射依次指向同一个 DART mapper 两次和 NVMe MMU 一次。
        s3e = properties(tree, "arm-io/apcie/pci-bridge0/s3e")
        parents = process_bytes(s3e["iommu-parent"])
        mapper = properties(tree, "arm-io/dart-apcie0/mapper-apcie0")["AAPL,phandle"]
        mmu = properties(tree, "arm-io/nvme-mmu0")["AAPL,phandle"]
        if parents != b"".join(v.to_bytes(4, "little") for v in (mapper, mapper, mmu)):
            raise ValueError("S3E 的 iommu-parent 与 DART / NVMe MMU 不符")
        nvme = kexts["com.apple.iokit.IONVMeFamily"]["IOKitPersonalities"]["AppleEmbeddedNVMeController"]
        if nvme.get("IOProviderClass") != "IOPCIDevice" or nvme.get("IOPCIMatch") != "0x2002106b":
            raise ValueError("缺少 S8000 对应的 PCIe NVMe 控制器匹配项")
    check_links(tree, model.LINKS)
    return found
