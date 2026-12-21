#!/bin/sh
# tools/flash.sh：iPad Air 2（j81）上的 macOS 12.6 一体化刷写脚本（refract 目标 j81-macos12）。
#
# 只支持 j81-macos12：分区假设（原机 iPadOS 15 在 s1/s2）、两个 IPSW、开关说明、kbtoken 检查、
# 首次启动清单都是按这个目标写的。--device 给别的设备会直接拒绝。
#
# 两种布局：
#   --layout single（默认）单系统：把原机 iPadOS 所在的 s1/s2 覆盖成 macOS 12.6（refract 默认的「覆盖 s1s2 安装」）。
#                          iPadOS 和它的全部数据永久清除，之后只能连线引导；kbtoken 由 refract 自动开启，Touch ID 可以解锁。
#                          设备上已经有别的系统（例如以前双系统装的 macOS）时，用 --old-system 指定，delete-old 阶段先删掉它。
#   --layout dual          双系统：在 s1/s2 以外的一对分区（--slices，默认 6/7）上装或重装 macOS，iPadOS 不动。
#                          kbtoken 必须保持关闭（issue #34），iPadOS 里不要设口令或 Touch ID。
#
# 用法（在 Terminal.app 里以普通用户运行；需要 root 的 refract 步骤由脚本自己调用 sudo）：
#   sh tools/flash.sh                    交互：先选布局（菜单里有两边的进度），再选开关，然后按顺序走完全部阶段
#   sh tools/flash.sh --dry-run          只打印要执行的命令，不下载、不构建、不碰设备
#   sh tools/flash.sh --list             列出各阶段的完成状态
#   sh tools/flash.sh --only prepare --force   只做主机准备（子模块、bootstrap、IPSW、doctor），不碰 iPad
#   sh tools/flash.sh --help             全部选项与环境变量
#
# 单系统阶段：prepare → preflight → delete-old → new-record → build → wipe-install → boot → post-boot
# 双系统阶段：prepare → preflight → new-record → build → wipe-install → boot → post-boot
# 已完成的阶段自动跳过（进度文件在工作目录里，见 --help）；写设备的阶段执行前都要输入确认词。
# 详细说明见 docs/j81/flash.md。
set -eu
# 保证系统工具都能找到（某些环境的 PATH 里没有 /sbin、/usr/sbin）
PATH="/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"; export PATH

PHASES_SINGLE="prepare preflight delete-old new-record build wipe-install boot post-boot"
PHASES_DUAL="prepare preflight new-record build wipe-install boot post-boot"

# ---- 目标相关的固定值（只支持 j81-macos12）----
SUPPORTED_DEVICE=j81
VERSION=macos12            # systems/macos12.py
NATIVE=15                  # j81 的原机系统：slots list 里原机 s1/s2 的内容是「15 Sys」/「15 Data」
RAMDISK_PORT=2223          # devices/j81.py 的 ramdisk 端口
DUAL_DEFAULT_SLICES=6/7    # 双系统新建记录时的默认分区（refract 会在安装时核对设备上的卷名，不对就拒绝）
MIN_FREE_GB=40             # 低于这个值不继续（全量构建 + 工作目录要几十 GB）
WARN_FREE_GB=60

IPSW_IPAD=iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw
IPSW_IPAD_URL=https://updates.cdn-apple.com/2025FallFCS/fullrestores/122-77369/9704B32E-FACF-4595-93E4-E35EDD25E793/iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw
IPSW_IPAD_SHA=4de5c8c453328205b1e741faae218ee0f7848993334ff77f690c5a64a765a623
IPSW_MAC=UniversalMac_12.6_21G115_Restore.ipsw
IPSW_MAC_URL=https://updates.cdn-apple.com/2022FallFCS/fullrestores/012-40537/0EC7C669-13E9-49FB-BD64-9EECC1D174B2/UniversalMac_12.6_21G115_Restore.ipsw
IPSW_MAC_SHA=5113f8d3c77fd725ea6357ced5764bc57183d2d388492c58c46ff2729d0658e5

# ---- 选项 ----
DEVICE=$SUPPORTED_DEVICE
LAYOUT=""              # 空：交互时弹菜单，否则沿用上次选的，都没有就是 single
OLD_ID_OPT=""          # single：要先删除的旧系统
DUAL_ID_OPT=""         # dual：要装/重装的系统
SLICES_OPT=""          # dual：新建记录时的分区
NEW_NAME=""            # 新建记录时的系统名称（空 = refract 默认「macOS 12」）
REPO_OPT=""
PY_OPT=""
WORK_OPT=""
BACKUP_OPT=""
IPSW_IPAD_OPT=""
IPSW_MAC_OPT=""
START=""
ONLY=""
FORCE=0
DRY_RUN=0
SKIP_DOCTOR=0
FORCE_BOOTSTRAP=0
LIST_ONLY=0
SWITCH_LAYOUT=0
SETTINGS_ARG=""
INTERACTIVE=0
LAYOUT_GIVEN=0

usage() {
    cat <<'EOF'
用法：sh tools/flash.sh [选项]

iPad Air 2（j81）上的 macOS 12.6（refract 目标 j81-macos12）一体化刷写。只支持这一个目标。

布局：
  --layout single|dual        不给时：在终端里弹菜单选（默认 single），并接着弹开关菜单；
                              不是终端时沿用上次选的布局，没有就是 single。
                              single：覆盖 s1/s2 安装，iPadOS 和全部数据永久清除，之后只能连线引导；
                              dual：在另一对分区上装 macOS，iPadOS 不动
  --old-system <编号>         只用于 single：设备上已有、要先删除的系统（如 macos12-1）。delete-old 阶段删掉它。
                              不给时沿用上次记下的；没有旧系统就不用给
  --system <编号>             只用于 dual：要重装的已有系统。不给时自动选唯一一条不在 s1/s2 上的 macos12 记录；
                              一条都没有就在 new-record 阶段新建
  --slices <S/D>              只用于 dual：新建记录用的 System/Data 分区，默认 6/7
  --name <名称>               新建记录时的系统名称（System 卷名；Data 卷为「名称 - Data」），默认 refract 的「macOS 12」
  --switch-layout             双系统写盘写到一半时，仍允许改走单系统（还要输入确认词）
  --device <设备>             只能是 j81（默认）

开关：
  --settings 键=值,…          不弹菜单直接改开关（值 true/false，default = 回到端口默认值），
                              例如 --settings trim_find_my=false,visual_defaults=true；可用的键见开关菜单
                              或 refract.py slots settings macos12

阶段：
  --phase <阶段> / --from <阶段>  从该阶段开始往后跑（已完成的阶段仍会跳过，除非加 --force）
  --only <阶段>                   只跑这一个阶段（--only prepare 不弹布局菜单）
  --force                         已完成的阶段也重跑（写设备的阶段仍要输入确认）
  --dry-run                       只打印命令：不下载、不构建、不写进度、不碰设备
                                  （只读的本机检查如 git status、df、slots list 照常执行）
  --list                          列出各阶段状态后退出
  --skip-doctor                   prepare 不因 tools/doctor.py 报错而停止（不推荐）
  --bootstrap                     prepare 强制重跑 tools/bootstrap.sh（需要网络）

路径（命令行优先，其次环境变量，最后默认值）：
  --repo <目录>         REFRACT_REPO              refract 仓库；默认从脚本所在目录往上找含 core/target.py 的目录
  --python <路径>       REFRACT_PYTHON            运行 refract 的 Python；默认 <仓库>/.venv/bin/python，没有时用 python3
  --work-dir <目录>     REFRACT_FLASH_DIR         日志、进度文件、临时文件；默认 <仓库>/build/flash
  --backup-dir <目录>   REFRACT_FLASH_BACKUP_DIR  state/ 备份和挪走的旧工作目录；默认 <仓库>/backup/flash
  --ipsw-ipados <文件>  REFRACT_IPSW_IPADOS       已下载好的 iPadOS 15.8.8 IPSW（校验 sha256 后链接进 <仓库>/ipsw/）
  --ipsw-macos <文件>   REFRACT_IPSW_MACOS        已下载好的 macOS 12.6 IPSW（同上）
  refract 自己的 state/ 和 ipsw/ 固定在仓库里，不能改到别处。

  -h, --help            显示本说明

single 的阶段：prepare preflight delete-old new-record build wipe-install boot post-boot
dual 的阶段：  prepare preflight new-record build wipe-install boot post-boot
EOF
}

fail_usage() {
    printf '%s\n' "$*" >&2
    printf '%s\n' "（sh tools/flash.sh --help 查看全部选项）" >&2
    exit 2
}

need_arg() {
    [ "$1" -ge 2 ] || fail_usage "$2 需要一个值"
}

while [ $# -gt 0 ]; do
    case $1 in
        --layout) need_arg $# "$1"; LAYOUT=$2; LAYOUT_GIVEN=1; shift 2 ;;
        --layout=*) LAYOUT=${1#*=}; LAYOUT_GIVEN=1; shift ;;
        --device) need_arg $# "$1"; DEVICE=$2; shift 2 ;;
        --device=*) DEVICE=${1#*=}; shift ;;
        --old-system) need_arg $# "$1"; OLD_ID_OPT=$2; shift 2 ;;
        --old-system=*) OLD_ID_OPT=${1#*=}; shift ;;
        --system) need_arg $# "$1"; DUAL_ID_OPT=$2; shift 2 ;;
        --system=*) DUAL_ID_OPT=${1#*=}; shift ;;
        --slices) need_arg $# "$1"; SLICES_OPT=$2; shift 2 ;;
        --slices=*) SLICES_OPT=${1#*=}; shift ;;
        --name) need_arg $# "$1"; NEW_NAME=$2; shift 2 ;;
        --name=*) NEW_NAME=${1#*=}; shift ;;
        --settings) need_arg $# "$1"; SETTINGS_ARG=$2; shift 2 ;;
        --settings=*) SETTINGS_ARG=${1#*=}; shift ;;
        --switch-layout) SWITCH_LAYOUT=1; shift ;;
        --phase|--from) need_arg $# "$1"; START=$2; shift 2 ;;
        --phase=*|--from=*) START=${1#*=}; shift ;;
        --only) need_arg $# "$1"; ONLY=$2; shift 2 ;;
        --only=*) ONLY=${1#*=}; shift ;;
        --repo) need_arg $# "$1"; REPO_OPT=$2; shift 2 ;;
        --python) need_arg $# "$1"; PY_OPT=$2; shift 2 ;;
        --work-dir) need_arg $# "$1"; WORK_OPT=$2; shift 2 ;;
        --backup-dir) need_arg $# "$1"; BACKUP_OPT=$2; shift 2 ;;
        --ipsw-ipados) need_arg $# "$1"; IPSW_IPAD_OPT=$2; shift 2 ;;
        --ipsw-macos) need_arg $# "$1"; IPSW_MAC_OPT=$2; shift 2 ;;
        --force) FORCE=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        --skip-doctor) SKIP_DOCTOR=1; shift ;;
        --bootstrap) FORCE_BOOTSTRAP=1; shift ;;
        --list) LIST_ONLY=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) fail_usage "不认识的参数：$1" ;;
    esac
done

if [ "$DEVICE" != "$SUPPORTED_DEVICE" ]; then
    fail_usage "本脚本只支持 ${SUPPORTED_DEVICE}（目标 ${SUPPORTED_DEVICE}-${VERSION}），不支持 ${DEVICE}。
其他设备请直接用 refract.py（见 README）。"
fi
case $LAYOUT in
    ''|single|dual) ;;
    *) fail_usage "--layout 只能是 single 或 dual（当前：${LAYOUT}）" ;;
esac
if [ -n "$START" ] && [ -n "$ONLY" ]; then fail_usage "--phase/--from 和 --only 只能用一个"; fi
valid_id() {
    case $1 in
        ''|-*|*[!A-Za-z0-9._-]*) return 1 ;;
        *) return 0 ;;
    esac
}
if [ -n "$OLD_ID_OPT" ] && ! valid_id "$OLD_ID_OPT"; then fail_usage "系统编号格式不对：${OLD_ID_OPT}"; fi
if [ -n "$DUAL_ID_OPT" ] && ! valid_id "$DUAL_ID_OPT"; then fail_usage "系统编号格式不对：${DUAL_ID_OPT}"; fi
if [ -n "$SLICES_OPT" ]; then
    case $SLICES_OPT in
        *[!0-9/]*|/*|*/|*/*/*) fail_usage "--slices 要写成 System/Data 分区号，如 6/7（当前：${SLICES_OPT}）" ;;
        */*) ;;
        *) fail_usage "--slices 要写成 System/Data 分区号，如 6/7（当前：${SLICES_OPT}）" ;;
    esac
    case $SLICES_OPT in
        1/*|2/*|*/1|*/2) fail_usage "--slices 不能用 s1/s2：那是 iPadOS 的分区（要覆盖 iPadOS 请用 --layout single）" ;;
    esac
fi

# ---- 路径 ----
SELF_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)

# 从 $1 往上找 refract 仓库根（含 core/target.py 的目录）
find_repo() {
    fr_d=$1
    while :; do
        if [ -f "$fr_d/core/target.py" ] && [ -f "$fr_d/refract.py" ]; then
            printf '%s' "$fr_d"
            return 0
        fi
        if [ "$fr_d" = / ] || [ -z "$fr_d" ]; then return 1; fi
        fr_d=$(dirname -- "$fr_d")
    done
}

abs_path() {
    case $1 in
        /*) printf '%s' "$1" ;;
        *) printf '%s/%s' "$(pwd)" "$1" ;;
    esac
}

REPO_CAND=${REPO_OPT:-${REFRACT_REPO:-}}
if [ -n "$REPO_CAND" ]; then
    REPO=$(CDPATH='' cd -- "$REPO_CAND" 2>/dev/null && pwd) || fail_usage "找不到目录：$REPO_CAND"
    [ -f "$REPO/core/target.py" ] || fail_usage "$REPO 不是 refract 仓库（没有 core/target.py）"
else
    REPO=$(find_repo "$SELF_DIR") || fail_usage "从 $SELF_DIR 往上找不到 refract 仓库（core/target.py）。
用 --repo <目录> 或环境变量 REFRACT_REPO 指定。"
fi
TARGET=$DEVICE-$VERSION
PY_OVERRIDE=${PY_OPT:-${REFRACT_PYTHON:-}}
WORK=$(abs_path "${WORK_OPT:-${REFRACT_FLASH_DIR:-$REPO/build/flash}}")
BACKUPS=$(abs_path "${BACKUP_OPT:-${REFRACT_FLASH_BACKUP_DIR:-$REPO/backup/flash}}")
IPSW_IPAD_SRC=${IPSW_IPAD_OPT:-${REFRACT_IPSW_IPADOS:-}}
IPSW_MAC_SRC=${IPSW_MAC_OPT:-${REFRACT_IPSW_MACOS:-}}
if [ -n "$IPSW_IPAD_SRC" ]; then IPSW_IPAD_SRC=$(abs_path "$IPSW_IPAD_SRC"); fi
if [ -n "$IPSW_MAC_SRC" ]; then IPSW_MAC_SRC=$(abs_path "$IPSW_MAC_SRC"); fi
LOGDIR=$WORK/logs
TMPROOT=$WORK/tmp
TS=$(date +%Y%m%d-%H%M%S)
LOG=""
PY=""
STATE=""         # 按布局定，见 apply_layout

# 单引号转义，供显示可照抄的命令用
shq() {
    case $1 in
        ''|*[!A-Za-z0-9_./:=@%+,-]*)
            printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")" ;;
        *) printf '%s' "$1" ;;
    esac
}
ME="sh $(shq "$0")"

# 运行 refract 的 Python：--python / REFRACT_PYTHON，其次仓库的 .venv，最后 PATH 里的 python3
resolve_py() {
    if [ -n "$PY_OVERRIDE" ]; then
        case $PY_OVERRIDE in
            */*) PY=$(abs_path "$PY_OVERRIDE") ;;
            *) PY=$(command -v "$PY_OVERRIDE" 2>/dev/null || true) ;;
        esac
    elif [ -x "$REPO/.venv/bin/python" ]; then
        PY=$REPO/.venv/bin/python
    else
        PY=$(command -v python3 2>/dev/null || true)
    fi
}
resolve_py

