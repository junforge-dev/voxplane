# VoxPlane 2.15.0 · 发布验收 / Release checks

[VoxPlane 7de0a455](https://github.com/junforge-dev/voxplane/commit/7de0a4559dcab6924e61105335db694182ae8944) · [Isotome b88b0eae](https://github.com/junforge-dev/isotome/commit/b88b0eae208755e8f4b7f6fedc0ff0fcd7c9f32a) · [性能记录](../performance.md) · [Timing data](../performance.en.md) · [安装与升级 / Downloads](https://github.com/junforge-dev/voxplane/releases/tag/v2.15.0)

## 影像核对 / Image agreement

| 输入 / Input | 对照 / Reference | 核对结果 / Result |
| --- | --- | --- |
| 512 × 512 × 3,600 合成 CT / synthetic CT | 3D Slicer 5.12.4 · GDCM & DCMTK | 943,718,400 个体素全部相同 / all voxels matched |
| [TCIA 4D Lung](https://doi.org/10.7937/K9/TCIA.2016.ELN8YGLE) · 10 × 149 层 / slices | Slicer GDCM 留存的数组和矩阵 / saved arrays and transforms | 390,594,560 个体素全部相同 / all voxels matched |
| 同一组肺 CT 的三个正交方向 / three orthogonal views of the same lung CT | 按物理位置对齐 / matched physical coordinates | 90 个切面 / planes · 12,441,600 个采样点 / samples · 最大绝对差 / max absolute difference ≤ 6.79 × 10⁻¹⁰ HU |

这些结果仅覆盖上述数据和处理路径。三维预览可能按硬件限制降低分辨率。测试没有评价疾病识别或 AI 模型的临床准确率。

These checks cover the listed data and viewing paths. The 3D preview can use reduced resolution to fit the hardware. The checks do not assess clinical accuracy or AI diagnostic performance.

## 发布检查 / Platform checks

- **macOS**　402 份文件，7,262 项通过。138 项跳过中，113 项在对应环境补验通过，含模型下载。Metal 和软件渲染各完成 210 项原生界面检查。用实际 DMG 验证了从 2.14.0 更新和重启。
- **Windows x64**　[阅片回归](https://github.com/junforge-dev/voxplane/actions/runs/52543877718) 5,339 项通过，1 项限 macOS。[打包与升级验证](https://github.com/junforge-dev/voxplane/actions/runs/52547111756) 8,517 次通过，226 次跳过，含重复执行。安装版和便携版均从固定的 2.5.0 基线恢复了非空工作区。2.14.0 便携版请退出后手动下载至独立文件夹。
- **PACS**　本次未重启外部实验环境，25 项外部服务测试沿用 VoxPlane `e49414f1` 和 Isotome `42429058` 的结果。相关 PACS 模块和测试未变。部署到具体环境前仍需验证传输和接收。
- **分发**　Mac 包使用临时签名，未经 Apple 公证。Windows 包未签名。分享旧版匿名导出前请重新逐帧检查。发布页提供三个安装包及对应的 SHA-256。

The Mac suite passed 7,262 checks in 402 files. Of 138 initial skips, 113 passed separately, including the model download. Native UI checks covered 210 cases each on Metal and software rendering. The Mac upgrade used the actual DMG from a 2.14.0 installation. Windows reading tests passed 5,339 cases with one Mac-only skip. Packaging jobs recorded 8,517 passes and 226 skips, including repeat runs. Both Windows packages restored nonempty workspaces from the pinned 2.5.0 baseline. Exit 2.14.0 portable and download the new version into a separate folder.

The external PACS lab was offline. The 25 lab cases last passed on the earlier revisions listed above. The PACS modules and tests were unchanged. Confirm interoperability in the deployment environment. The Mac build is ad hoc signed and unnotarized. Windows binaries are unsigned. Review each frame of older anonymized exports before sharing. Compare downloads with the SHA-256 files in the release.
