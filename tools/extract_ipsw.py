#!/usr/bin/env python3
"""从 ipsw/ 下的 IPSW 生成构建输入，输出到 ipsw/cache/derived/。

产物与此前的固件提取物逐字节一致。需要先运行 tools/setup.py。
"""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
from core import dmg
IMG4 = REPO / 'tools/img4lib/img4'
DT_PARSE = REPO / 'tools/devicetree-parse/devicetree-parse'
OUT = REPO / 'ipsw/cache/derived'
N56 = 'iPhone_5.5_12.5.8_16H88_Restore.ipsw'
N66 = 'iPhone_5.5_13.7_17H35_Restore.ipsw'
J96 = 'iPad_64bit_TouchID_13.7_17H35_Restore.ipsw'
N56_ROOTFS = '038-87140-057.dmg'
N61 = 'iPhone_4.7_12.5.8_16H88_Restore.ipsw'
N61_ROOTFS = '038-87263-058.dmg'
WIFI = 'usr/share/firmware/wifi/C-4345__s-B1'
WIFI_FILES = ('barbera.trx', 'barbera.clmb', 'barbera.txcb')
BOARD_WIFI_PREFIX = {'n56': 'barbera', 'n61': 'tempranillo'}


def wifi_dir(board):
    """原机 B1 固件在 derived 下的目录：N56 保持旧位置，N61 放 wifi/n61。"""
    return 'wifi/C-4345__s-B1' if board == 'n56' else f'wifi/{board}/C-4345__s-B1'


def native_outputs(board):
    board = board.lower()
    if board not in BOARD_WIFI_PREFIX:
        raise ValueError(f'unsupported native board: {board}')
    prefix = BOARD_WIFI_PREFIX[board]
    return (
        f'extracted/{board}ap_ios12/kernelcache.release.iphone7.decompressed',
        f'extracted/{board}ap_ios12/DeviceTree.{board}ap.jsonc',
        *(f"{wifi_dir(board)}/{name.replace('barbera', prefix)}" for name in WIFI_FILES),
    )


SHARED_OUTPUTS = (
    'extracted/n66ap_ios13/kernelcache.release.n66.decompressed',
    'extracted/n66ap_ios13/DeviceTree.n66ap.jsonc',
    'extracted/j96ap_ios13/kernelcache.release.ipad5',
    'extracted/j96ap_ios13/038-68261-036.dmg.trustcache',
)
OUTPUTS = native_outputs('n56') + SHARED_OUTPUTS


def run(*cmd):
    subprocess.run([str(c) for c in cmd], check=True)


def extract_member(ipsw, member, work):
    path = work / Path(member).name
    with zipfile.ZipFile(ipsw) as archive, archive.open(member) as source, open(path, 'wb') as dest:
        shutil.copyfileobj(source, dest, 8 * 1024 * 1024)
    return path


def copy_member(ipsw, member, dest, work):
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(extract_member(ipsw, member, work), dest)


def make_kernel(ipsw, member, dest, work):
    src = extract_member(ipsw, member, work)
    dest.parent.mkdir(parents=True, exist_ok=True)
    run(IMG4, '-i', src, '-o', dest)


def make_devicetree(ipsw, member, dest, work):
    im4p = extract_member(ipsw, member, work)
    binary = work / (im4p.stem + '.bin')
    run(IMG4, '-i', im4p, '-o', binary)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, 'wb') as f:
        subprocess.run([str(DT_PARSE), str(binary)], stdout=f, check=True)


def copy_wifi(ipsw, dest, work, rootfs_entry=N56_ROOTFS, prefix='barbera'):
    image = extract_member(ipsw, rootfs_entry, work)
    mountpoint = work / 'native-rootfs'
    source = Path(dmg.attach(image, mountpoint))
    try:
        dest.mkdir(parents=True, exist_ok=True)
        for name in WIFI_FILES:
            native = name.replace('barbera', prefix)
            shutil.copyfile(source / WIFI / native, dest / native)
    finally:
        dmg.detach(mountpoint)