# 两种布局的进度分开记：单系统的 build、wipe-install 不能因为双系统那次做过就被跳过
STATE_SINGLE=$WORK/$DEVICE-single.state
STATE_DUAL=$WORK/$DEVICE-dual.state
LAYOUT_FILE=$WORK/$DEVICE.layout     # 上次选的布局（菜单的默认值；非交互、没给 --layout 时沿用）

phases_of() {
    if [ "$1" = single ]; then printf '%s' "$PHASES_SINGLE"; else printf '%s' "$PHASES_DUAL"; fi
}

state_file_of() {
    if [ "$1" = single ]; then printf '%s' "$STATE_SINGLE"; else printf '%s' "$STATE_DUAL"; fi
}

is_phase() {
    for ip_p in $PHASES; do
        if [ "$ip_p" = "$1" ]; then return 0; fi
    done
    return 1
}

# 布局定下来以后（命令行或菜单）：阶段表、进度文件，并核对只属于某种布局的选项
apply_layout() {
    PHASES=$(phases_of "$LAYOUT")
    STATE=$(state_file_of "$LAYOUT")
    if [ "$LAYOUT" = single ] && { [ -n "$DUAL_ID_OPT" ] || [ -n "$SLICES_OPT" ]; }; then
        fail_usage "--system / --slices 只用于 --layout dual（单系统固定装在 s1/s2；要删的旧系统用 --old-system）"
    fi
    if [ "$LAYOUT" = dual ] && [ -n "$OLD_ID_OPT" ]; then
        fail_usage "--old-system 只用于 --layout single（双系统要重装的系统用 --system）"
    fi
    if [ -n "$START" ] && ! is_phase "$START"; then fail_usage "--layout $LAYOUT 没有阶段 $START"; fi
    if [ -n "$ONLY" ] && ! is_phase "$ONLY"; then fail_usage "--layout $LAYOUT 没有阶段 $ONLY"; fi
}
PHASES=""
if [ -n "$LAYOUT" ]; then apply_layout; fi

# ---- 输出与日志 ----
mkdir -p "$LOGDIR"
LOG=$LOGDIR/flash-$TS.log
: > "$LOG"

say() {
    printf '%s\n' "$*"
    printf '%s\n' "$*" >> "$LOG"
}

say_block() {
    tee -a "$LOG"
}

die() {
    say ""
    say "[错误] $*"
    say "日志：$LOG"
    exit 1
}

warn() {
    say "[警告] $*"
}

# 显示用的 Python：仓库 .venv 显示成相对路径
py_show() {
    if [ "$PY" = "$REPO/.venv/bin/python" ]; then printf '.venv/bin/python'; else shq "$PY"; fi
}

# 把命令格式化成可以照抄的样子（refract 包装函数还原成真实命令）
show_cmd() {
    sc_out=""
    sc_wrap=0
    case ${1:-} in
        refract_user)
            shift
            sc_out="(cd $(shq "$REPO") && $(py_show) -u refract.py --device $DEVICE"; sc_wrap=1 ;;
        refract_root)
            shift
            sc_out="(cd $(shq "$REPO") && sudo $(py_show) -u refract.py --device $DEVICE"; sc_wrap=1 ;;
    esac
    for sc_a in "$@"; do
        sc_a=$(shq "$sc_a")
        if [ -z "$sc_out" ]; then sc_out=$sc_a; else sc_out="$sc_out $sc_a"; fi
    done
    if [ "$sc_wrap" = 1 ]; then sc_out="$sc_out)"; fi
    printf '%s' "$sc_out"
}

# 执行一条命令：先显示，输出同时进终端和日志，返回命令自己的退出码。
# exec_cmd 0 …：--dry-run 时也执行（只读的本机命令）；exec_cmd 1 …：--dry-run 时只打印。
exec_cmd() {
    ec_gated=$1
    shift
    say "\$ $(show_cmd "$@")"
    if [ "$ec_gated" = 1 ] && [ "$DRY_RUN" = 1 ]; then
        return 0
    fi
    ec_status=$TMPROOT/.flash-status.$$
    mkdir -p "$TMPROOT"
    rm -f "$ec_status"
    { if "$@"; then ec_rc=0; else ec_rc=$?; fi; echo "$ec_rc" > "$ec_status"; } 2>&1 | tee -a "$LOG"
    ec_rc=130
    if [ -f "$ec_status" ]; then ec_rc=$(cat "$ec_status"); fi
    rm -f "$ec_status"
    return "$ec_rc"
}

run() { exec_cmd 1 "$@"; }
run_ro() { exec_cmd 0 "$@"; }

refract_user() {
    (cd "$REPO" && "$PY" -u refract.py --device "$DEVICE" "$@")
}

refract_root() {
    (cd "$REPO" && sudo "$PY" -u refract.py --device "$DEVICE" "$@")
}

need_sudo() {
    if [ "$DRY_RUN" = 1 ]; then return 0; fi
    say "（下一步 refract 需要 root：sudo 可能会要你输入 Mac 的登录密码）"
    sudo -v || die "sudo 认证失败"
}

confirm_typed() {
    if [ "$DRY_RUN" = 1 ]; then
        say "[dry-run] 这里会要求输入「${1}」确认"
        return 0
    fi
    [ -t 0 ] || die "需要在终端里交互确认（标准输入不是终端）"
    printf '确认执行请输入 %s（输入其他内容即取消）：' "$1"
    ct_ans=""
    read -r ct_ans || ct_ans=""
    printf '%s\n' "确认输入：$ct_ans" >> "$LOG"
    if [ "$ct_ans" != "$1" ]; then
        die "没有确认，已取消（没有执行任何写入）。"
    fi
}

# ---- 进度文件（每行 键=值）----
state_get_in() {
    if [ -n "$1" ] && [ -f "$1" ]; then
        sed -n "s/^$2=//p" "$1" | tail -n 1
    fi
}

state_get() {
    state_get_in "$STATE" "$1"
}

state_set() {
    if [ "$DRY_RUN" = 1 ]; then
        say "[dry-run] 记录 $1=$2"
        return 0
    fi
    ss_tmp=$STATE.tmp.$$
    {
        if [ -f "$STATE" ]; then grep -v "^$1=" "$STATE" || true; fi
        printf '%s=%s\n' "$1" "$2"
    } > "$ss_tmp"
    mv "$ss_tmp" "$STATE"
}

state_del() {
    if [ "$DRY_RUN" = 1 ] || [ ! -f "$STATE" ]; then return 0; fi
    sd_tmp=$STATE.tmp.$$
    grep -v "^$1=" "$STATE" > "$sd_tmp" || true
    mv "$sd_tmp" "$STATE"
}

phase_key() {
    printf 'done_%s' "$1" | tr '-' '_'
}

now() {
    date '+%Y-%m-%d %H:%M:%S'
}

# ---- 中断与清理 ----
CURRENT_PHASE=""
CAFF_PID=""

cleanup() {
    if [ -n "$CAFF_PID" ]; then
        kill "$CAFF_PID" 2>/dev/null || true
        CAFF_PID=""
    fi
    rm -f "$TMPROOT/.flash-status.$$"
}

on_interrupt() {
    trap - INT TERM
    say ""
    say "[中断] 在阶段「${CURRENT_PHASE:-无}」被中断，这个阶段没有记为完成。"
    case $LAYOUT/$CURRENT_PHASE in
        dual/wipe-install)
            say "  写盘可能停在中途：不要启动这个 macOS。iPadOS（s1/s2）没被动过，正常开机即可进 iPadOS。"
            say "  继续：$ME --layout dual --phase wipe-install（会按断点自动选择续跑方式）" ;;
        single/delete-old)
            say "  旧系统的两个卷可能只删了一半。iPadOS（s1/s2）没被动过，正常开机即可进 iPadOS。"
            say "  继续：$ME --layout single --phase delete-old（refract 只会删记录里还在的卷）" ;;
        single/wipe-install)
            say "  写盘可能停在中途：iPadOS 可能已经被清掉，而 macOS 还没装完，iPad 现在可能哪个系统都进不去。"
            say "  不要用 Finder 恢复。让 iPad 进 DFU 后继续：$ME --layout single --phase wipe-install（会按断点自动选择续跑方式）"
            say "  state/ 备份：$(state_get last_state_backup)" ;;
        */) ;;
        *) say "  继续：$ME --layout $LAYOUT --phase $CURRENT_PHASE" ;;
    esac
    cleanup
    exit 130
}

trap on_interrupt INT TERM
trap cleanup EXIT

# ---- 公共检查 ----
require_repo_git() {
    [ -d "$REPO/.git" ] || [ -f "$REPO/.git" ] || die "$REPO 不是 git 检出（prepare 要用 git 核对子模块）"
}

PY_WARNED=0
require_py() {
    resolve_py
    if [ -z "$PY" ] || [ ! -x "$PY" ]; then
        die "找不到可用的 Python（${PY_OVERRIDE:-.venv/bin/python 或 python3}）。先跑 $ME --only prepare --force，
  或用 --python / REFRACT_PYTHON 指定已装好 refract 依赖的 Python。"
    fi
    if [ -z "$PY_OVERRIDE" ] && [ "$PY" != "$REPO/.venv/bin/python" ] && [ "$PY_WARNED" = 0 ]; then
        warn "仓库里没有 .venv，暂用 ${PY}；refract 缺依赖时先跑 $ME --only prepare --force"
        PY_WARNED=1
    fi
}

require_done() {
    if [ -z "$(state_get "$(phase_key "$1")")" ]; then
        if [ "$DRY_RUN" = 1 ]; then
            warn "阶段 $1 还没完成（dry-run 继续演示）"
        else
            die "阶段 $1 还没完成：先跑 $ME --layout $LAYOUT --phase $1"
        fi
    fi
}

# 进度条件不满足：dry-run 只警告（演示后面的阶段），真跑时停止
need_state() {
    if [ "$DRY_RUN" = 1 ]; then
        warn "${*}（dry-run 继续演示）"
    else
        die "$*"
    fi
}

# 只显示检出状态，不切分支、不 pull
check_checkout() {
    require_repo_git
    cc_branch=$(git -C "$REPO" symbolic-ref --short -q HEAD || true)
    cc_head=$(git -C "$REPO" log -1 --format='%h %s' 2>/dev/null || true)
    cc_dirty=$(git -C "$REPO" status --short | wc -l | tr -d ' ')
    say "refract 检出：$REPO"
    say "  分支：${cc_branch:-（分离 HEAD）}"
    say "  HEAD：$cc_head"
    say "  未提交改动：$cc_dirty 项（git status --short）"
}

# 本脚本依赖的 refract 功能（只 grep，不改文件）
HAS_SETTINGS=0
check_features() {
    HAS_SETTINGS=0
    if grep -F -q 'def cmd_settings' "$REPO/core/slots_cli.py" 2>/dev/null; then HAS_SETTINGS=1; fi
    if [ "$HAS_SETTINGS" = 1 ]; then
        say "  [有] 开关覆盖（slots settings / slots set --setting）"
    else
        say "  [无] 开关覆盖（slots settings / slots set --setting）：开关菜单和 --settings 不可用，开关保持端口默认值"
    fi
    if grep -F -q 'def kbtoken_policy' "$REPO/patches/system/macos12/impl/rootfs/touchid_enroll.py" 2>/dev/null; then
        say "  [有] kbtoken 按单/双系统决定是否开启（touchid_enroll.kbtoken_policy）"
    elif [ "$LAYOUT" = dual ]; then
        die "这个 refract 检出没有 kbtoken 的单/双系统判定（patches/system/macos12/impl/rootfs/touchid_enroll.py
  里没有 kbtoken_policy）：装 macOS 时总会开启 refract-kbtoken。双系统下这会触发 issue #34
  （kbtoken 改设备包口令时覆盖两个系统共用的 SEP 口令存储，iPadOS 的口令和数据可能永久失效）。
  请先更新 refract，再走双系统。"
    else
        say "  [无] kbtoken 的单/双系统判定：单系统不受影响（kbtoken 总会开启）"
    fi
}

check_state_owner() {
    [ -d "$REPO/state" ] || return 0
    # 只看属主不是当前用户的文件，以及当前用户写不了的目录；donor 快照里从设备原样拷来的只读文件是正常的
    cso_bad=$(find "$REPO/state" \( ! -user "$(id -u)" -o \( -type d ! -perm -u+w \) \) -print 2>/dev/null | head -n 5)
    if [ -n "$cso_bad" ]; then
        say "refract/state 里不属于当前用户的文件或写不了的目录（最多列 5 个）："
        printf '%s\n' "$cso_bad" | sed 's/^/    /' | say_block
        die "refract/state 里有当前用户写不了的文件，多半是之前被中断的 sudo 运行留下的 root 文件。
  不修的话，不经 sudo 的 refract 步骤（slots new、slots set）会报 PermissionError。在 Terminal 里运行：
    sudo chown -R \"$(id -u):$(id -g)\" $(shq "$REPO/state")
  然后重跑本脚本（只改属主，不改内容）。"
    fi
}

# 打包 state/ 并核对。$1 = 备份名里的阶段；$2 = 1 时要求备份里有 donor 快照和 IM4M（没有就停），
# 2 时只检查、没有就警告（安装已经做完，停下也挽回不了什么）
backup_state() {
    [ -d "$REPO/state" ] || die "找不到 $REPO/state"
    bs_out=$BACKUPS/state-$TS-${1:-preflight}.tgz     # 同一次运行里各阶段的备份分开存，不互相覆盖
    run mkdir -p "$BACKUPS"
    run tar -czf "$bs_out" -C "$REPO" state || die "打包 state/ 失败。
  如果报 Permission denied，是之前 sudo 运行留下了 root 所有的文件：
  sudo chown -R \"$(id -u):$(id -g)\" $(shq "$REPO/state") 后重跑。"
    if [ "$DRY_RUN" = 1 ]; then return 0; fi
    gzip -t "$bs_out" || die "备份 $bs_out 损坏"
    bs_src=$(cd "$REPO" && find state ! -type d | wc -l | tr -d ' ')
    bs_tar=$(tar -tzf "$bs_out" | grep -v '/$' | wc -l | tr -d ' ')
    if [ "$bs_src" != "$bs_tar" ]; then
        die "备份条目数不一致：state/ 有 $bs_src 项，备份里 $bs_tar 项"
    fi
    for bs_f in $(cd "$REPO" && find state -name volumes.json -type f); do
        tar -xOzf "$bs_out" "$bs_f" | cmp -s - "$REPO/$bs_f" || die "备份里的 $bs_f 与原文件不同"
    done
    if [ "${2:-0}" != 0 ]; then
        # 覆盖 s1 之后，donor 快照和 IM4M 只剩 state/ 里这一份（s1 上的原机系统没了，不能再抓）
        bs_list=$(tar -tzf "$bs_out")
        bs_missing=""
        printf '%s\n' "$bs_list" | grep -q '/donors/[^/][^/]*/.' || bs_missing="donor 快照（state/…/donors/<ECID>/）"
        printf '%s\n' "$bs_list" | grep -q '/IM4M\.bin$' || bs_missing="${bs_missing:+$bs_missing、}IM4M.bin"
        if [ -n "$bs_missing" ]; then
            if [ "$2" = 1 ]; then
                die "备份里没有 ${bs_missing}。覆盖 s1 之后就再也抓不到了，先弄清楚它们在哪"
            fi
            warn "备份里没有 ${bs_missing}：s1 已经覆盖，这份数据可能已经找不回来了。先不要清理 state/，把日志发出来核对。"
        fi
    fi
    chmod 600 "$bs_out"
    state_set last_state_backup "$bs_out"
    say "state/ 已备份并核对：${bs_out}（$bs_tar 个条目）"
}

DFU_HOWTO="  iPad 用 USB-A 转 Lightning 线直连 Mac（不要经过 Hub），进入 DFU：
    关机状态下同时按住 Home + 电源 8 秒 → 松开电源、继续按住 Home 约 8 秒，屏幕保持全黑即为 DFU。
    出现苹果标志说明进了正常开机，重来一次。进不了 DFU 时先把 iPad 断电重启一次。
    设备已经在 refract 的 SSH ramdisk 里（上一步留下的）时不用再进 DFU，refract 会直接沿用。"

free_gb() {
    df -k "$REPO" | awk 'NR==2 { printf "%d", $4 / 1048576 }'
}

# 文件大小和修改时间（macOS 的 stat -f；GNU 的 stat -c 兜底）
file_sig() {
    stat -L -f '%z:%m' "$1" 2>/dev/null || stat -L -c '%s:%Y' "$1" 2>/dev/null
}

