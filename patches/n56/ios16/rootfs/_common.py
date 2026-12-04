"""rootfs 层共用：System16 挂 /mnt6、Data16 挂 /mnt7（加密时 protect 挂载），由 installation 统一卸载。"""


def system(ctx):
    ctx.installation.mount_system()
    return "/mnt6"


def data(ctx):
    ctx.installation.mount_data()
    return "/mnt7"
