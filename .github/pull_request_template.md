## 改动

<!-- 改了什么、为什么。修复问题请写根因。 -->

## 验证

- 目标：<!-- 例如 n56-ios15 -->
- [ ] `python -m unittest discover -s core` 通过
- [ ] 受影响目标的 `refract.py build` 能完成；没改补丁的目标，启动组件与改动前逐字节一致
- [ ] 已上机验证：<!-- 设备、系统、验证了什么；没上机请写明原因 -->

## 检查

- [ ] 没有提交 IPSW、从固件提取的文件、`state/`、密钥或个人设备信息
- [ ] core 里没有加某台设备、某个系统的判断（需要时走 ports 的 `hooks`）
- [ ] 文档已同步（`docs/<设备>/`）
- [ ] 已读[署名与宣传](https://github.com/CelestialSayuki/refract/blob/master/CONTRIBUTING.md#署名与宣传)：公开展示时会写明 Refract 并附仓库链接