sha_ok() {
    if command -v shasum >/dev/null 2>&1; then
        printf '%s  %s\n' "$2" "$1" | shasum -a 256 -c - >/dev/null 2>&1
    else
        printf '%s  %s\n' "$2" "$1" | sha256sum -c - >/dev/null 2>&1
    fi
}

# ======================================================================
# 读 refract 的系统记录（slots list --json，只读，不碰设备）
# ======================================================================
# 下面的 Python 源码里不用单引号，整段放在 shell 单引号里。
# 输出给人看的行（两个空格开头），以及 KEY=VALUE 行给 shell 读。
# 注意 --json 里的 installed 要求「本次 USB 连接已识别过分区」，这里看 install_status（planned / unverified / installed）。

# 单系统：
#   旧系统 = --old-system 指定的记录（delete-old 删掉它）
#   新系统 = 分区是 s1/s2 的记录（new-record 建它）
#   除这两条以外还有任何系统记录都不行：kbtoken 只在容器里只有这一个系统时才开启。
SINGLE_STATUS_PY='
import json, sys
old_id, want_id, native, version = sys.argv[1:5]
d = json.load(sys.stdin)
systems = d.get("systems", {})
content = {row.get("slice"): row.get("content") for row in d.get("slices", [])}
problems = []
old = None
new = []
others = []
def pair(r):
    return (r.get("system"), r.get("data"))
def names(r):
    n = r.get("names", {})
    return (n.get("system"), n.get("data"))
for sid, r in sorted(systems.items()):
    if old_id and sid == old_id:
        old = r
    elif pair(r) == (1, 2):
        new.append((sid, r))
    else:
        others.append("%s（s%s/s%s）" % ((sid,) + pair(r)))
if old is not None:
    print("  旧系统 %s：s%s/s%s  卷名 %s / %s  版本 %s  状态 %s" % (
        (old_id,) + pair(old) + names(old) + (old.get("version"), old.get("install_status"))))
    if {1, 2} & set(pair(old)):
        problems.append("旧系统 %s 在 s1/s2 上。重装 s1/s2 上已有的系统不用 --old-system，直接从 wipe-install 重跑" % old_id)
elif old_id:
    print("  旧系统 %s：记录里没有（已删除，或编号写错了）" % old_id)
new_id, new_status, new_ok = "", "", 0
if len(new) > 1:
    problems.append("s1/s2 上有多条系统记录：" + "、".join(s for s, _ in new))
elif new:
    new_id, r = new[0]
    new_status = r.get("install_status") or ""
    cfg = r.get("config") or {}
    print("  新系统 %s：s1/s2  卷名 %s / %s  状态 %s  配置 %s" % (
        (new_id,) + names(r) + (new_status, json.dumps(cfg, ensure_ascii=False))))
    bad = []
    if r.get("version") != version:
        bad.append("版本是 %s，不是 %s" % (r.get("version"), version))
    if cfg.get("data_protection") != "encrypted":
        bad.append("Data 保护是 %s，不是 encrypted" % cfg.get("data_protection"))
    if want_id and new_id != want_id:
        bad.append("编号不是之前记下的 %s" % want_id)
    problems.extend("新系统 %s：%s" % (new_id, b) for b in bad)
    new_ok = 0 if bad else 1
    if old is not None:
        problems.append("旧系统 %s 还在，s1/s2 上却已经有新记录 %s（本流程先删旧系统再建新记录）" % (old_id, new_id))
else:
    print("  新系统（s1/s2）：还没有建记录")
if others:
    problems.append("还有其他系统记录：" + "、".join(others)
                    + "。单系统要求设备上只有这一个系统：用 --old-system 指定要删的那个，其余的先用 refract.py slots delete 处理")
s1, s2 = content.get(1), content.get(2)
def shown(v):
    return "（已清空）" if v is None else v
nat_sys, nat_data = native + " Sys", native + " Data"
ok1 = s1 == nat_sys or (new_id and s1 in (None, new_id + " Sys"))
ok2 = s2 == nat_data or (new_id and s2 in (None, new_id + " Data"))
if not (ok1 and ok2):
    problems.append("s1/s2 的记录内容是 %s / %s：既不是原机 iPadOS，也不属于新系统" % (shown(s1), shown(s2)))
taken = set(systems) - ({old_id} if old is not None else set())
n = 1
while "%s-%d" % (version, n) in taken:
    n += 1
print("  s1 = %s  s2 = %s  设备 ECID %s  donor 快照%s" % (
    shown(s1), shown(s2), d.get("device_id") or "未绑定", "可用" if d.get("donor_ready") else "不可用"))
for p in problems:
    print("  [不符] " + p)
print("OLD=" + ("present" if old is not None else "absent"))
print("OLD_PAIR=" + ("s%s/s%s" % pair(old) if old is not None else ""))
print("OLD_NAMES=" + ("%s / %s" % names(old) if old is not None else ""))
print("NEW_ID=" + new_id)
print("NEW_STATUS=" + new_status)
print("NEW_OK=%d" % new_ok)
print("PRED_ID=" + (new_id or "%s-%d" % (version, n)))
print("S1=%s" % shown(s1))
print("S2=%s" % shown(s2))
print("S1_NATIVE=%d" % (1 if s1 == nat_sys else 0))
print("S2_NATIVE=%d" % (1 if s2 == nat_data else 0))
print("DONOR=%d" % (1 if d.get("donor_ready") else 0))
print("DEVICE=%s" % (d.get("device_id") or ""))
print("RESULT=" + ("bad" if problems else "ok"))
'

# 双系统：
#   目标记录 = --system 指定的，或之前记下的，或唯一一条不在 s1/s2 上的 macos12 记录；都没有时 new-record 新建
#   s1/s2 必须仍是原机内容、不属于任何系统；别的系统不能占用目标分区
DUAL_STATUS_PY='
import json, sys
want_id, saved_id, want_slices, default_slices, native, version = sys.argv[1:7]
d = json.load(sys.stdin)
systems = d.get("systems", {})
content = {row.get("slice"): row.get("content") for row in d.get("slices", [])}
problems = []
def pair(r):
    return (r.get("system"), r.get("data"))
def names(r):
    n = r.get("names", {})
    return (n.get("system"), n.get("data"))
def parse(text):
    a, b = text.split("/")
    return (int(a), int(b))
want_pair = parse(want_slices) if want_slices else None
sid = want_id or saved_id
rec = None
if sid:
    rec = systems.get(sid)
    if rec is None:
        if want_id:
            problems.append("没有系统记录 %s（refract.py slots list 查看现有编号；要新建就不要给 --system）" % sid)
        else:
            problems.append("之前记下的系统 %s 已经不在记录里。确认后删掉进度文件里的 dual_system_id 一行再重跑" % sid)
else:
    cands = sorted(s for s, r in systems.items()
                   if r.get("version") == version and not ({1, 2} & set(pair(r))))
    if len(cands) == 1:
        sid = cands[0]
        rec = systems[sid]
        print("  自动选中已有的 %s 记录 %s（要换一条用 --system）" % (version, sid))
    elif len(cands) > 1:
        problems.append("有多条 %s 记录（%s），用 --system 指定要装的那条" % (version, "、".join(cands)))
if rec is not None:
    use_pair = pair(rec)
    print("  记录 %s：s%s/s%s  卷名 %s / %s  状态 %s  配置 %s" % (
        (sid,) + use_pair + names(rec) + (rec.get("install_status"), json.dumps(rec.get("config"), ensure_ascii=False))))
    if rec.get("version") != version:
        problems.append("%s 的版本是 %s，不是 %s" % (sid, rec.get("version"), version))
    if {1, 2} & set(use_pair):
        problems.append("%s 占用 s1/s2：那是单系统的布局，双系统要保留 iPadOS" % sid)
    if want_pair and use_pair != want_pair:
        problems.append("%s 的分区是 s%s/s%s，不是 --slices 给的 s%s/s%s" % ((sid,) + use_pair + want_pair))
else:
    use_pair = want_pair or parse(default_slices)
    if not problems:
        print("  还没有 %s 记录：new-record 会在 s%d/s%d 上新建" % ((version,) + use_pair))
for other, r in sorted(systems.items()):
    if rec is not None and other == sid:
        continue
    op = set(pair(r))
    if op & {1, 2}:
        problems.append("系统 %s 占用 s1/s2（iPadOS 的分区）；没装过的记录可以用 refract.py slots delete %s 只删记录" % (other, other))
    elif op & set(use_pair):
        problems.append("系统 %s 占用了 s%s/s%s 中的分区" % ((other,) + tuple(use_pair)))
nat_sys, nat_data = native + " Sys", native + " Data"
for n, want in ((1, nat_sys), (2, nat_data)):
    if content.get(n) != want:
        problems.append("s%d 的记录内容是 %s，不是原机的 %s（iPadOS 可能已经不在）" % (n, content.get(n), want))
taken = set(systems)
n = 1
while "%s-%d" % (version, n) in taken:
    n += 1
print("  s1 = %s  s2 = %s  设备 ECID %s  donor 快照%s" % (
    content.get(1), content.get(2), d.get("device_id") or "未绑定", "可用" if d.get("donor_ready") else "不可用"))
for p in problems:
    print("  [不符] " + p)
print("SYS_ID=" + (sid if rec is not None else ""))
print("PAIR=%s/%s" % tuple(use_pair))
print("STATUS=" + ((rec.get("install_status") or "") if rec is not None else ""))
print("PRED_ID=%s-%d" % (version, n))
print("RESULT=" + ("bad" if problems else "ok"))
'

STATUS_REPORT=""
status_val() {
    printf '%s\n' "$STATUS_REPORT" | sed -n "s/^$1=//p" | tail -n 1
}

# 跑一段状态 Python，打印给人看的行；记录自相矛盾时停止（$1 = 停止时的说明）
run_status_py() {
    rsp_what=$1
    rsp_code=$2
    shift 2
    require_py
    rsp_json=$(refract_user slots list --json 2>>"$LOG") || die "slots list 失败（见日志）"
    printf '%s\n' "$rsp_json" >> "$LOG"
    STATUS_REPORT=$(printf '%s' "$rsp_json" | "$PY" -I -c "$rsp_code" "$@" 2>&1) || true
    printf '%s\n' "$STATUS_REPORT" | grep -v '^[A-Z_0-9]*=' | say_block
    case $STATUS_REPORT in
        *RESULT=ok*) ;;
        *) die "系统记录与${rsp_what}的预期不符（见上）。不要继续写盘；先核对 refract.py slots list 的输出。" ;;
    esac
}

# 单系统：读进度到 SS_* 变量
OLD_ID=""
single_status() {
    run_status_py "单系统流程" "$SINGLE_STATUS_PY" "$OLD_ID" "$(state_get new_system_id)" "$NATIVE" "$VERSION"
    SS_OLD=$(status_val OLD)
    SS_OLD_PAIR=$(status_val OLD_PAIR)
    SS_OLD_NAMES=$(status_val OLD_NAMES)
    SS_NEW_ID=$(status_val NEW_ID)
    SS_NEW_STATUS=$(status_val NEW_STATUS)
    SS_NEW_OK=$(status_val NEW_OK)
    SS_PRED_ID=$(status_val PRED_ID)
    SS_S1=$(status_val S1)
    SS_S2=$(status_val S2)
    SS_S1_NATIVE=$(status_val S1_NATIVE)
    SS_S2_NATIVE=$(status_val S2_NATIVE)
    SS_DONOR=$(status_val DONOR)
    SS_DEVICE=$(status_val DEVICE)
}

# 双系统：读进度到 DS_* 变量
DUAL_ID=""
DUAL_SLICES=""
dual_status() {
    run_status_py "双系统流程" "$DUAL_STATUS_PY" "$DUAL_ID" "$(state_get dual_system_id)" "$DUAL_SLICES" \
        "$DUAL_DEFAULT_SLICES" "$NATIVE" "$VERSION"
    DS_ID=$(status_val SYS_ID)
    DS_PAIR=$(status_val PAIR)
    DS_STATUS=$(status_val STATUS)
    DS_PRED_ID=$(status_val PRED_ID)
    DS_SYS=${DS_PAIR%/*}
    DS_DATA=${DS_PAIR#*/}
}

# 双系统：要装的系统编号（dry-run 时用预计的编号演示）
resolve_dual_id() {
    if [ -n "$DS_ID" ]; then
        DUAL_TARGET=$DS_ID
    elif [ "$DRY_RUN" = 1 ]; then
        DUAL_TARGET=${DS_PRED_ID:-$VERSION-1}
        warn "还没有双系统记录，按预计的编号 ${DUAL_TARGET} 演示"
    else
        die "还没有双系统记录：先跑 $ME --layout dual --phase new-record"
    fi
}

# 单系统：新系统的编号（new-record 记下的，其次 s1/s2 上的那条；dry-run 时用预计的编号演示）
resolve_new_id() {
    NEW_ID=$(state_get new_system_id)
    if [ -z "$NEW_ID" ]; then NEW_ID=${SS_NEW_ID:-}; fi
    if [ -z "$NEW_ID" ]; then
        if [ "$DRY_RUN" = 1 ]; then
            NEW_ID=${SS_PRED_ID:-$VERSION-1}
            warn "还没有新系统记录，按预计的编号 ${NEW_ID} 演示"
        else
            die "还没有新系统记录：先跑 $ME --layout single --phase new-record"
        fi
    fi
}

# ======================================================================
# 阶段 prepare：主机准备（不碰 iPad）
# ======================================================================
DID_BOOTSTRAP=0

do_bootstrap() {
    say "运行 tools/bootstrap.sh（仓库内 Python、依赖、gaster、checkra1n…，需要网络）"
    run sh -c 'cd "$1" && sh tools/bootstrap.sh' sh "$REPO" || die "bootstrap 失败（见上面的输出）"
    DID_BOOTSTRAP=1
    resolve_py
}

run_doctor() {
    run_ro sh -c 'cd "$1" && "$2" tools/doctor.py --target "$3"' sh "$REPO" "$PY" "$TARGET"
}

# 准备一个 IPSW：$1 文件名 $2 下载地址 $3 sha256 $4 本地已有的文件（可空）
fetch_ipsw() {
    fi_name=$1 fi_url=$2 fi_sha=$3 fi_src=$4
    fi_path=$REPO/ipsw/$fi_name
    fi_stamp=$WORK/ipsw-$fi_name.verified
    if [ -n "$fi_src" ]; then
        [ -f "$fi_src" ] || die "找不到 ${fi_src}"
        if [ -L "$fi_path" ] && [ "$(readlink "$fi_path")" = "$fi_src" ]; then
            :
        elif [ -e "$fi_path" ] || [ -L "$fi_path" ]; then
            die "ipsw/$fi_name 已经存在，而且不是指向 $fi_src 的链接。先把它挪走，或者不给 --ipsw-* 用已有的文件。"
        else
            run ln -s "$fi_src" "$fi_path" || die "链接 $fi_src 失败"
        fi
    fi
    if [ -f "$fi_path" ] && [ -f "$fi_stamp" ]; then
        if [ "$(cat "$fi_stamp")" = "$(file_sig "$fi_path") $fi_sha" ]; then
            say "  ok：${fi_name}（之前已校验，大小和修改时间没变）"
            return 0
        fi
    fi
    if [ -f "$fi_path" ]; then
        say "  校验 $fi_name 的 sha256（十几 GB 要一两分钟）…"
        if sha_ok "$fi_path" "$fi_sha"; then
            say "  ok：$fi_name sha256 正确"
            if [ "$DRY_RUN" != 1 ]; then
                printf '%s %s\n' "$(file_sig "$fi_path")" "$fi_sha" > "$fi_stamp"
            fi
            return 0
        fi
        if [ -n "$fi_src" ]; then
            die "$fi_src 的 sha256 不对（应为 ${fi_sha}）。换一个完整的文件再试。"
        fi
        say "  $fi_name 不完整或校验不对：尝试续传"
    elif [ -n "$fi_src" ] && [ "$DRY_RUN" = 1 ]; then
        return 0
    fi
    run curl -L --fail --retry 3 -C - -o "$fi_path" "$fi_url" || die "下载 $fi_name 失败。
  重跑 prepare 会续传；如果反复失败（例如文件已完整但内容不对），把 ipsw/$fi_name 改名后重跑，会从头下载。"
    if [ "$DRY_RUN" = 1 ]; then return 0; fi
    if sha_ok "$fi_path" "$fi_sha"; then
        say "  ok：$fi_name 下载完成，sha256 正确"
        printf '%s %s\n' "$(file_sig "$fi_path")" "$fi_sha" > "$fi_stamp"
    else
        mv "$fi_path" "$fi_path.bad-$TS"
        die "$fi_name 的 sha256 不对，坏文件已改名为 $fi_name.bad-${TS}（确认后可自行删除）。重跑 prepare 会重新下载。"
    fi
}

