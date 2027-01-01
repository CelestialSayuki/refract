# 苹果自己的 bug

和移植无关，毛病在原版系统的代码里（依据是逐条看代码，没有拿原厂机型逐项复现）。代码在 `patches/apple_bugs/`，补丁名 `apple.bugs`，不想要就 `--exclude apple.bugs`，也可以只排除其中一步（如 `apple.web_inspector`）。

| 步骤 | 系统 | 现象 | 原因和改法 | 上机 |
| --- | --- | --- | --- | --- |
| `apple.backupd_empty_snapshot` | 13～17 | iCloud 备份时 `backupd` 崩 | 遇到没有标识的备份记录就断言；改成跳过 | 没有单独测 |
| `apple.installd_empty_containers` | 13～15 | 第一个免费签名 App 装不上 | 一个 App 容器都没有时当成出错；改成当空的 | N56 13 |
| `apple.cdp_strings` | 13～16 | 登录 iCloud、要输另一台设备的密码时显示 `REMOTE_SECRET_ENTRY_…` | 只写了数字密码的文案，漏了普通密码的；用同语言的数字密码文案补上 | 没有 |
| `apple.storage_app_name` | 13～16 | 删掉语音备忘录等自带 App 后，“储存空间”里显示 `com.apple.VoiceMemos` | 找不到已装的 App 就拿包名当名字；改用系统占位包里的名字 | 没有 |
| `apple.web_inspector` | 15、16 | `webinspectord` 每 10 秒重启一次（每轮几十毫秒 CPU） | 没有调试端时它 2 秒就退出，JavaScriptCore 又重连把它拉起来；不再重连 | 没有 |
| `apple.library_icon_scan` | 15～17 | 手指每次按下桌面都顿一下，慢的机器明显（J72 约占滑动时 SpringBoard 主线程忙碌时间的 16%） | 找“正在显示的图标”时没带“只看可见的”选项，没打开的 App 资源库搜索列表也整个走一遍；补上选项 | 16 用临时插件试过能加载，补丁本身没有 |
