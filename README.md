# VoxPlane · DICOM 阅片器

[English](README.en.md) · [官网](https://junforge-dev.github.io/voxplane/) · [下载](#下载) · [快速开始](https://junforge-dev.github.io/voxplane/zh/quick-start.html) · [60 秒演示](https://junforge-dev.github.io/voxplane/assets/voxplane-zh.mp4?v=2.15.0) · [操作手册](https://junforge-dev.github.io/voxplane/zh/)

**3,600 层 CT，0.418 秒看到首图。** 在 Apple M5 上拖入 1.89 GB 文件夹，扫描其余切片时就能开始阅片。直接打开 1.08 GB ZIP，首图用时 1.108 秒。Mac 和 Windows 安装包均小于 85 MB。

[格式与 PACS](#导入与格式) · [对比与重建](#阅片与重建) · [PET/CT](#融合与定量) · [测量与分割](#测量与分割) · [AI 与批处理](#科研与批处理) · [质控与导出](#质控与导出) · [工作区与设置](#工作区与设置)

| CT 输入 | 2D 首图 | 扫描完成并核对 | MPR | 3D |
| :--- | ---: | ---: | ---: | ---: |
| 3,600 层 · 文件夹 1.89 GB | **0.418** | 1.740 | 3.703 | 4.522* |
| 3,600 层 · ZIP 1.08 GB | **1.108** | 2.448 | 4.215 | 5.214* |
| 1,000 层 · 文件夹 525 MB | **0.308** | 0.729 | 1.140 | 1.592 |
| 1,000 层 · ZIP 300 MB | **0.494** | 0.913 | 1.335 | 1.760 |

2.15 阅片代码 · Apple M5 · 32 GiB · 合成 CT。应用已打开，保留文件缓存。各列从导入开始，取 6 次中位数（秒）。扫描结束后核对首图来源。MPR、3D 独立计时。\* 3,600 层的 MPR 保留全分辨率，3D 用 2,048 层预览。[Windows、Mac 与发布版复测](docs/performance.md)

## 下载

**2.15.0**　[macOS · Apple 芯片 · 80.5 MB](https://github.com/junforge-dev/voxplane/releases/download/v2.15.0/VoxPlane-2.15.0-macos-arm64.dmg) · [Windows x64 · 安装版 · 84.9 MB](https://github.com/junforge-dev/voxplane/releases/download/v2.15.0/VoxPlane-2.15.0-windows-x64-setup.exe) · [便携版 · 124.5 MB](https://github.com/junforge-dev/voxplane/releases/download/v2.15.0/VoxPlane-2.15.0-windows-x64-portable.exe)

Mac 包采用临时签名，**未经 Apple 公证**，首次启动可能被拦截。Apple 芯片版需要 macOS 15 或更高版本。Windows 包未签名。升级前请备份工作区并保留原始影像。[发布说明与校验文件](https://github.com/junforge-dev/voxplane/releases/tag/v2.15.0)

**升级提醒**　2.14.0 Windows 便携版请先退出，手动下载到独立文件夹。旧版匿名导出、去床板图像和历史配准请对照原片复核。

## 功能速查

| MR 三平面联动 | PET/CT 融合 |
| :---: | :---: |
| [<img src="docs/screenshots/2.15/reader-dark-zh-CN.png" alt="轴位、冠状位与矢状位联动" width="420">](docs/screenshots/2.15/reader-dark-zh-CN.png) | [<img src="docs/screenshots/05-pet-ct-fusion-voxplane-2.6.0.png" alt="CT、PET、融合与 PET MIP 四视图" width="420">](docs/screenshots/05-pet-ct-fusion-voxplane-2.6.0.png) |

### 导入与格式

- [本地打开](https://junforge-dev.github.io/voxplane/zh/local-import.html)　拖入文件、文件夹、ZIP、RAR、7z、TAR 或 GZ，支持混合导入、追加补片、重复影像去重和目录收藏。
- [PACS](https://junforge-dev.github.io/voxplane/zh/pacs.html)　DICOMweb 查询和下载（QIDO-RS、WADO-RS），传统 DICOM（DIMSE）支持 C-ECHO、C-FIND、C-MOVE 和导入期间的 C-STORE 接收。
- [影像类型](https://junforge-dev.github.io/voxplane/zh/supported-images.html)　经典与增强 CT/MR、静态或全身 PET、彩色 2D。[增强 MR](https://junforge-dev.github.io/voxplane/zh/mr.html) 按回波、扩散方向、b 值和时相分组。
- [投照与动态影像](docs/image-support.md)　扫描中可先看 2D。新增 CR、供显示的 DX、内镜静态图 ES、照片 XC、二次采集 SC、超声 US、经典造影 XA 和透视 RF。支持的灰度或彩色 DICOM 片段可逐帧浏览、暂停标注和导出单帧 PNG。
- [压缩与标签](docs/compressed-dicom.md)　RLE、JPEG、JPEG-LS、JPEG 2000、HTJ2K 整帧解码。查看 DICOM Tag、传输语法和有损压缩记录。

### 阅片与重建

- [2D 阅片](https://junforge-dev.github.io/voxplane/zh/2d.html)　多视口拖放、精确跳层、连续播放、[CT/MR 平铺](https://junforge-dev.github.io/voxplane/zh/montage.html)、调窗、反白、伪彩、缩放、旋转和镜像。按 F12 收起两侧栏。
- [多序列对比](https://junforge-dev.github.io/voxplane/zh/compare2d.html)　2–4 组 2D 并排同步翻页，或两组 MPR 六宫格对照。可分别联动位置和旋转，需自行核对解剖位置。
- [MPR 多平面重建](https://junforge-dev.github.io/voxplane/zh/mpr.html)　正交与斜切面、十字定位、含 3D 的四宫格，厚层投影可选 MIP、MinIP、Mean、Sum。
- [CPR 曲面重建](https://junforge-dev.github.io/voxplane/zh/cpr.html)　在 CT 或 MR 上编辑多条三维路径，沿路径查看曲面图、横截面并测量。
- [3D 体绘制](https://junforge-dev.github.io/voxplane/zh/volume.html)　CT、MR、PET 三维浏览，CT 提供 20 种预设、去床板和自由裁剪。重建需要规则的空间采样。
- [4D CT](https://junforge-dev.github.io/voxplane/zh/4d.html)　在同一位置对比经典 CT 的匹配时相。支持独立序列，也能识别同一序列内标记明确、切片完整的时相。

[2.15.0 图集](docs/screenshots/README.md) · 合成影像实拍

| 4D CT · 第 3/5 时相 | 多帧超声 · 第 1 段第 13/24 帧 |
| :---: | :---: |
| [<img src="src/voxplane/qml/assets/help/tutorials/4d-playback-voxplane-2.15.0.png" alt="固定位置查看 CT 的五个时相" width="420">](src/voxplane/qml/assets/help/tutorials/4d-playback-voxplane-2.15.0.png) | [<img src="docs/screenshots/2.15/cine-13-zh-CN.png" alt="按原始帧号查看超声，当前为 600 毫秒" width="420">](docs/screenshots/2.15/cine-13-zh-CN.png) |

### 融合与定量

- [PET/CT 融合](https://junforge-dev.github.io/voxplane/zh/fusion.html)　同步查看 CT、PET、融合和 PET MIP，点击投影定位峰值。支持融合 3D 和[手动刚性配准](https://junforge-dev.github.io/voxplane/zh/registration.html)。
- [SUV 测量](https://junforge-dev.github.io/voxplane/zh/pet-units.html)　独立调整 PET 色表、强度和融合比例。元数据满足条件时可换算 SUVbw，否则保留源单位。

### 测量与分割

- [测量与标注](https://junforge-dev.github.io/voxplane/zh/measurement.html)　长度、角度、曲线弧长、矩形、椭圆及自由形状 ROI，支持[箭头与文字](https://junforge-dev.github.io/voxplane/zh/annotation.html)、[编辑、复制和撤销](https://junforge-dev.github.io/voxplane/zh/measurement-edit.html)。
- [ROI](https://junforge-dev.github.io/voxplane/zh/measurement-roi.html) / [VOI](https://junforge-dev.github.io/voxplane/zh/voi.html)　统计二维面积、三维体积、均值、标准差和极值。自由形状 ROI 可转为单层分割。
- [三维分割](https://junforge-dev.github.io/voxplane/zh/segmentation.html)　绝对值或百分比阈值、画笔与橡皮、连通区域保留或删除、[多区域管理及精修](https://junforge-dev.github.io/voxplane/zh/interaction.html)。
- [3D Slicer 交换](docs/mpr-segmentation-voi.md)　导入与原图网格匹配的二值 DICOM SEG、`.seg.nrrd` 或整数标签 NRRD。可导出体数据与分割继续编辑。

### 科研与批处理

- [可选本地 AI](https://junforge-dev.github.io/voxplane/zh/ai-setup.html)　TotalSegmentator 进行 CT 器官分割、生成肾囊肿候选掩膜。MONAI 提供肺结节候选框与评分，供人工复核。
- [影像组学](https://junforge-dev.github.io/voxplane/zh/segmentation.html)　PyRadiomics 从 CT 与对齐的三维掩膜提取特征，可独立安装。肺结节候选框需先勾画或导入掩膜。
- [CT 批量统计](docs/ct-batch.md)　从工作区选择分割或 VOI，也可导入 CSV 清单。预检样表、计算体积和 HU 统计、选配组学、续跑与[科研 CSV](docs/workspace-results-v1.md) 导出。[试用合成样例](docs/examples/ct-batch)

| 本地器官分割 | CT 批处理预检 |
| :---: | :---: |
| [<img src="src/voxplane/qml/assets/help/tutorials/organ-segmentation-voxplane-2.8.0.png" alt="三切面核对器官轮廓" width="460">](src/voxplane/qml/assets/help/tutorials/organ-segmentation-voxplane-2.8.0.png) | [<img src="docs/screenshots/2.15/batch-zh-CN.png" alt="选择输出前核对样表" width="350">](docs/screenshots/2.15/batch-zh-CN.png) |

### 质控与导出

- [CT 质控](https://junforge-dev.github.io/voxplane/zh/water-qa.html)　水模 QA 包括[水 CT 值与均匀性](https://junforge-dev.github.io/voxplane/zh/qa-water.html)、[水中噪声](https://junforge-dev.github.io/voxplane/zh/qa-noise.html)和[模体外空气](https://junforge-dev.github.io/voxplane/zh/qa-air.html)测量。
- [空间分辨率与层厚](https://junforge-dev.github.io/voxplane/zh/mtf.html)　[MTF](https://junforge-dev.github.io/voxplane/zh/point-mtf.html) 查看 X/Y 曲线及 MTF50、MTF10，[FWHM](https://junforge-dev.github.io/voxplane/zh/ramp-fwhm.html) 测量半高宽与层厚。
- [SR 与 GSPS 复核](docs/document-review.md)　在 2D 原始切片上只读查看能匹配到单帧源图的测量、图形和文字，逐项定位原图。
- [影像导出](https://junforge-dev.github.io/voxplane/zh/export.html)　当前视口或整页 PNG/JPEG、整序列 PNG、原始或匿名 DICOM。匿名 DICOM 保留源文件的所有帧。分享前请逐帧检查文字和人脸。
- [测量报告](https://junforge-dev.github.io/voxplane/zh/measurement-report.html)　CSV、带切片参考图的 PDF、DICOM SEG 与 TID 1500 SR。SEG 和 SR 保留患者身份及原图引用。

### 工作区与设置

- [保存与恢复](https://junforge-dev.github.io/voxplane/zh/workspace.html)　拆分多窗口、撤销关闭页签、意外退出恢复、重新关联原图。从工作区结果筛选并定位已关闭页签中的测量。
- [个性化](https://junforge-dev.github.io/voxplane/zh/settings.html)　深蓝、中性深灰、浅色或跟随系统。可调界面大小、工具栏、[鼠标与快捷键](https://junforge-dev.github.io/voxplane/zh/shortcuts.html)、[窗模板与伪彩](https://junforge-dev.github.io/voxplane/zh/colormap.html)、[四角信息与标尺](https://junforge-dev.github.io/voxplane/zh/corners.html)。内置简体中文、英语和巴西葡萄牙语，可[添加语言包](https://junforge-dev.github.io/voxplane/zh/language-packs.html)。

[常见问题](https://junforge-dev.github.io/voxplane/zh/faq.html) · [功能图集](https://junforge-dev.github.io/voxplane/features.html) · [支持范围与限制](docs/image-support.md) · [离线手册 ZIP](https://junforge-dev.github.io/voxplane/VoxPlane-manual.zip) · 从源码运行 `uv run --locked voxplane`