phase_prepare() {
    check_checkout

    say ""
    say "子模块："
    pp_sm=$(git -C "$REPO" submodule status --recursive) || die "git submodule status 失败"
    printf '%s\n' "$pp_sm" | say_block
    pp_missing=$(printf '%s\n' "$pp_sm" | grep -c '^-' || true)
    pp_changed=$(printf '%s\n' "$pp_sm" | grep -c '^+' || true)
    pp_conflict=$(printf '%s\n' "$pp_sm" | grep -c '^U' || true)
    if [ "$pp_conflict" != 0 ]; then
        die "有子模块处于合并冲突状态（U），请先手动处理"
    fi
    if [ "$pp_changed" != 0 ]; then
        warn "有 $pp_changed 个子模块检出的提交与记录不同（+）。本脚本不会改动它们。"
    fi
    if [ "$pp_missing" != 0 ]; then
        if [ "$pp_changed" != 0 ]; then
            die "有未初始化的子模块（-），但同时有子模块检出与记录不同（+）：
  git submodule update 会把后者切回记录的提交。请手动只初始化缺的那几个：
  git -C $(shq "$REPO") submodule update --init -- <路径>"
        fi
        run git -C "$REPO" submodule update --init --recursive || die "子模块初始化失败"
    else
        say "  子模块都已初始化，跳过"
    fi

    say ""
    if [ "$FORCE_BOOTSTRAP" = 1 ]; then
        do_bootstrap
    elif [ -z "$PY_OVERRIDE" ] && [ ! -x "$REPO/.venv/bin/python" ]; then
        do_bootstrap
    else
        say "已有 Python 环境（$(py_show)），跳过 bootstrap（要重跑加 --bootstrap；环境检查不过时会自动重跑）"
    fi
    require_py

    say ""
    say "IPSW（可续传，sha256 校验）："
    run mkdir -p "$REPO/ipsw"
    fetch_ipsw "$IPSW_IPAD" "$IPSW_IPAD_URL" "$IPSW_IPAD_SHA" "$IPSW_IPAD_SRC"
    fetch_ipsw "$IPSW_MAC" "$IPSW_MAC_URL" "$IPSW_MAC_SHA" "$IPSW_MAC_SRC"

    say ""
    say "环境检查（tools/doctor.py）："
    if [ "$SKIP_DOCTOR" = 1 ]; then
        warn "按 --skip-doctor 跳过环境检查"
    elif [ "$DRY_RUN" = 1 ]; then
        say "\$ (cd $(shq "$REPO") && $(py_show) tools/doctor.py --target $TARGET)   # 有 [ERROR] 时先重跑 bootstrap，仍有就停止"
    elif run_doctor; then
        say "环境检查通过"
    else
        if [ "$DID_BOOTSTRAP" = 0 ] && [ -z "$PY_OVERRIDE" ]; then
            warn "环境检查有错误：重跑一次 bootstrap 后再查"
            do_bootstrap
            run_doctor || die "环境检查仍有错误（见上面的 [ERROR] 行）。修好后重跑 prepare；确实要跳过用 --skip-doctor。"
        else
            die "环境检查有错误（见上面的 [ERROR] 行）。修好后重跑 prepare；确实要跳过用 --skip-doctor。"
        fi
    fi
    say ""
    say "主机准备完成。到这里还没有碰过 iPad。"
}

# ======================================================================
# 阶段 preflight：检出、空间、IPSW、挂载残留、state 备份、系统记录
# ======================================================================
phase_preflight() {
    if [ "$(id -u)" = 0 ]; then die "不要用 sudo 运行本脚本"; fi
    check_checkout
    require_py
    say ""
    say "本脚本用到的 refract 功能："
    check_features

    say ""
    pf_free=$(free_gb || true)
    [ -n "$pf_free" ] || die "读不到可用磁盘空间（df -k $(shq "$REPO")）"
    say "可用磁盘空间：${pf_free} GB（$REPO 所在的卷）"
    if [ "$pf_free" -lt "$MIN_FREE_GB" ]; then
        die "可用空间不到 ${MIN_FREE_GB} GB，全量构建会失败"
    elif [ "$pf_free" -lt "$WARN_FREE_GB" ]; then
        warn "可用空间不到 ${WARN_FREE_GB} GB，全量构建可能紧张"
    fi

    for pf_ipsw in "$IPSW_IPAD" "$IPSW_MAC"; do
        if [ -s "$REPO/ipsw/$pf_ipsw" ]; then
            say "IPSW 在：${pf_ipsw}（$(du -hL "$REPO/ipsw/$pf_ipsw" | cut -f1)）"
        else
            die "缺 IPSW：ipsw/${pf_ipsw}（先跑 $ME --only prepare --force）"
        fi
        if [ ! -f "$WORK/ipsw-$pf_ipsw.verified" ]; then
            warn "$pf_ipsw 还没被 prepare 校验过 sha256"
        fi
    done

    pf_mounts=$(mount | grep -F "$REPO/" || true)
    if [ -n "$pf_mounts" ]; then
        printf '%s\n' "$pf_mounts" | say_block
        die "refract 目录下还挂着镜像（上次构建中断的残留）。先卸载：hdiutil detach <挂载点>"
    fi
    say "refract 目录下没有残留挂载"

    if command -v lsof >/dev/null 2>&1 && lsof -nP -iTCP:"$RAMDISK_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
        warn "本机 $RAMDISK_PORT 端口已有监听（可能是上次留下的 iproxy）。refract 会尝试清理；属于 root 时要 sudo。"
    fi

    if [ -n "${REFRACT_KBTOKEN_DUALBOOT:-}" ]; then
        if [ "$LAYOUT" = single ]; then
            warn "环境里设置了 REFRACT_KBTOKEN_DUALBOOT=${REFRACT_KBTOKEN_DUALBOOT}：本脚本会清掉它（单系统由 refract 自动判定开启）"
        else
            warn "环境里设置了 REFRACT_KBTOKEN_DUALBOOT=${REFRACT_KBTOKEN_DUALBOOT}：本脚本会清掉它（双系统不开 kbtoken，issue #34）"
        fi
    fi

    if command -v pmset >/dev/null 2>&1; then
        if pmset -g batt | grep -q "AC Power"; then
            say "Mac 接着电源"
        else
            warn "Mac 在用电池：构建和写盘要几个小时，请接上电源"
        fi
    fi

    say ""
    check_state_owner
    say "refract/state 的属主与权限正常（不经 sudo 的 slots new / slots set 能写记录）"
    backup_state preflight 0

    say ""
    say "系统与分区记录（只读，不碰设备）："
    run_ro refract_user slots list || die "slots list 失败"
    if [ "$LAYOUT" = dual ]; then preflight_dual; else preflight_single; fi
}

preflight_dual() {
    dual_status
    if [ -n "$DS_ID" ]; then state_set dual_system_id "$DS_ID"; fi
    state_set dual_slices "$DS_PAIR"
    if [ -n "$DS_ID" ]; then
        pfd_what="重装已有的系统 ${DS_ID}（状态 ${DS_STATUS:-未知}）：删掉 s${DS_SYS}/s${DS_DATA} 上现有的卷和其中的全部数据，全新安装"
    else
        pfd_what="新建系统记录（预计编号 ${DS_PRED_ID}），在 s${DS_SYS}/s${DS_DATA} 上全新安装"
    fi
    say_block <<EOF

================ 双系统计划（--layout dual）================
  ${pfd_what}
  不写的：s1（iPadOS System）、s2（iPadOS Data）；s1 和 Preboot 只会被只读挂载（加载 SEP 固件、核对 donor 快照）。
  做完以后：平时直接开机进 iPadOS；进 macOS 要连线引导（DFU + refract boot）。
  Touch ID：kbtoken 保持关闭，只能录入、不能解锁（issue #34：kbtoken 改设备包口令时会覆盖两个系统共用的
    SEP 口令存储，iPadOS 的口令和数据可能永久失效）。iPadOS 里也不要设口令或 Touch ID。
EOF
    say ""
    say "预检通过。接下来：new-record（只改记录，已有记录时跳过）→ build（本机构建）→ wipe-install（写 s${DS_SYS}/s${DS_DATA}）→ boot。"
}

# 单系统预检：没有别的系统、旧系统和新记录的状态、donor 快照；打印整个计划（哪些分区会被清掉）
preflight_single() {
    single_status
    if [ -n "$OLD_ID" ]; then
        if [ "$SS_OLD" = present ]; then
            state_set old_system_seen "$OLD_ID"
        elif [ "$(state_get old_system_seen)" != "$OLD_ID" ]; then
            die "记录里没有系统 ${OLD_ID}（--old-system 写错了？用 refract.py slots list 查看编号）"
        fi
        state_set opt_old_system "$OLD_ID"
    fi
    if [ -z "$SS_DEVICE" ]; then
        warn "系统记录还没有绑定设备 ECID：refract 第一次连上设备时会自动绑定。"
    fi
    if [ "$SS_DONOR" = 1 ]; then
        say ""
        say "donor 快照完整性（只读，不碰设备）："
        run_ro refract_user slots verify || die "donor 快照校验不通过（见上）。覆盖 s1 之后就抓不到新的了，先停下核对。"
    elif [ "$SS_S1_NATIVE" = 1 ]; then
        warn "还没有 donor 快照：wipe-install 进 ramdisk 后、覆盖 s1 之前，refract 会自动从 s1 抓一份
  （也可以提前手动抓：refract.py --device $DEVICE slots snapshot，需要 DFU）。装完以后本脚本会再备份一次 state/。"
    else
        die "s1 上已经不是原机系统，而 donor 快照不可用：refract 会拒绝写 s1（refract.py system_binding）。先停下核对。"
    fi

    pfs_old_state="没有（不给 --old-system 就不删任何旧系统）"
    if [ -n "$OLD_ID" ]; then
        if [ "$SS_OLD" = absent ]; then
            pfs_old_state="${OLD_ID}：已删除"
        else
            pfs_old_state="${OLD_ID}（${SS_OLD_PAIR}，卷名 ${SS_OLD_NAMES}）：delete-old 会删除"
        fi
    fi
    pfs_new_state="还没建（new-record 会建，预计编号 ${SS_PRED_ID}）"
    if [ -n "$SS_NEW_ID" ]; then pfs_new_state="${SS_NEW_ID}，状态 ${SS_NEW_STATUS}"; fi
    say_block <<EOF

================ 单系统计划（--layout single）================
  现在（记录里）：
    s1 = ${SS_S1}   s2 = ${SS_S2}   （${NATIVE} Sys / ${NATIVE} Data 就是原机 iPadOS 的系统和加密数据）
    旧系统：${pfs_old_state}
    新系统（s1/s2）：${pfs_new_state}

  会永久清除的：
    1. delete-old（给了 --old-system 时）：删除旧系统的两个卷和其中的全部数据
       （refract.py slots delete <旧系统>；之后 iPadOS 还在，照常能自己开机）
    2. wipe-install：删除 s2（iPadOS 的全部数据：照片、App、设置……），清空 s1（iPadOS 系统），
       在 s1/s2 上全新安装 macOS 12.6（refract.py install --system <新编号>，分区 1/2 = 覆盖 s1s2 安装）
  不写的：Hardware、Preboot、Update、VM 等辅助卷（Preboot 只读挂载，用来加载 SEP 固件）。
  做完以后：
    - iPad 上只有 macOS，只能连线引导：每次开机都要进 DFU，再在这台 Mac 上运行 refract boot；
      直接按电源键开机进不了任何系统（卡苹果标志、反复重启或停在恢复模式），这是预期的。
    - 容器里只有这一个系统时 refract 自动开启 kbtoken，Touch ID 可以录入、可以解锁。
    - 想回到 iPadOS 只能用 Finder 恢复，那会让 refract 的记录、IM4M、donor 快照全部作废。
  需要的数据现在就自己导出。不要用 Finder 恢复 iPad。
EOF
    say ""
    say "预检通过。接下来：delete-old（有旧系统时写设备）→ new-record（只改记录）→ build（本机构建）→ wipe-install（写 s1/s2）→ boot。"
}

# ======================================================================
# 阶段 build：在本机全量构建（不碰设备）
# ======================================================================
report_build() {
    rb_id=$1
    say ""
    say "构建报告（${rb_id}）："
    rb_lse=$(grep -h 'lse_tramp 放置' "$LOG" 2>/dev/null | grep -v -e '本次日志里没有' -e '日志里没找到' | tail -n 1 || true)
    if [ -n "$rb_lse" ]; then
        say "  $rb_lse"
    else
        say "  本次日志里没有「lse_tramp 放置」一行（用户态改写层可能是复用的缓存）"
    fi
    rb_json=$REPO/build/systems/$rb_id/macos-userland.json
    if [ -f "$rb_json" ]; then
        "$PY" -I -c '
import json, sys
d = json.load(open(sys.argv[1]))
r = (d.get("dsc") or {}).get("patch_reports", {}).get("lse_tramp")
print("  macos-userland.json 的 lse_tramp：" + (json.dumps(r, ensure_ascii=False) if r is not None else "没有记录"))
' "$rb_json" 2>&1 | say_block || true
    fi
    rb_worst=$(grep -h 'lse_tramp 没放下最多的镜像' "$LOG" 2>/dev/null | tail -n 1 || true)
    if [ -n "$rb_worst" ]; then say "  $rb_worst"; fi
    # 这一行由安装（patch-rootfs 的 Touch ID 补丁）打印，build 本身不打印
    rb_kb=$(grep -h '设备包口令（kbtoken）' "$LOG" 2>/dev/null | tail -n 2 || true)
    if [ -n "$rb_kb" ]; then
        if [ "$LAYOUT" = single ]; then
            say "  kbtoken 决定（单系统应当是「开启——单系统」）："
        else
            say "  kbtoken 决定（双系统应当是「不开启」）："
        fi
        printf '%s\n' "$rb_kb" | sed 's/^/    /' | say_block
    fi
    for rb_n in iBSS iBEC DT TC KC; do
        rb_f=$REPO/build/systems/$rb_id/boot_$rb_n.img4
        if [ -s "$rb_f" ]; then
            say "  boot_$rb_n.img4  $(wc -c < "$rb_f" | tr -d ' ') 字节"
        else
            say "  boot_$rb_n.img4  缺"
        fi
    done
}

phase_build() {
    if [ "$LAYOUT" = single ]; then phase_build_single; else phase_build_dual; fi
}

phase_build_dual() {
    require_done new-record
    dual_status
    resolve_dual_id
    bu_wd=$REPO/build/systems/$DUAL_TARGET
    bu_moved=$(state_get build_workdir_moved)
    if [ -z "$bu_moved" ] && [ -d "$bu_wd" ] && [ -z "$(state_get wi_started)" ]; then
        bu_dest=$BACKUPS/build-$DUAL_TARGET-pre-reinstall-$TS
        say "把旧工作目录挪到备份，保证这次是全量构建（不删除任何文件）："
        run mkdir -p "$BACKUPS"
        run mv "$bu_wd" "$bu_dest" || die "挪走旧工作目录失败。可能有 root 所有的文件：
  sudo mv $(shq "$bu_wd") $(shq "$bu_dest") 后重跑 build。"
        state_set build_workdir_moved "$bu_dest"
    elif [ -n "$bu_moved" ]; then
        say "旧工作目录之前已挪到：$bu_moved"
    fi

    say ""
    say "全量构建 ${DUAL_TARGET}（DSC/Mach-O 改写、内核、启动组件，可能要一个小时以上；只在本机，不碰 iPad）"
    say "注意：构建完成后不要单独 boot。s${DS_SYS}/s${DS_DATA} 上如果还有以前装的 macOS（可能开着 kbtoken），必须先 wipe-install。"
    unset REFRACT_KBTOKEN_DUALBOOT || true
    need_sudo
    run refract_root build --system "$DUAL_TARGET" || die "构建失败（见上面的报错）。修好后：$ME --layout dual --phase build"
    report_build "$DUAL_TARGET"
}