def decrypt_iboot(ipsw, gaster, patcher, model, ibss_out, ibec_out):
    """解密原机 iBSS/iBEC 并给 iBSS 打补丁。设备需处于 DFU（密钥由设备 AES 引擎解开）。

    文件名按 BuildManifest 里本机型（DeviceClass）的条目取。"""
    import plistlib
    with zipfile.ZipFile(ipsw) as archive:
        manifest = plistlib.loads(archive.read('BuildManifest.plist'))
    identity = next(i for i in manifest['BuildIdentities'] if i['Info'].get('DeviceClass') == model)
    member = {k: identity['Manifest'][k]['Info']['Path'] for k in ('iBSS', 'iBEC')}
    ibss_out, ibec_out = Path(ibss_out), Path(ibec_out)
    for path in (ibss_out, ibec_out):
        path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        ibss = extract_member(ipsw, member['iBSS'], work)
        ibec = extract_member(ipsw, member['iBEC'], work)
        # 设备可能已处于 pwned DFU（上一次中断留下的）：重复 pwn 会让 USB 句柄紊乱、decrypt 失败
        irecovery = shutil.which('irecovery') or str(Path(gaster).parent / 'irecovery')
        try:
            pwned = 'PWND' in (subprocess.run([irecovery, '-q'], capture_output=True, text=True,
                                              errors='replace', timeout=10).stdout or '')
        except (OSError, subprocess.SubprocessError):
            pwned = False
        if not pwned:
            run(gaster, 'pwn')
        run(gaster, 'decrypt', ibss, work / 'iBSS.dec')
        run(gaster, 'decrypt', ibec, ibec_out)
        subprocess.run([str(patcher), str(work / 'iBSS.dec'), str(ibss_out)], check=False)
        if not ibss_out.exists():
            raise SystemExit('iBoot64Patcher 未生成 iBSS')


def generate(native, n66, j96, out=OUT, native_board='n56', rootfs_entry=None):
    native_board = native_board.lower()
    if native_board not in BOARD_WIFI_PREFIX:
        raise ValueError(f'unsupported native board: {native_board}')
    rootfs_entry = rootfs_entry or (N56_ROOTFS if native_board == 'n56' else N61_ROOTFS)
    extracted = out / 'extracted'
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        native_dir = extracted / f'{native_board}ap_ios12'
        make_kernel(native, 'kernelcache.release.iphone7', native_dir / 'kernelcache.release.iphone7.decompressed', work)
        make_devicetree(native, f'Firmware/all_flash/DeviceTree.{native_board}ap.im4p', native_dir / f'DeviceTree.{native_board}ap.jsonc', work)
        make_kernel(n66, 'kernelcache.release.n66', extracted / 'n66ap_ios13/kernelcache.release.n66.decompressed', work)
        make_devicetree(n66, 'Firmware/all_flash/DeviceTree.n66ap.im4p', extracted / 'n66ap_ios13/DeviceTree.n66ap.jsonc', work)
        copy_member(j96, 'kernelcache.release.ipad5', extracted / 'j96ap_ios13/kernelcache.release.ipad5', work)
        copy_member(j96, 'Firmware/038-68261-036.dmg.trustcache', extracted / 'j96ap_ios13/038-68261-036.dmg.trustcache', work)
        copy_wifi(native, out / wifi_dir(native_board), work, rootfs_entry, BOARD_WIFI_PREFIX[native_board])


def main():
    ipsw = REPO / 'ipsw'
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--n56-ipsw', type=Path, default=ipsw / N56)
    parser.add_argument('--native-board', choices=tuple(BOARD_WIFI_PREFIX), default='n56')
    parser.add_argument('--native-ipsw', type=Path, default=None, help='所选板的原机 12.5.8 IPSW（默认 N56 用 --n56-ipsw，N61 用 ipsw/ 下的 iPhone_4.7）')
    parser.add_argument('--n66-ipsw', type=Path, default=ipsw / N66)
    parser.add_argument('--j96-ipsw', type=Path, default=ipsw / J96)
    parser.add_argument('--out', type=Path, default=OUT)
    args = parser.parse_args()
    native = args.native_ipsw or (args.n56_ipsw if args.native_board == 'n56' else ipsw / N61)
    generate(native, args.n66_ipsw, args.j96_ipsw, args.out, args.native_board)
    print('derived inputs ready:', args.out.resolve())


if __name__ == '__main__':
    main()
