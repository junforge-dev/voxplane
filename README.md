# VoxPlane · 轻量 DICOM 阅片器

[English](README.en.md) · [官网](https://junforge-dev.github.io/voxplane/) · [60 秒演示](https://junforge-dev.github.io/voxplane/assets/voxplane-zh.mp4?v=2.14.0) · [操作手册](https://junforge-dev.github.io/voxplane/zh/)

**1,000 层 CT，首图 0.565 秒。** 直接打开同一组影像的 ZIP，含解压 0.771 秒。在 macOS 和 Windows 上本地查看 CT、MR 和 PET/CT，常规阅片无需安装 AI。

| CT 层数 | 输入 | 2D 首图 | MPR 三面 | 3D 体绘制 |
| ---: | :--- | ---: | ---: | ---: |
| 1,000 | 文件夹 525 MB | **0.565 秒** | 1.195 秒 | 1.570 秒 |
| 1,000 | ZIP 300 MB | **0.771 秒** | 1.376 秒 | 1.787 秒 |
| 3,600 | 文件夹 1.89 GB | **1.479 秒** | 4.055 秒 | 4.671 秒* |
| 3,600 | ZIP 1.08 GB | **2.268 秒** | 4.348 秒 | 5.990 秒* |

Apple M5，32 GiB，合成 CT。应用已打开，保留系统文件缓存。每项从导入单独计时，取 6 次中位数。\* 3,600 层的 3D 使用 2,048 层预览，2D 可逐层查看全部原图。[完整实测与方法](docs/performance.md)

## 下载 2.14.0

[macOS · Apple 芯片 · 80.2 MB](https://github.com/junforge-dev/voxplane/releases/download/v2.14.0/VoxPlane-2.14.0-macos-arm64.dmg) · [Windows x64 · 安装版 · 84.5 MB](https://github.com/junforge-dev/voxplane/releases/download/v2.14.0/VoxPlane-2.14.0-windows-x64-setup.exe) · [便携版 · 124.1 MB](https://github.com/junforge-dev/voxplane/releases/download/v2.14.0/VoxPlane-2.14.0-windows-x64-portable.exe)

Mac 包采用临时签名，**未经 Apple 公证**，首次启动可能被拦截。建议使用 macOS 15 或更高版本。Windows 包未签名。升级前请备份工作区并保留原始影像。[发布说明与校验文件](https://github.com/junforge-dev/voxplane/releases/tag/v2.14.0)

![VoxPlane 深色界面中的 MR 三平面联动和布局工具](docs/screenshots/2.14/reader-dark-zh-CN.png)

## 主要功能

- **导入与对比**　拖入 DICOM 或压缩包，通过 DICOMweb、DIMSE 查询 PACS。支持增强 CT/MR、[HTJ2K 完整帧](docs/compressed-dicom.md)、多窗联动和序列对比。
- **重建与融合**　MPR、曲面重建 CPR、3D 体绘制、跨序列 4D CT 播放、PET/CT 融合与 SUV 测量。
- **测量与分割**　标注长度和角度，统计 ROI、VOI，编辑三维轮廓。可另装本地 AI 分割及影像组学工具。
- **质控与复核**　分析水模、噪声、MTF 和 FWHM，核对 DICOM SR 测量和 GSPS 标注。
- **保存与导出**　恢复工作区，从结果跳回原图，批量统计 CT 区域，导出 PDF、CSV、DICOM SEG 或 SR。

| 工作区结果 | CT 批量统计 |
| :---: | :---: |
| [![筛选已保存的 CT 区域](docs/screenshots/2.14/results-zh-CN.png)](docs/screenshots/2.14/results-zh-CN.png) | [![运行前核对数量与样表](docs/screenshots/2.14/batch-zh-CN.png)](docs/screenshots/2.14/batch-zh-CN.png) |

[功能图集](https://junforge-dev.github.io/voxplane/features.html) · [影像支持范围](docs/image-support.md) · [离线手册 ZIP](https://junforge-dev.github.io/voxplane/VoxPlane-manual.zip) · 从源码运行 `uv run --locked voxplane`