phase_build_single() {
    require_done new-record
    single_status
    resolve_new_id
    if [ "$SS_OLD" != absent ]; then
        need_state "旧系统 ${OLD_ID} 还在：先跑 delete-old"
    fi
    say ""
    say "全量构建 ${NEW_ID}（DSC/Mach-O 改写、内核、启动组件，可能要一个小时以上；只在本机，不碰 iPad）"
    say "目的：确认构建没问题再去清 iPadOS。装完以后 wipe-install 还会再 build 一次（TrustCache 要收进安装产出的 cdhash）。"
    unset REFRACT_KBTOKEN_DUALBOOT || true
    need_sudo
    run refract_root build --system "$NEW_ID" || die "构建失败（见上面的报错）。iPadOS 还在，不受影响。修好后：$ME --layout single --phase build"
    report_build "$NEW_ID"
}

# ======================================================================
# 单系统阶段 delete-old：删除 --old-system 指定的旧系统（refract.py slots delete）
# ======================================================================
# 为什么先删旧系统、再覆盖 s1/s2（而不是反过来）：
#   1. kbtoken 是否开启在安装时（patch-rootfs → touchid_enroll.kbtoken_policy）决定：记录里还有别的系统就不开。
#      先装后删的话，新系统装好时旧系统还在，kbtoken 不会开，删完还得重装一遍。
#   2. 新记录的编号和卷名取最小空号/不重名（core/slots.py next_id、default_name）：旧的还在时新系统会叫
#      macos12-2「macOS 12 (2)」，以后改不回来（refract 不提供改编号）。
#   3. 删完旧系统、覆盖之前，iPadOS 原样在 s1/s2 上，iPad 还能自己开机；中间任何一步失败都有退路。
phase_delete_old() {
    require_done preflight
    if [ -z "$OLD_ID" ]; then
        say "没有指定 --old-system：没有要删的旧系统，跳过。"
        return 0
    fi
    single_status
    if [ "$SS_OLD" = absent ]; then
        if [ "$(state_get old_system_seen)" != "$OLD_ID" ] && [ "$DRY_RUN" != 1 ]; then
            die "记录里没有系统 ${OLD_ID}，本脚本也没见过它（--old-system 写错了？）"
        fi
        say "旧系统 ${OLD_ID} 的记录已经不在，跳过删除。"
        state_set old_deleted "${OLD_ID} 之前已删除（$(now) 核对）"
        return 0
    fi
    if [ -n "$SS_NEW_ID" ]; then
        die "s1/s2 上已经有新记录 ${SS_NEW_ID}，但旧系统还在。这不是本流程会走到的状态，先停下核对。"
    fi
    if [ "$SS_S1_NATIVE" != 1 ] || [ "$SS_S2_NATIVE" != 1 ]; then
        die "s1/s2 的记录内容不是原机 iPadOS（${SS_S1} / ${SS_S2}），先停下核对。"
    fi
    say_block <<EOF

======== 删除旧系统 ${OLD_ID}（写设备）========
  refract.py slots delete ${OLD_ID}，会永久删除：
    ${SS_OLD_PAIR} 上的两个卷（${SS_OLD_NAMES}）：这个系统的用户、文件、设置全部没了
  然后删除记录 ${OLD_ID} 和工作目录 build/systems/${OLD_ID}（工作目录先由本脚本挪到备份目录，不删）。
  refract 只删卷名与记录一致的卷（core/slots_cli.py cmd_delete），s1/s2 和辅助卷不删、不写。
  删加密的 Data 卷要先加载 SEP（固件从 Preboot 或 donor 快照读取）。
  做完以后：iPadOS 还在 s1/s2 上，iPad 照常能自己开机进 iPadOS。

准备：
${DFU_HOWTO}
EOF
    confirm_typed delete-old
    backup_state delete-old "$SS_DONOR"

    do_wd=$REPO/build/systems/$OLD_ID
    if [ -z "$(state_get old_workdir_moved)" ] && [ -d "$do_wd" ]; then
        do_dest=$BACKUPS/build-$OLD_ID-deleted-$TS
        say "把旧工作目录挪到备份（slots delete 会删这个目录；这里先挪走，不删除任何文件）："
        run mkdir -p "$BACKUPS"
        run mv "$do_wd" "$do_dest" || die "挪走旧工作目录失败。可能有 root 所有的文件：
  sudo mv $(shq "$do_wd") $(shq "$do_dest") 后重跑 delete-old。"
        state_set old_workdir_moved "$do_dest"
    fi

    need_sudo
    run refract_root slots delete "$OLD_ID" || die "slots delete 没有完成（见上）。
  iPadOS（s1/s2）没被动过，正常开机就进 iPadOS。
  旧系统的卷可能已经删掉一个；修好原因、让 iPad 进 DFU 后重跑：$ME --layout single --phase delete-old
  （refract 只会删记录里还在、卷名对得上的卷）。SEP 没应答时先把 iPad 断电重启一次。"
    if [ "$DRY_RUN" = 1 ]; then return 0; fi
    single_status
    [ "$SS_OLD" = absent ] || die "slots delete 返回成功，但记录里 ${OLD_ID} 还在，先停下核对。"
    state_set old_deleted "$(now)"
    say ""
    say "旧系统已删除。iPad 现在留在 SSH ramdisk 里；接下来的 new-record、build 不需要 iPad。"
    say "wipe-install 时 iPad 还在 ramdisk 里就直接沿用；如果期间它重启了（进了 iPadOS），到时候先让它进 DFU。"
}

# ======================================================================
# 阶段 new-record：建新系统记录（不碰设备）
# ======================================================================
phase_new_record() {
    if [ "$LAYOUT" = single ]; then phase_new_record_single; else phase_new_record_dual; fi
}

# slots new 的参数（--name 可选）
slots_new() {
    if [ -n "$NEW_NAME" ]; then
        run refract_user slots new "$VERSION" --slices "$1" --name "$NEW_NAME"
    else
        run refract_user slots new "$VERSION" --slices "$1"
    fi
}

phase_new_record_single() {
    require_done delete-old
    single_status
    if [ "$SS_OLD" != absent ]; then
        need_state "旧系统 ${OLD_ID} 还在：先跑 delete-old"
    fi
    if [ -n "$SS_NEW_ID" ]; then
        [ "$SS_NEW_OK" = 1 ] || die "s1/s2 上的记录 ${SS_NEW_ID} 和预期不符（见上），先停下核对。"
        say "新系统记录已经在：${SS_NEW_ID}（s1/s2），跳过。"
        state_set new_system_id "$SS_NEW_ID"
        apply_pending_settings "$SS_NEW_ID"
        return 0
    fi
    say_block <<EOF
新建系统记录（只改 refract 的记录 state/…/volumes.json，不碰设备）：
  refract.py slots new ${VERSION} --slices 1/2${NEW_NAME:+ --name "${NEW_NAME}"}
  - 分区 1/2 = 覆盖 s1s2 安装（core/slots.py OVERWRITE_PAIR）。不给 --slices 时 refract 默认也是它，这里写明，结果确定。
  - 编号取最小空号（预计 ${SS_PRED_ID}），配置取目标默认值（features macos、Data 加密）。
  这一步之后 iPadOS 仍然完好；真正覆盖 s1/s2 是 wipe-install。
EOF
    check_state_owner
    slots_new 1/2 || die "slots new 失败（见上）。
  报 PermissionError 的话：sudo chown -R \"$(id -u):$(id -g)\" $(shq "$REPO/state") 后重跑 $ME --layout single --phase new-record"
    if [ "$DRY_RUN" = 1 ]; then
        apply_pending_settings "${SS_PRED_ID:-$VERSION-1}"
        return 0
    fi
    single_status
    { [ -n "$SS_NEW_ID" ] && [ "$SS_NEW_OK" = 1 ]; } || die "新记录和预期不符（见上），先停下核对。"
    state_set new_system_id "$SS_NEW_ID"
    say "新系统记录：${SS_NEW_ID}（s1/s2，Data 加密）"
    apply_pending_settings "$SS_NEW_ID"
}

phase_new_record_dual() {
    require_done preflight
    dual_status
    if [ -n "$DS_ID" ]; then
        say "已有系统记录 ${DS_ID}（s${DS_SYS}/s${DS_DATA}），不用新建；wipe-install 会在它上面重装。"
        state_set dual_system_id "$DS_ID"
        apply_pending_settings "$DS_ID"
        return 0
    fi
    say_block <<EOF
新建系统记录（只改 refract 的记录 state/…/volumes.json，不碰设备）：
  refract.py slots new ${VERSION} --slices ${DS_PAIR}${NEW_NAME:+ --name "${NEW_NAME}"}
  - 一定要写 --slices：不写时 refract 默认覆盖 s1/s2，iPadOS 会被作废。
  - 编号取最小空号（预计 ${DS_PRED_ID}），配置取目标默认值（features macos、Data 加密）。
  - 记录只是计划：安装时 refract 会核对设备上 s${DS_SYS}/s${DS_DATA} 已有卷的卷名，对不上（例如被别的卷占着）就拒绝。
EOF
    check_state_owner
    slots_new "$DS_PAIR" || die "slots new 失败（见上）。
  报 PermissionError 的话：sudo chown -R \"$(id -u):$(id -g)\" $(shq "$REPO/state") 后重跑 $ME --layout dual --phase new-record"
    if [ "$DRY_RUN" = 1 ]; then
        apply_pending_settings "$DS_PRED_ID"
        return 0
    fi
    DUAL_ID=""
    dual_status
    [ -n "$DS_ID" ] || die "slots new 返回成功，但读不到新记录（见上），先停下核对。"
    state_set dual_system_id "$DS_ID"
    state_set dual_slices "$DS_PAIR"
    DUAL_ID=$DS_ID
    say "新系统记录：${DS_ID}（s${DS_SYS}/s${DS_DATA}，Data 加密）"
    apply_pending_settings "$DS_ID"
}

# ======================================================================
# 阶段 wipe-install：全新安装（双系统写 s$SYS/s$DATA，单系统覆盖 s1/s2）
# ======================================================================
install_failed() {
    if_id=$1
    if [ "$LAYOUT" = single ]; then
        if_pair="s1/s2"
    else
        if_pair="s${DS_SYS}/s${DS_DATA}"
    fi
    if [ -f "$REPO/build/systems/$if_id/.checkpoints/@rootfs-stream-complete" ]; then
        say_block <<EOF

安装没有完成，但 rootfs 已经完整写完（有完成标记），失败在补丁/收尾阶段。
  修好原因后重跑：$ME --layout ${LAYOUT} --phase wipe-install
  脚本会改用 patch-rootfs 从断点继续（已完成的补丁跳过），不会再清空 ${if_pair}。
EOF
    else
        say_block <<EOF

安装没有完成，rootfs 也没写完。
  修好原因后重跑：$ME --layout ${LAYOUT} --phase wipe-install（会重新完整安装，再次清空 ${if_pair}）。
EOF
    fi
    if [ "$LAYOUT" = single ]; then
        say "  iPadOS 可能已经被清掉了，而 macOS 还没装完：iPad 现在可能哪个系统都进不去，这是可以续跑的状态。"
        say "  不要用 Finder 恢复。iPad 断电重启后进 DFU，再重跑上面的命令。state/ 备份：$(state_get last_state_backup)"
    else
        say "  在安装完成之前不要启动这个 macOS。iPadOS（s1/s2）没被动过，正常开机就进 iPadOS。"
    fi
    say "  写入断线重发（Broken pipe）多时：用 USB-A 线直连 Mac、不要碰线、不要让 Mac 睡眠。"
    die "wipe-install 失败"
}

# 安装进度：full（从头装）/ resume（rootfs 已写完，patch-rootfs 续跑）/ rebuild-only（已装好，只重建启动包）/
#           reapply（已装好，之后在开关菜单里改了开关：只重跑 patch-rootfs 再 build，不清数据）
install_mode() {
    im_marker=$REPO/build/systems/$1/.checkpoints/@rootfs-stream-complete
    if [ -n "$(state_get wi_installed)" ]; then
        if [ -n "$(state_get settings_reapply)" ]; then printf 'reapply'; else printf 'rebuild-only'; fi
    elif [ -n "$(state_get wi_started)" ] && [ -f "$im_marker" ]; then
        printf 'resume'
    else
        printf 'full'
    fi
}

phase_wipe_install() {
    if [ -n "$(state_get "$(phase_key wipe-install)")" ]; then
        # 只有 --force 才会走到这里：重新开始整个安装
        state_del wi_started
        state_del wi_installed
    fi
    if [ "$LAYOUT" = single ]; then phase_wipe_install_single; else phase_wipe_install_dual; fi
}

phase_wipe_install_dual() {
    require_done build
    require_py
    check_features
    dual_status
    resolve_dual_id
    unset REFRACT_KBTOKEN_DUALBOOT || true

    wi_marker=$REPO/build/systems/$DUAL_TARGET/.checkpoints/@rootfs-stream-complete
    wi_mode=$(install_mode "$DUAL_TARGET")

    say_block <<EOF

======== 写盘计划（${DUAL_TARGET}，System s${DS_SYS}，Data s${DS_DATA}）========
EOF
    case $wi_mode in
        full) say_block <<EOF
  refract install --system ${DUAL_TARGET}（volumes → rootfs → patch-rootfs），然后 build 刷新启动包：
    1. 核对 s${DS_SYS}/s${DS_DATA} 上已有卷的卷名与记录一致，否则拒绝（core/slots_device.py validate_slot_volume_names）
    2. 删除 s${DS_DATA}（如有，连同其中的全部数据），按原号新建加密 Data（新卷密钥）
    3. 删除 s${DS_SYS}（如有）并按原号重建空卷
    4. 写入 macOS 12.6、用户态改写层、补丁；在新 Data 上建 systembag
    5. 设 role，记为已装；双系统下 kbtoken 不开启
  不会写的：s1（iPadOS System）和 Preboot 只会被只读挂载（找 SEP 固件、核对 donor 快照）；s2（iPadOS Data）不挂载、不写。
  需要：设备在 ramdisk 里或处于 DFU。全程约 1–2 小时，不要碰线。

准备：
${DFU_HOWTO}
EOF
            ;;
        resume) say_block <<EOF
  上次安装中断，但 rootfs 已完整写完（${wi_marker}）。
  这次只跑：refract patch-rootfs --system ${DUAL_TARGET}（从断点继续，不清空分区），然后 build 刷新启动包。

准备：
${DFU_HOWTO}
EOF
            ;;
        reapply) say_block <<EOF
  安装已完成；之后在开关菜单里改了开关（$(state_get settings_reapply)）。
  这次只跑：refract patch-rootfs --system ${DUAL_TARGET}（只重跑开关值变了的补丁，不清空分区、不动数据），
  然后 build 刷新启动包（TrustCache 跟着开关变）。

准备：
${DFU_HOWTO}
EOF
            ;;
        rebuild-only) say "  安装已完成，这次只重建启动包：refract build --system $DUAL_TARGET" ;;
    esac

    if [ "$wi_mode" != rebuild-only ]; then
        if [ "$wi_mode" = reapply ]; then confirm_typed apply-settings; else confirm_typed wipe-install; fi
        backup_state wipe-install 0
        need_sudo
        state_set wi_started "$(now)"
        if [ "$wi_mode" = full ]; then
            run refract_root install --system "$DUAL_TARGET" || install_failed "$DUAL_TARGET"
        else
            run refract_root patch-rootfs --system "$DUAL_TARGET" || install_failed "$DUAL_TARGET"
        fi
        if [ "$DRY_RUN" != 1 ]; then
            dual_status
            case $DS_STATUS in
                installed|unverified) ;;
                *) die "安装命令返回成功，但 ${DUAL_TARGET} 没有记为已装（状态 ${DS_STATUS:-无}）。重跑：$ME --layout dual --phase wipe-install" ;;
            esac
        fi
        state_set wi_installed "$(now)"
        state_del settings_reapply
    fi

    say ""
    say "安装后刷新启动包（TrustCache 要包含本次安装产出的 cdhash）："
    need_sudo
    run refract_root build --system "$DUAL_TARGET" || die "安装已完成，但刷新启动包失败。修好后：$ME --layout dual --phase wipe-install（只会重跑 build）"
    report_build "$DUAL_TARGET"
    if grep -h '设备包口令（kbtoken）：开启' "$LOG" >/dev/null 2>&1; then
        die "这次安装把 kbtoken 设成了开启（见日志里的「设备包口令（kbtoken）」一行）。
  双系统下不要启动这个 macOS（issue #34）：检查是否设置了 REFRACT_KBTOKEN_DUALBOOT 或目标里的 touchid_kbtoken_dualboot，
  去掉后用 $ME --layout dual --only wipe-install --force 重装。"
    elif [ "$wi_mode" = full ] && [ "$DRY_RUN" != 1 ] && ! grep -h '设备包口令（kbtoken）：不开启' "$LOG" >/dev/null 2>&1; then
        warn "本次日志里没有 kbtoken 的决定。启动后先用 sudo /usr/libexec/refract-kbtoken --status 确认 kbtoken 没有开启，
  确认之前不要登录（见 post-boot 清单）。"
    fi
    state_del "$(phase_key boot)"
    state_del "$(phase_key post-boot)"
    say ""
    say "安装完成。设备现在还在 ramdisk 里；下一阶段 boot 需要你手动让它进 DFU。"
}

