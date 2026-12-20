# PR 提交说明

## 目标仓库

- 上游：<https://github.com/CelestialSayuki/refract>（搜索确认的 Refract 仓库；本次打包时 GitHub 直连被网络重置，未能拉取仓库当前页面）
- 建议标题：
  - 中文：`docs(n56): 添加 iPhone 6 Plus iOS 16.7.16 实测报告（首次启动成功、重复启动失败）`
  - 英文：`docs(n56): add iPhone 6 Plus iOS 16.7.16 field report (first boot works, repeat boot does not)`

## 本目录内容

| 文件 | 用途 |
| --- | --- |
| `ios16-iphone6plus-field-report.zh-CN.md` | **完整报告正文**，建议在仓库中新增为 `docs/n56/ios16-iphone6plus-field-report.md`（文件名可按仓库惯例调整） |
| `PR_正文_zh-CN.md` | 中文 PR 描述，可直接粘贴到 GitHub PR 的 Description |
| `PR_BODY_EN.md` | 英文 PR 描述，可直接粘贴 |
| `upstream-16-addendum.md` | 可选：建议加到 `docs/n56/16.md` 的短备注；不加也不影响本 PR |
| `AI配置提示词.md` | 可选附件：可复用的 AI 辅助配置提示词；报告正文已有完整 AI 流程与提示词 |
| `assets/ios16-startup-logo.jpg` | 可选证据图（启动标志，已裁掉桌面/键盘） |
| `assets/ios16-kernel-hang.jpg` | 可选证据图（最后一次内核 verbose 卡住画面，已裁掉桌面/键盘） |

## 推荐提交方式

1. 在 GitHub 上 fork `CelestialSayuki/refract`（如果还没有 fork）。
2. 克隆仓库并新建分支（把分支命令中的地址换成你的 fork）：
   ```sh
   git clone https://github.com/<你的用户名>/refract.git
   cd refract
   git checkout -b docs/n56-ios16-iphone6plus-field-report
   ```
3. 把本目录的 `ios16-iphone6plus-field-report.zh-CN.md` 复制为：
   ```text
   docs/n56/ios16-iphone6plus-field-report.md
   ```
   （如果当前仓库的 n56 文档路径/语言不同，按维护者习惯调整。上游 n56 文档是中文，所以本报告先提供了中文版。）
4. 可选：把 `assets/` 里的两张图放到 `docs/n56/assets/`（或只在 PR 描述里作为附件上传，不提交到仓库）。
5. 可选：把 `upstream-16-addendum.md` 中的“社区实测备注”加到 `docs/n56/16.md`；这需要维护者同意，不加也可以先只提交新报告。
6. 提交并推送：
   ```sh
   git add docs/n56/ios16-iphone6plus-field-report.md
   # 如添加了附件或 16.md 备注，也一起 git add
   git commit -m "docs(n56): add iPhone 6 Plus iOS 16.7.16 field report"
   git push origin docs/n56-ios16-iphone6plus-field-report
   ```
7. 在 GitHub 上创建 Pull Request，标题用上面的建议标题，Description 粘贴 `PR_正文_zh-CN.md` 或 `PR_BODY_EN.md`。图片可以作为 PR 评论附件上传。
8. 过一段时间检查维护者是否要求调整文件路径/语言/结构；把完整报告移到其他路径不影响内容。

## 提交前必须检查

- **不要上传整个 `iPhone6Plus_iOS16_经验/` 目录或旧报告原文**：原始文档含 ECID、UDID、序列号、本机用户名和路径。本 PR 包是脱敏版。
- 确认仓库的默认分支名（可能是 `main`，也可能是其他）、`docs/n56/` 当前结构、仓库语言偏好（中文/英文）。
- 确认你要把设备标识给维护者时是通过私下渠道，而不是在公开 PR/Issue 中；本 PR 不含这些标识。
- 本 PR 是文档 PR，不包含 host-side Linux 构建补丁或设备启动脚本；如果维护者要代码，需另开后续 PR。相关经验在报告的“工具/手动配置/AI 配置”章节中有描述。
- 由于本次打包环境无法直连 GitHub，PR 里的 `docs/n56/` 路径、文件名和默认为中文的假设都是按保留的 n56 文档推定的；提交前请以仓库现状为准。
- 如果维护者要求英文版报告正文，可以在提交前把 `ios16-iphone6plus-field-report.zh-CN.md` 翻译成英文；本次 PR 包提供英文 PR 描述。

## 给维护者/作者的简短说明（可放在 PR 或私信开头）

> Hi CelestialSayuki — thank you for reaching out. I tested `n56-ios16` on a 16 GB iPhone 6 Plus: installation, first boot and activation succeeded, but repeat boot after setup failed during early kernel init, and the device was eventually retired after restore attempts. I opened a documentation-only PR with the full field report, setup notes (manual and AI-assisted host configuration), solved/unresolved issues, and the final device state. No private device identifiers are included.

## 维护者最可能关心的三点

1. **首次启动成功 ≠ 可重复启动**：报告的核心是提醒后来者在“日常使用”前做连续冷启动/热启动测试。
2. **16 GB 的回退代价**：为腾出 s4/s5 而格式化 s1 后，没有本机可启动回退；后续恢复尝试失败，设备最终退役。
3. **Sileo bundle seal / 上游 Linux 适配**：前者未验证；后者可作为后续代码 PR 的方向。本 PR 不包含这些代码改动。