phase_wipe_install_single() {
    require_done build
    require_py
    single_status
    resolve_new_id
    if [ "$SS_OLD" != absent ]; then
        need_state "旧系统 ${OLD_ID} 还在：先跑 delete-old（不然 kbtoken 不会开，见 delete-old 的说明）"
    fi
    if [ -z "$SS_NEW_ID" ]; then
        need_state "s1/s2 上还没有新系统记录：先跑 new-record"
    elif [ "$SS_NEW_OK" != 1 ]; then
        die "新系统记录 ${SS_NEW_ID} 和预期不符（见上），先停下核对。"
    fi
    if [ "$SS_DONOR" != 1 ] && [ "$SS_S1_NATIVE" != 1 ]; then
        die "donor 快照不可用，而 s1 上已经不是原机系统：refract 会拒绝覆盖（refract.py system_binding），也不该冒这个险。"
    fi
    unset REFRACT_KBTOKEN_DUALBOOT || true

    wi_marker=$REPO/build/systems/$NEW_ID/.checkpoints/@rootfs-stream-complete
    wi_mode=$(install_mode "$NEW_ID")
    # 记录里 s1 或 s2 还是原机内容 = iPadOS（或它的一部分）还在，这次要清掉它
    wi_ipados=0
    if [ "$SS_S1_NATIVE" = 1 ] || [ "$SS_S2_NATIVE" = 1 ]; then wi_ipados=1; fi
    say_block <<EOF

======== 写盘计划（${NEW_ID}，System s1，Data s2）========
EOF
    case $wi_mode in
        full)
            if [ "$wi_ipados" = 1 ]; then
                say_block <<EOF
  ！！！这一步会永久清除 iPadOS 和它的全部数据，没有撤销，也没有备份可以还原 ！！！
    - s2（iPadOS Data，加密）整卷删除：照片、App、聊天记录、设置……全部没了，Finder 也恢复不回来；
    - s1（iPadOS 系统）删卷后按原号重建，改用新系统的卷名，写入 macOS 12.6。
EOF
            else
                say_block <<EOF
  ！！！这一步会清空 s1/s2 上现有的内容重新安装（iPadOS 已经不在了）！！！
    - s2 整卷删除重建：上次装的 macOS 里的用户、文件、设置全部没了；
    - s1 删卷后按原号重建，重新写入 macOS 12.6。
EOF
            fi
            say_block <<EOF
  装完以后 iPad 上只有 macOS，而且只能连线引导：每次开机都要进 DFU，在这台 Mac 上运行 refract boot。
  直接按电源键开机进不了任何系统（卡苹果标志、反复重启或停在恢复模式），这是预期的。
  以后想回到 iPadOS 只能用 Finder 恢复，那会让 refract 的记录、IM4M、donor 快照全部作废。

  refract install --system ${NEW_ID}（volumes → rootfs → patch-rootfs），然后 build 刷新启动包：
    1. 门禁：覆盖 s1 必须有 donor 快照（没有时先从 s1 自动抓）；核对设备 ECID 与记录一致
    2. 卷名核对：s1/s2 还是原机卷名 System / Data 时放行（core/slots_device.py validate_slot_volume_names）
    3. 加载 SEP，删除 s2，按 2 号新建加密 Data（新卷密钥）
    4. 删除 s1、按原号重建空卷，role 设为 System（core/flow.py _slot_prepare_volumes）
    5. 写入 macOS 12.6、用户态改写层、补丁；在新 Data 上建 systembag
    6. 设 role，记为已装；记录里没有别的系统、Data 在 s2 → kbtoken 开启
  不写的：Hardware、Preboot、Update、VM 等辅助卷。
  需要：iPad 在 ramdisk 里或处于 DFU。全程约 1–2 小时，不要碰线。

准备：
${DFU_HOWTO}
EOF
            ;;
        resume) say_block <<EOF
  上次安装中断，但 rootfs 已完整写完（${wi_marker}）。iPadOS 已经不在了。
  这次只跑：refract patch-rootfs --system ${NEW_ID}（从断点继续，不清空分区），然后 build 刷新启动包。

准备：
${DFU_HOWTO}
EOF
            ;;
        reapply) say_block <<EOF
  安装已完成；之后在开关菜单里改了开关（$(state_get settings_reapply)）。
  这次只跑：refract patch-rootfs --system ${NEW_ID}（只重跑开关值变了的补丁，不清空分区、不动数据），
  然后 build 刷新启动包（TrustCache 跟着开关变）。

准备：
${DFU_HOWTO}
EOF
            ;;
        rebuild-only) say "  安装已完成，这次只重建启动包：refract build --system ${NEW_ID}" ;;
    esac

    if [ "$wi_mode" != rebuild-only ]; then
        if [ "$wi_mode" = full ] && [ "$wi_ipados" = 1 ]; then
            confirm_typed erase-ipados
        elif [ "$wi_mode" = reapply ]; then
            confirm_typed apply-settings
        else
            # iPadOS 已经不在（续跑或重装）：确认词是 wipe-install
            confirm_typed wipe-install
        fi
        backup_state wipe-install "$SS_DONOR"
        need_sudo
        state_set wi_started "$(now)"
        if [ "$wi_mode" = full ]; then
            run refract_root install --system "$NEW_ID" || install_failed "$NEW_ID"
        else
            run refract_root patch-rootfs --system "$NEW_ID" || install_failed "$NEW_ID"
        fi
        if [ "$DRY_RUN" != 1 ]; then
            single_status
            case $SS_NEW_STATUS in
                installed|unverified) ;;
                *) die "安装命令返回成功，但 ${NEW_ID} 没有记为已装（状态 ${SS_NEW_STATUS}）。重跑：$ME --layout single --phase wipe-install" ;;
            esac
            [ "$SS_S1/$SS_S2" = "$NEW_ID Sys/$NEW_ID Data" ] \
                || die "s1/s2 的记录内容是 ${SS_S1} / ${SS_S2}，不是 ${NEW_ID} 的，先停下核对。"
        fi
        state_set wi_installed "$(now)"
        state_del settings_reapply
        # 覆盖 s1 之后 donor 快照和 IM4M 只剩 state/ 里这一份：再备份一次，并要求备份里有它们
        backup_state post-install 2
    fi

    say ""
    say "安装后刷新启动包（TrustCache 要包含本次安装产出的 cdhash）："
    need_sudo
    run refract_root build --system "$NEW_ID" || die "安装已完成，但刷新启动包失败。修好后：$ME --layout single --phase wipe-install（只会重跑 build）"
    report_build "$NEW_ID"
    if grep -h '设备包口令（kbtoken）：开启——单系统' "$LOG" >/dev/null 2>&1; then
        say "kbtoken：开启（单系统，allow 文件写 single；macOS 运行时每次改口令前还会再查容器里有没有别的系统）"
    elif grep -h '设备包口令（kbtoken）：开启' "$LOG" >/dev/null 2>&1; then
        warn "kbtoken 是「显式开启」（allow 文件写 dualboot，运行时不再拦）。单系统不需要这样；检查环境变量 REFRACT_KBTOKEN_DUALBOOT 和目标里的 touchid_kbtoken_dualboot。"
    elif grep -h '设备包口令（kbtoken）：不开启' "$LOG" >/dev/null 2>&1; then
        warn "这次安装没有开启 kbtoken（原因见上面「设备包口令（kbtoken）」一行）：macOS 能正常用，但 Touch ID 只能录入、不能解锁。
  多半是记录里还有别的系统，或者新系统的 Data 不在 s2。"
    else
        say "本次日志里没有 kbtoken 的决定（Touch ID 那步补丁可能是断点跳过的）；开机后用 refract-kbtoken --status 核对。"
    fi
    state_del "$(phase_key boot)"
    state_del "$(phase_key post-boot)"
    say ""
    say "安装完成，iPad 上现在只有 macOS。设备还在 ramdisk 里；下一阶段 boot 需要你手动让它进 DFU。"
}

# ======================================================================
# 阶段 boot：首次启动
# ======================================================================
phase_boot() {
    require_done wipe-install
    require_py
    if [ "$LAYOUT" = single ]; then
        single_status
        resolve_new_id
        case $SS_NEW_STATUS in
            installed|unverified) ;;
            *) need_state "${NEW_ID} 没有记为已装（状态 ${SS_NEW_STATUS:-无}）：先跑 wipe-install" ;;
        esac
        bt_id=$NEW_ID
    else
        dual_status
        resolve_dual_id
        case $DS_STATUS in
            installed|unverified) ;;
            *) need_state "${DUAL_TARGET} 没有记为已装（状态 ${DS_STATUS:-无}）：先跑 wipe-install" ;;
        esac
        bt_id=$DUAL_TARGET
    fi
    say_block <<EOF
首次启动 ${bt_id}：refract boot --system ${bt_id}（经 DFU 发送启动链，不写分区）。
  设备在 ramdisk 里、LLB 是原版时，refract 会提示「需要手动进 DFU」并等待：
    同时按住 Home + 电源直到黑屏，继续按住约 8 秒 → 松开电源、继续按住 Home 约 8 秒，屏幕全黑即为 DFU。
  首次开机会进设置助理；屏幕键盘常驻。进了桌面尽快按 post-boot 清单第 1 项核对一次 NVRAM。
  电源键短按就是睡眠（refract-homed），核对完 NVRAM 之前别碰电源键；长按 2 秒是重新启动/睡眠/关机菜单。
  设置助理里：Siri、屏幕使用时间选「以后」，Apple ID 建议选「以后设置」（这几项背后的服务可能被精简开关停掉了；
  要在设置助理里登录 Apple ID，先在开关菜单里关掉 trim_find_my）。
EOF
    confirm_typed boot
    need_sudo
    run refract_root boot --system "$bt_id" || die "启动失败（见上）。设备进 DFU 后重跑：$ME --layout $LAYOUT --phase boot"
    state_set boot_time "$(now)"
    say "启动链已发送（$(now)）。看门狗观察从现在开始计时 10 分钟。"
}

# ======================================================================
# 阶段 post-boot：首次启动后的清单（只打印，不连设备）
# ======================================================================
phase_post_boot() {
    pb_default=""
    if [ -n "$PY" ] && [ -x "$PY" ]; then
        pb_default=$( (cd "$REPO" && "$PY" -c '
import sys
sys.path.insert(0, ".")
import refract_deps
refract_deps.prepend_sys_path()
from core import target
target.take_device_arg(["x", "--device", sys.argv[1]])
target.require()
from core.context import load_target
print(load_target(sys.argv[2])["bootargs"])
' "$DEVICE" "$TARGET") 2>>"$LOG" || true)
    fi
    if [ -z "$pb_default" ]; then
        pb_default="（读取失败：以 systems/macos12.py 的 bootargs 为准）"
        pb_wdt="<默认 boot-args> wdt=-1"
    else
        case " $pb_default " in
            *" wdt=-1 "*) pb_wdt=$pb_default ;;
            *) pb_wdt="$pb_default wdt=-1" ;;
        esac
    fi
    pb_lse=$(grep -h 'lse_tramp 放置' "$LOGDIR"/flash-*.log 2>/dev/null | grep -v -e '本次日志里没有' -e '日志里没找到' | tail -n 1 || true)
    pb_boot=$(state_get boot_time)
    if [ "$LAYOUT" = single ]; then
        pb_id=$(state_get new_system_id)
    else
        pb_id=$(state_get dual_system_id)
    fi
    pb_id=${pb_id:-<系统编号>}
    pb_cd="cd $(shq "$REPO")"
    say_block <<EOF
================ 首次启动后的检查（在 iPad 的 macOS 里做；需要 root 的命令前有 sudo）================
首次启动时间：${pb_boot:-未记录}

【1. 尽快核对一次 NVRAM（第一次睡眠之前）】
  NVRAM 的 common 分区只有约 2 KB，被 Mac 专用变量写满后睡眠会 panic。refract 的内核补丁会拦下这类写入，
  所以下面第一条命令一般什么都不输出，这一步只是确认。
  电源键短按 = 睡眠：核对完之前别碰电源键；长按 2 秒是重新启动/睡眠/关机菜单。
    sudo nvram -p | cut -f1 | grep -E '(^|:)(Bluetooth|bluetooth|preferred-|fmm-|efi-|LocationServicesEnabled|prev-lang|lca_has_keyboard|IAS|SystemAudioVolume)'
    sudo nvram -p | awk -F'\t' '{print length(\$2), \$1}' | sort -rn | head    # 看有没有几百字节的大变量
  万一第一条列出了东西才删：sudo nvram -d <名字>（逐个删，名字照抄，带 GUID 前缀的连前缀一起写）。
  不要用 sudo nvram -c（会连 boot-args、auto-boot 一起清）。

【2. 看门狗】
  开机后放着观察 10 分钟（到 ${pb_boot:-启动时间} 之后 10 分钟），看有没有周期性重启；
  再开几个 App、多开网页做一次内存压力测试（memory_pressure -Q 看状态）。
  如果出现周期性重启，加回 wdt=-1（在 Mac 上）：
    ${pb_cd} && $(py_show) refract.py --device $DEVICE slots set $pb_id --bootargs "$pb_wdt"
    ${pb_cd} && sudo $(py_show) refract.py --device $DEVICE boot --system $pb_id     # 配置变了会先重建启动包
  自定义 boot-args 会整体替换默认值（必需项自动补上），所以要整串写全。当前默认：$pb_default
  核对：sysctl kern.bootargs

【3. jetsam 档位】
    launchctl print system/com.apple.WindowServer | grep -i jetsam    # 应在关键档位、没有 1 GB 的硬上限
    launchctl print system/com.apple.watchdogd | grep -i jetsam
    launchctl print gui/501/com.refract.osk | grep -i jetsam
    log show --last 1h --predicate 'eventMessage CONTAINS "memorystatus"' | tail

【4. 蓝牙串口】
    ls -l /dev/uart.bluetooth /dev/cu.BLTH
    # 应为 crw------- root wheel /dev/uart.bluetooth，和 /dev/cu.BLTH -> /dev/uart.bluetooth
    sudo launchctl kickstart -k system/com.apple.bluetoothd       # 之后蓝牙键盘仍能重连

【5. Wi-Fi 权限】
    A=/System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport
    \$A -I            # 普通用户：应能出信息
    \$A -s            # 普通用户扫描：记下是否被拒
    \$A -z            # 普通用户断开：应失败；sudo \$A -z 应成功
    log show --last 10m | grep -i eacces | tail        # 看 AWDL/隔空投送有没有 EACCES

【6. LSE 跳板放置率】
  构建日志：${pb_lse:-（日志里没找到「lse_tramp 放置」，看 build/systems/${pb_id}/macos-userland.json）}
  任一类明显低于 95% 要记下来。设备上的 lse_check 见 tools/lse_tramp/lse_check.c 开头的编译说明。

【7. 触摸、键盘、转屏】
  - 屏幕键盘：按住删除键连发、松开即停；方向键连发；按键有高亮；快速打字不连出同一个字母
  - 键盘上按住字母键 2 秒再松开：打出该字母、不弹右键菜单；键盘外长按松开：右键菜单
  - 只在两个横屏方向间转屏；转屏时整屏淡入黑色再淡出
  - 桌面上键盘不挡菜单和弹窗；锁屏后解锁，键盘恢复正常
  - 地球键切换输入法；设置助理里键盘不挡「继续」按钮
  - 拖动键盘和悬浮按钮不滞后；多用户切换后触摸仍正常

【8. 亮度下限】
  - 把亮度滑块快速拖到 0：应被拉回到很暗但可见，不黑屏（开关 brightness_floor）
  - 系统自带的自动亮度：log stream --predicate 'process == "WindowServer" AND eventMessage CONTAINS "commitBrightness"'

【9. 温控（开关 ios_thermalmonitord：用 iPadOS 的 thermalmonitord，未充分上机验证）】
    pgrep -l thermalmonitord                                               # 开着时应有一个常驻进程
    log show --last 10m --predicate 'process == "thermalmonitord"' | tail -n 30   # 不应有 dyld 报错、反复退出
    pmset -g therm                                                         # 不热时：No thermal warning level、CPU_Speed_Limit 100
  要关掉它的症状：不热时也明显变慢、CPU_Speed_Limit 长期低于 100、亮度被压低拉不上去、进程反复崩溃；
  或者长时间高负载后机身烫手却从不降频。关掉：重跑 $ME，开关菜单里把 ios_thermalmonitord 改成关，
  脚本只重跑 patch-rootfs + build（不重装、不清数据），再 boot。

【10. 捏合缩放轴】（Safari 里双指缩放没反应时试）
    sudo defaults write /Library/Preferences/com.refract.touch PinchAxis -int 0   # 依次试 0（X）、1（Y）、2（Z，默认）
    sudo notifyutil -p com.refract.touch.config
    ls -l /Library/Preferences/com.refract.touch.plist                            # 必须仍是 root 所有
EOF
    if [ "$LAYOUT" = single ]; then
        say_block <<'EOF'

【11. Touch ID 与 kbtoken（单系统：应当开启）】
  a) 容器里只剩这一个系统（Preboot、Hardware、Update、VM 是辅助卷，不算）：
    diskutil apfs list | grep -E 'APFS Volume Disk|Name:'
    ioreg -r -c AppleAPFSVolume -l -w0 | grep -E '"(BSD Name|Role|RoleValue)" ='
      # kbtoken 读的就是这里：除了本系统的 System（0x1）和 Data（0x40），不能再有 System/Data/User 角色、
      # 没有角色或读不出角色的卷；Preboot 0x10、VM 0x8、Update 0xC0、Hardware 0x140 不算
  b) kbtoken 状态（登录后等一两分钟，它要等 biometrickitd 起来才设口令）：
    cat /usr/libexec/refract-kbtoken.allow             # 应为 single（不是 dualboot）
    sudo /usr/libexec/refract-kbtoken --status         # 期望：kbtoken 开启：是；容器里只有本系统；解锁令牌在
    log show --last 30m --predicate 'eventMessage CONTAINS "refract-kbtoken"' | tail -n 40
      # 出现「双系统检查：容器里还有卷 …」就是被拦了：Touch ID 只能录入、不能解锁
  c) 系统偏好设置 → 触控 ID → 添加指纹（录入要输入登录密码）。录完后：
    - 锁屏，用指纹解锁：应能直接解开
    - 重启后第一次登录照常要输密码；之后锁屏可以用指纹
    - 连续按错几次后会要求输密码；输对后指纹会恢复，但可能要等一会儿（kbtoken 复位有限速）
  d) （可选）macOS 自己的设备钥匙包没被改写：
    stat /System/Volumes/Data/keybags/systembag.kb     # 修改时间应是安装当天
    ls -l /private/var/keybags/                         # 不应出现新的 systembag.kb
  e) 设计如此：设备包口令明文在 /private/var/db/refract-kbtoken（root 600），锁屏也不锁用户钥匙包，
     拿到这台 iPad 的人能读出数据。不要在上面放敏感资料。

【12. 其他】GL/Metal 应用反复开关；相机。
EOF
        say ""
        say "以后每次进 macOS（只能连线引导，设备先进 DFU）："
        say "  ${pb_cd} && sudo $(py_show) refract.py --device $DEVICE boot --system $pb_id"
        say "iPad 上已经没有 iPadOS：直接按电源键开机进不了任何系统（卡苹果标志、反复重启或停在恢复模式），属于预期。"
        return 0
    fi
    say_block <<'EOF'

【11. kbtoken 必须关闭（双系统，issue #34）】
  refract-kbtoken 改设备包口令时调用 _aks_change_secret，会覆盖 SEP 里两个系统共用的口令存储，
  iPadOS 的口令和数据可能因此永久失效。双系统下它必须保持关闭：
    ls -l /usr/libexec/refract-kbtoken.allow          # 应当不存在
    sudo /usr/libexec/refract-kbtoken --status        # 应显示 kbtoken 开启：否，且没有在改设备包口令
  iPadOS 里也不要设口令或 Touch ID。

【12. 其他】GL/Metal 应用反复开关；相机。
EOF
    say ""
    say "以后每次进 macOS（连线引导，设备先进 DFU）："
    say "  ${pb_cd} && sudo $(py_show) refract.py --device $DEVICE boot --system $pb_id"
    say "平时直接开机就是 iPadOS。"
}

# ======================================================================
# 布局菜单与开关菜单
# ======================================================================
# 一种布局的进度：各阶段 ✓ 完成、· 未完成
layout_progress() {
    lpg_file=$(state_file_of "$1")
    lpg_out=""
    for lpg_p in $(phases_of "$1"); do
        if [ -n "$(state_get_in "$lpg_file" "$(phase_key "$lpg_p")")" ]; then lpg_m="✓"; else lpg_m="·"; fi
        lpg_out="${lpg_out} ${lpg_p}${lpg_m}"
    done
    printf '%s' "${lpg_out# }"
}

# 一种布局写过设备的节点（给人看）
layout_device_note() {
    ldn_file=$(state_file_of "$1")
    ldn=""
    if [ "$1" = single ]; then
        if [ -n "$(state_get_in "$ldn_file" old_deleted)" ]; then
            ldn="已删除旧系统 $(state_get_in "$ldn_file" opt_old_system)"
        fi
        if [ -n "$(state_get_in "$ldn_file" wi_installed)" ]; then
            ldn="${ldn:+${ldn}；}已在 s1/s2 装好 macOS（iPadOS 已清除）"
        elif [ -n "$(state_get_in "$ldn_file" wi_started)" ]; then
            ldn="${ldn:+${ldn}；}开始覆盖 s1/s2 但没装完（iPadOS 可能已清除）"
        fi
    else
        ldn_pair=$(state_get_in "$ldn_file" dual_slices)
        ldn_pair=${ldn_pair:-$DUAL_DEFAULT_SLICES}
        if [ -n "$(state_get_in "$ldn_file" wi_installed)" ]; then
            ldn="已在 s${ldn_pair%/*}/s${ldn_pair#*/} 装好 macOS"
        elif [ -n "$(state_get_in "$ldn_file" wi_started)" ]; then
            ldn="开始写 s${ldn_pair%/*}/s${ldn_pair#*/} 但没装完"
        fi
    fi
    printf '%s' "${ldn:-还没写过设备}"
}

# 换布局的限制（两种布局的进度分开记，换过去会按"还没做过"重来）：
#   - 要走双系统，而单系统已经开始覆盖 s1/s2：iPadOS 可能已被清除，双系统已经不可能，停下；
#     （单系统只做到 delete-old / new-record 时可以换：双系统的预检会核对 s1/s2 仍是原机内容、没有记录占着）
#   - 要走单系统，而双系统写盘写到一半：技术上可行（--old-system 指定那个没装完的系统即可删掉它），
#     但容易弄混，要显式加 --switch-layout 并输入确认词。
check_layout_switch() {
    if [ "$LAYOUT" = dual ]; then
        cls_started=$(state_get_in "$STATE_SINGLE" wi_started)
        if [ -n "$cls_started" ]; then
            die "单系统流程已经开始覆盖 s1/s2（${cls_started}）：iPadOS 可能已经被清除，不能再改走双系统（双系统要保留 iPadOS）。
  继续单系统：$ME --layout single（会按断点续跑）。不要用 Finder 恢复 iPad。"
        fi
        return 0
    fi
    cls_started=$(state_get_in "$STATE_DUAL" wi_started)
    cls_installed=$(state_get_in "$STATE_DUAL" wi_installed)
    if [ -n "$cls_started" ] && [ -z "$cls_installed" ]; then
        if [ "$SWITCH_LAYOUT" != 1 ]; then
            die "双系统流程上次写盘写到一半（开始于 ${cls_started}，没有装完）。
  这时改走单系统技术上可行（用 --old-system 指定那个没装完的系统，delete-old 会删掉它），
  但两边的阶段记录分开记，容易弄混哪一步做过。建议先把双系统续跑完：$ME --layout dual --phase wipe-install。
  确定要放弃双系统、改走单系统：$ME --layout single --switch-layout --old-system <编号>（还要输入确认词）。"
        fi
        warn "双系统流程写到一半，按 --switch-layout 改走单系统"
        confirm_typed switch-layout
    fi
}

remember_layout() {
    if [ "$DRY_RUN" = 1 ]; then return 0; fi
    printf '%s\n' "$LAYOUT" > "$LAYOUT_FILE"
    state_set layout_chosen "$(now)"
}

choose_layout_menu() {
    clm_last=$(cat "$LAYOUT_FILE" 2>/dev/null || true)
    case $clm_last in single|dual) ;; *) clm_last="" ;; esac
    if [ "${clm_last:-single}" = single ]; then clm_def=1; else clm_def=2; fi
    say_block <<EOF

==================== 选择安装方式 ====================
  1) 单系统（refract 默认的布局）
     - 把 iPadOS 所在的 s1/s2 整个覆盖成 macOS 12.6；设备上已有别的系统时用 --old-system 指定，先删掉它；
     - 会清除：iPadOS 和它的全部数据（照片、App、设置……），没有撤销；
     - 之后 iPad 上只有 macOS，只能连线引导：每次开机都要进 DFU，在这台 Mac 上运行 refract boot；
     - Touch ID：kbtoken 自动开启，可以录入，也可以解锁。
     进度：$(layout_progress single)
           $(layout_device_note single)
  2) 双系统
     - 在 s1/s2 以外的一对分区（默认 s6/s7）上装或重装 macOS，iPadOS 不动；
     - 平时直接开机进 iPadOS；进 macOS 要连线引导（DFU + refract boot）；
     - Touch ID：kbtoken 保持关闭，只能录入、不能解锁（issue #34：它会覆盖两个系统共用的 SEP 口令存储）；
       iPadOS 里不要设口令或 Touch ID。
     进度：$(layout_progress dual)
           $(layout_device_note dual)
  （✓ 已完成，· 未完成）两种方式的进度分开记；一种已经写过设备、走到一半时不能换成另一种（选了会说明原因并停下）。
  以后不想看这个菜单：加 --layout single 或 --layout dual。
EOF
    while :; do
        printf '请选择 1 或 2（直接回车 = %s）：' "$clm_def"
        clm_ans=""
        read -r clm_ans || die "没有读到输入，已取消（什么都没做）"
        case ${clm_ans:-$clm_def} in
            1) LAYOUT=single; break ;;
            2) LAYOUT=dual; break ;;
            *) say "  只能输入 1 或 2" ;;
        esac
    done
    printf '%s\n' "菜单选择：$LAYOUT" >> "$LOG"
    if [ "$LAYOUT" = single ]; then clm_name="单系统（iPadOS 会被永久清除）"; else clm_name="双系统（保留 iPadOS）"; fi
    printf '已选：%s。确认请输入 y（其他内容取消）：' "$clm_name"
    clm_ok=""
    read -r clm_ok || clm_ok=""
    case $clm_ok in
        y|Y|yes|YES) ;;
        *) die "没有确认，已取消（什么都没做）。" ;;
    esac
}

# 没给 --layout：终端里弹菜单（--only prepare 不弹，prepare 与布局无关）；不是终端时沿用上次选的，都没有就是 single
LAYOUT_DEFAULTED=0
pick_layout() {
    if [ -n "$LAYOUT" ]; then return 0; fi
    if [ -t 0 ] && [ "$ONLY" != prepare ]; then
        choose_layout_menu
        INTERACTIVE=1
    else
        LAYOUT=$(cat "$LAYOUT_FILE" 2>/dev/null || true)
        LAYOUT_DEFAULTED=1
        case $LAYOUT in
            single|dual) say "没有给 --layout：沿用上次选的 ${LAYOUT}" ;;
            *) LAYOUT=single; say "没有给 --layout：用默认的 single（单系统）" ;;
        esac
    fi
    apply_layout
}

# 记下的选项：命令行没给时沿用上次 preflight 记下的
load_saved_options() {
    if [ "$LAYOUT" = single ]; then
        OLD_ID=${OLD_ID_OPT:-$(state_get opt_old_system)}
    else
        DUAL_ID=$DUAL_ID_OPT
        DUAL_SLICES=${SLICES_OPT:-$(state_get dual_slices)}
    fi
}

# ---- 开关（refract 的 slots set --setting；默认值来自 ports/j81.py 和各补丁的声明）----
# 菜单里先按这个顺序列出已知的开关，refract 里新加的开关排在后面
SETTING_KEYS="trim_software_update trim_find_my trim_classroom_screentime trim_tips_gamecenter trim_spotlight_content
trim_siri_suggestions trim_analytics_submission disable_background_gpu_analysis visual_defaults reduce_transparency
ios_thermalmonitord brightness_floor auto_brightness hardware_buttons window_button_targets"

setting_desc() {
    case $1 in
        trim_software_update) printf '%s' "开=关掉自动检查/下载/安装系统更新、停更新通知（本移植只支持 21G115，自动装上新版就起不来）；代价：XProtect 等安全数据也不再自动更新" ;;
        trim_find_my) printf '%s' "开=停「查找我的 Mac」的服务；失去：丢失后定位、远程锁定/抹掉。要在设置助理里登录 Apple ID，先把这项关掉" ;;
        trim_classroom_screentime) printf '%s' "开=停课堂、屏幕使用时间、使用情况记录；失去：屏幕使用时间的统计与限额、家长控制、课堂 App" ;;
        trim_tips_gamecenter) printf '%s' "开=停「提示」和 Game Center；失去：提示 App、Game Center 登录与成就（蓝牙手柄照常）" ;;
        trim_spotlight_content) printf '%s' "开=Spotlight 不索引 /Users；失去：搜不到文稿、邮件等文件内容（App、系统设置照常能搜）" ;;
        trim_siri_suggestions) printf '%s' "开=停 Siri 与 Siri 建议类后台、新用户 Siri 默认关；失去：Siri、Siri 建议与部分 App 预测（听写照常）" ;;
        trim_analytics_submission) printf '%s' "开=不自动上传诊断与分析数据；失去：无（本地日志照旧）" ;;
        disable_background_gpu_analysis) printf '%s' "开=停照片/媒体的后台 GPU 分析（有卡死风险）；失去：照片里的人物、场景识别与回忆不在后台生成" ;;
        visual_defaults) printf '%s' "开=每个新用户首次登录换成静态纯色墙纸（省 GPU）；关=保留系统默认的动态墙纸" ;;
        reduce_transparency) printf '%s' "开=每个新用户首次登录打开「减少透明度」（Dock、菜单栏没有毛玻璃，省 GPU）；关=保留毛玻璃" ;;
        ios_thermalmonitord) printf '%s' "开=用 iPadOS 自带的 J81 温控（未充分上机验证，可能降频过狠）；关=macOS 版没有 J81 模型，只剩硬件温度保护兜底" ;;
        brightness_floor) printf '%s' "开=亮度有下限，滑块拉到 0 也不黑屏；关=拉到最暗屏幕可能全黑、找不回滑块" ;;
        auto_brightness) printf '%s' "开=refract 自己的环境光自动亮度（系统自带的自动亮度开着时让路，未充分验证）；关=只用系统自带的" ;;
        hardware_buttons) printf '%s' "开=Home 键（单击桌面/双击调度中心/长按启动台）与电源键（短按睡眠、长按 2 秒关机菜单）；关=两个键基本不起作用" ;;
        window_button_targets) printf '%s' "开=窗口左上角关闭/最小化/缩放按钮的触摸放大；关=手指很难点中这三个按钮" ;;
        *) printf '%s' "（补丁 $(sget SOWN "$1") 声明的开关；说明见 refract.py slots settings）" ;;
    esac
}

sget() { eval "printf '%s' \"\${${1}_${2}:-}\""; }
sset() { eval "${1}_${2}=\$3"; }
onoff() { if [ "$1" = true ]; then printf '开'; else printf '关'; fi; }

nth_word() {
    nw_n=$1
    shift
    nw_i=0
    for nw_w in "$@"; do
        nw_i=$((nw_i + 1))
        if [ "$nw_i" -eq "$nw_n" ]; then printf '%s' "$nw_w"; return 0; fi
    done
    return 0
}

# 开关写到哪条记录：已经有记录就是它；还没建时是版本（只能读默认值，选的开关先记在进度文件里）
settings_target() {
    if [ "$LAYOUT" = dual ]; then st_id=$(state_get dual_system_id); else st_id=$(state_get new_system_id); fi
    printf '%s' "${st_id:-$VERSION}"
}

# slots settings --json → 每行「键 默认值 当前值 补丁」（还没有记录时把本脚本记着的待写开关叠上去）
SETTINGS_PY='
import json, sys
preferred = sys.argv[1].split()
pending = dict(kv.split("=", 1) for kv in sys.argv[2].split() if "=" in kv)
d = json.load(sys.stdin)
rows = d.get("settings", {})
def b(x):
    return "true" if x is True else ("false" if x is False else "other")
order = [k for k in preferred if k in rows] + sorted(k for k in rows if k not in preferred)
for k in order:
    r = rows[k]
    value = r.get("value")
    if k in pending:
        value = pending[k] == "true"
    owners = ",".join(r.get("patches") or []) or "-"
    print("%s %s %s %s" % (k, b(r.get("default")), b(value), owners.replace(" ", "")))
print("PENDING_ROOTFS %d x -" % (1 if d.get("pending_rootfs") else 0))
'

SETTINGS_TARGET=""
SETTINGS_AVAILABLE=""
SETTINGS_PENDING_ROOTFS=0
load_settings() {
    require_py
    SETTINGS_TARGET=$(settings_target)
    ls_json=$(refract_user slots settings "$SETTINGS_TARGET" --json 2>>"$LOG") || {
        warn "读不到开关（refract.py slots settings ${SETTINGS_TARGET} 失败；这个 refract 检出可能还没有开关覆盖功能）"
        return 1
    }
    ls_pending=""
    if [ "$SETTINGS_TARGET" = "$VERSION" ]; then ls_pending=$(state_get settings_pending); fi
    ls_rows=$(printf '%s' "$ls_json" | "$PY" -I -c "$SETTINGS_PY" "$SETTING_KEYS" "$ls_pending" 2>>"$LOG" | tr -d '\r') || {
        warn "解析 slots settings 的输出失败（见日志）"
        return 1
    }
    SETTINGS_AVAILABLE=""
    SETTINGS_PENDING_ROOTFS=0
    while read -r lsr_k lsr_def lsr_cur lsr_own; do
        if [ "$lsr_k" = PENDING_ROOTFS ]; then SETTINGS_PENDING_ROOTFS=$lsr_def; continue; fi
        case $lsr_k in
            ''|*[!A-Za-z0-9_]*) continue ;;     # 键名会拼进变量名（sget/sset），只认安全字符
        esac
        case $lsr_def/$lsr_cur in
            true/true|true/false|false/true|false/false) ;;
            *) continue ;;                       # 只列布尔开关；其他类型用 refract.py slots set 手动改
        esac
        sset SDEF "$lsr_k" "$lsr_def"
        sset SCUR "$lsr_k" "$lsr_cur"
        sset SNEW "$lsr_k" "$lsr_cur"
        sset SOWN "$lsr_k" "$lsr_own"
        SETTINGS_AVAILABLE="${SETTINGS_AVAILABLE} ${lsr_k}"
    done <<EOF
$ls_rows
EOF
    SETTINGS_AVAILABLE=${SETTINGS_AVAILABLE# }
    [ -n "$SETTINGS_AVAILABLE" ] || { warn "没有可改的开关"; return 1; }
}

# 已经装好的系统改了开关：wipe-install 阶段改走 reapply（只重跑 patch-rootfs + build，不重装、不清数据），boot 重来
mark_settings_reapply() {
    if [ -n "$(state_get wi_installed)" ]; then
        state_set settings_reapply "$(now)"
        state_del "$(phase_key wipe-install)"
        state_del "$(phase_key boot)"
        state_del "$(phase_key post-boot)"
        say "系统已经装好：wipe-install 阶段这次只会重跑 patch-rootfs + build（只重做开关变了的补丁，不重装、不清数据），然后 boot。"
    fi
}

# 把 SNEW 写进记录：和端口默认值相同的去掉覆盖（键=），不同的写 键=值。还没有记录时记在本脚本的进度文件里
write_settings() {
    if [ "$SETTINGS_TARGET" != "$VERSION" ]; then
        ws_keys=$*
        set --
        for ws_k in $ws_keys; do
            ws_v=$(sget SNEW "$ws_k")
            if [ "$ws_v" = "$(sget SDEF "$ws_k")" ]; then
                set -- "$@" --setting "${ws_k}="
            else
                set -- "$@" --setting "${ws_k}=${ws_v}"
            fi
        done
        check_state_owner
        run refract_user slots set "$SETTINGS_TARGET" "$@" || die "写开关失败（见上）。报 PermissionError 的话：
  sudo chown -R \"$(id -u):$(id -g)\" $(shq "$REPO/state") 后重跑。"
        mark_settings_reapply
        return 0
    fi
    ws_pending=""
    for ws_k in $SETTINGS_AVAILABLE; do
        ws_v=$(sget SNEW "$ws_k")
        if [ "$ws_v" != "$(sget SDEF "$ws_k")" ]; then ws_pending="${ws_pending} ${ws_k}=${ws_v}"; fi
    done
    ws_pending=${ws_pending# }
    if [ -n "$ws_pending" ]; then state_set settings_pending "$ws_pending"; else state_del settings_pending; fi
    say "系统记录还没建：开关先记在 ${STATE}（settings_pending），new-record 建好记录后马上写进去。"
}

# new-record 之后：把菜单里选的、还没写进记录的开关写进去
apply_pending_settings() {
    aps_id=$1
    aps_list=$(state_get settings_pending)
    [ -n "$aps_list" ] || return 0
    set --
    for aps_kv in $aps_list; do set -- "$@" --setting "$aps_kv"; done
    say "把开关菜单里选的开关写进记录 ${aps_id}：${aps_list}"
    check_state_owner
    run refract_user slots set "$aps_id" "$@" || die "开关没写进记录（见上）。修好后重跑 $ME --layout $LAYOUT --phase new-record"
    state_del settings_pending
}

# 打印最终的开关、确认（菜单时）后写入
commit_settings() {
    cs_changed=""
    say ""
    say "最终的开关（${SETTINGS_TARGET}）："
    for cs_k in $SETTINGS_AVAILABLE; do
        cs_new=$(sget SNEW "$cs_k")
        cs_cur=$(sget SCUR "$cs_k")
        cs_note=""
        if [ "$cs_new" != "$cs_cur" ]; then
            cs_changed="${cs_changed} ${cs_k}"
            cs_note="  ← 原来是$(onoff "$cs_cur")"
        fi
        say "  [$(onoff "$cs_new")] ${cs_k}${cs_note}"
    done
    if [ -z "$cs_changed" ]; then
        say "和现在一样，不用改。"
        return 0
    fi
    if [ "$1" = menu ]; then
        printf '按上面的开关写进记录？输入 y 确认（其他内容不改）：'
        cs_ok=""
        read -r cs_ok || cs_ok=""
        case $cs_ok in
            y|Y|yes|YES) ;;
            *) say "开关不改。"; return 0 ;;
        esac
    fi
    # shellcheck disable=SC2086  # 键名列表按空格拆开
    write_settings $cs_changed
}

settings_menu() {
    load_settings || { warn "跳过开关菜单（开关保持现状）"; return 0; }
    say_block <<EOF

==================== 开关（${SETTINGS_TARGET}）====================
  每一项是 refract 的一个开关，默认值来自 ports/j81.py 和补丁的声明；这里改的只写进这个系统的 refract 记录
  （refract.py slots set ${SETTINGS_TARGET} --setting 键=值），不改 ports。
  改了以后：
    - 还没装、或这次会整个重装：安装时直接按新开关装；
    - 已经装好：wipe-install 阶段这次只重跑 patch-rootfs + build（只重做开关变了的补丁，不重装、不清数据），
      然后重新 boot。以后想再改，重跑本脚本回到这个菜单即可。
EOF
    if [ "$SETTINGS_PENDING_ROOTFS" = 1 ]; then
        say "  注意：记录里已经有改过、但还没 patch-rootfs 的开关。"
    fi
    while :; do
        say ""
        sm_i=0
        for sm_k in $SETTINGS_AVAILABLE; do
            sm_i=$((sm_i + 1))
            sm_new=$(sget SNEW "$sm_k")
            sm_mark=""
            if [ "$sm_new" != "$(sget SDEF "$sm_k")" ]; then sm_mark="（默认$(onoff "$(sget SDEF "$sm_k")")）"; fi
            if [ "$sm_new" != "$(sget SCUR "$sm_k")" ]; then sm_mark="${sm_mark}  *本次改"; fi
            say "$(printf '%3d' "$sm_i")) [$(onoff "$sm_new")] ${sm_k}${sm_mark}"
            say "       $(setting_desc "$sm_k")"
        done
        printf '输入编号切换开/关（可一次输入多个，空格分开）；a = 接受，d = 全部恢复默认，q = 不改、退出菜单：'
        sm_ans=""
        read -r sm_ans || die "没有读到输入，已取消"
        printf '%s\n' "开关菜单输入：$sm_ans" >> "$LOG"
        case $sm_ans in
            a|A) break ;;
            q|Q) say "开关不改。"; return 0 ;;
            d|D)
                for sm_k in $SETTINGS_AVAILABLE; do sset SNEW "$sm_k" "$(sget SDEF "$sm_k")"; done ;;
            *)
                for sm_n in $sm_ans; do
                    case $sm_n in
                        *[!0-9]*) say "  看不懂：${sm_n}"; continue ;;
                    esac
                    # shellcheck disable=SC2086  # 开关列表按空格拆开
                    sm_k=$(nth_word "$sm_n" $SETTINGS_AVAILABLE)
                    if [ -z "$sm_k" ]; then say "  没有第 ${sm_n} 项"; continue; fi
                    if [ "$(sget SNEW "$sm_k")" = true ]; then sset SNEW "$sm_k" false; else sset SNEW "$sm_k" true; fi
                done ;;
        esac
    done
    commit_settings menu
}

# --settings 键=值,…：不弹菜单
settings_from_arg() {
    load_settings || die "--settings 要用 refract 的开关覆盖（slots settings），见上"
    sfa_list=$(printf '%s' "$SETTINGS_ARG" | tr ',' ' ')
    for sfa_kv in $sfa_list; do
        case $sfa_kv in
            *=*) ;;
            *) die "--settings 要写成 键=值：${sfa_kv}" ;;
        esac
        sfa_k=${sfa_kv%%=*}
        sfa_v=${sfa_kv#*=}
        case " $SETTINGS_AVAILABLE " in
            *" $sfa_k "*) ;;
            *) die "--settings 里不认识的开关：${sfa_k}（可用的：${SETTINGS_AVAILABLE}）" ;;
        esac
        case $sfa_v in
            true|on|yes|1) sfa_v=true ;;
            false|off|no|0) sfa_v=false ;;
            default) sfa_v=$(sget SDEF "$sfa_k") ;;
            *) die "--settings 里 ${sfa_k} 的值只能是 true/false/default：${sfa_v}" ;;
        esac
        sset SNEW "$sfa_k" "$sfa_v"
    done
    commit_settings arg
}

SETTINGS_WANTED=0
settings_step() {
    SETTINGS_WANTED=0
    say ""
    if [ -n "$SETTINGS_ARG" ]; then settings_from_arg; else settings_menu; fi
}

# ======================================================================
# 主流程
# ======================================================================
list_phases() {
    say "布局：${LAYOUT}（--layout single|dual）"
    say "阶段状态（${STATE}）："
    for lp_p in $PHASES; do
        lp_v=$(state_get "$(phase_key "$lp_p")")
        say "  $(printf '%-13s' "$lp_p") ${lp_v:-未完成}"
    done
    for lp_k in layout_chosen opt_old_system old_system_seen old_workdir_moved old_deleted new_system_id \
                dual_system_id dual_slices build_workdir_moved settings_pending wi_started wi_installed \
                settings_reapply boot_time last_state_backup; do
        lp_v=$(state_get "$lp_k")
        if [ -n "$lp_v" ]; then say "  $lp_k=$lp_v"; fi
    done
}

run_phase() {
    rp_name=$1
    rp_key=$(phase_key "$rp_name")
    rp_done=$(state_get "$rp_key")
    if [ "$rp_name" = post-boot ]; then rp_done=""; fi     # 只打印清单，每次都显示
    if [ -n "$rp_done" ] && [ "$FORCE" != 1 ]; then
        say "== 阶段 $rp_name 已于 $rp_done 完成，跳过（要重跑加 --force）"
        return 0
    fi
    CURRENT_PHASE=$rp_name
    say ""
    say "==================== 阶段 ${rp_name}（$(now)）===================="
    "phase_$(printf '%s' "$rp_name" | tr '-' '_')"
    state_set "$rp_key" "$(now)"
    say "== 阶段 $rp_name 完成"
    CURRENT_PHASE=""
}

say "refract tools/flash.sh（${TARGET}）  $(now)  布局 ${LAYOUT:-（未指定）}"
say "仓库：$REPO"
say "工作目录：$WORK"
say "日志：$LOG"
if [ "$DRY_RUN" = 1 ]; then say "*** dry-run：只打印命令，不执行写入、下载、构建或设备操作 ***"; fi

if [ "$LIST_ONLY" = 1 ]; then
    if [ -n "$LAYOUT" ]; then
        list_phases
    else
        for lo_layout in single dual; do
            LAYOUT=$lo_layout
            apply_layout
            list_phases
            say ""
        done
    fi
    exit 0
fi
if [ "$(id -u)" = 0 ]; then
    die "不要用 sudo 运行本脚本；需要 root 的 refract 步骤脚本会单独调用 sudo"
fi
if [ "$(uname -s)" != Darwin ]; then
    if [ "$DRY_RUN" = 1 ]; then
        warn "本脚本要在 macOS 上运行（sudo refract、caffeinate、hdiutil）；dry-run 继续演示"
    else
        die "本脚本要在 macOS 上运行（当前：$(uname -s)）"
    fi
fi

pick_layout
check_layout_switch
if [ "$LAYOUT_DEFAULTED" != 1 ] || [ "$ONLY" != prepare ]; then remember_layout; fi
load_saved_options
say "布局：${LAYOUT}（进度记在 ${STATE}）"
if [ "$LAYOUT" = single ] && [ -n "$OLD_ID" ]; then say "要先删除的旧系统：${OLD_ID}"; fi

if [ "$DRY_RUN" != 1 ] && command -v caffeinate >/dev/null 2>&1; then
    caffeinate -dims -w $$ >/dev/null 2>&1 &
    CAFF_PID=$!
fi

SELECTED=""
if [ -n "$ONLY" ]; then
    SELECTED=$ONLY
else
    sel_on=0
    if [ -z "$START" ]; then sel_on=1; fi
    for sel_p in $PHASES; do
        if [ "$sel_p" = "$START" ]; then sel_on=1; fi
        if [ "$sel_on" = 1 ]; then SELECTED="$SELECTED $sel_p"; fi
    done
fi

# 开关：给了 --settings，或交互选了布局、且这次要跑到建记录/构建/安装时，在第一个用得上 refract 环境的阶段之前问
# （第一次运行时 prepare 才建 .venv，所以排在 prepare 之后）
if [ -n "$SETTINGS_ARG" ]; then
    SETTINGS_WANTED=1
elif [ "$INTERACTIVE" = 1 ] && [ -z "$ONLY" ]; then
    case " $SELECTED " in
        *" new-record "*|*" build "*|*" wipe-install "*) SETTINGS_WANTED=1 ;;
    esac
fi

for main_p in $SELECTED; do
    if [ "$SETTINGS_WANTED" = 1 ] && [ "$main_p" != prepare ]; then
        resolve_py
        if [ -n "$PY" ] && [ -x "$PY" ]; then settings_step; fi
    fi
    run_phase "$main_p"
done
if [ "$SETTINGS_WANTED" = 1 ]; then
    resolve_py
    if [ -n "$PY" ] && [ -x "$PY" ]; then
        settings_step
    else
        warn "开关没有处理：还没有可用的 Python（先跑 prepare），这次开关保持现状"
    fi
fi

say ""
list_phases
say "日志：$LOG"
