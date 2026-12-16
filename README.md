<p align="center">
  <img src="src/voxplane/qml/assets/brand/voxplane-mark.svg" width="80" alt="VoxPlane logo">
</p>

# VoxPlane

[简体中文](README.md) | [English](README.en.md)

[产品主页](https://junforge-dev.github.io/voxplane/) · [在线操作手册](https://junforge-dev.github.io/voxplane/zh/) · [完整离线手册（ZIP）](https://junforge-dev.github.io/voxplane/VoxPlane-manual.zip)

VoxPlane 是开源的桌面 DICOM 工作台。打开 CT、MR 和 PET 影像，可以逐层阅片、做多平面重建和融合，也可以测量、修改分割轮廓、把选中的结果导出为 PDF 或科研 CSV。普通阅片无需配置 AI。

[macOS · Apple Silicon](https://github.com/junforge-dev/voxplane/releases/download/v2.13.0/VoxPlane-2.13.0-macos-arm64.dmg) · [Windows · 安装版](https://github.com/junforge-dev/voxplane/releases/download/v2.13.0/VoxPlane-2.13.0-windows-x64-setup.exe) · [Windows · 便携版](https://github.com/junforge-dev/voxplane/releases/download/v2.13.0/VoxPlane-2.13.0-windows-x64-portable.exe) · [版本记录](https://github.com/junforge-dev/voxplane/releases)

[2.13.0 发布说明](docs/releases/v2.13.0.md) · [观看 60 秒操作演示](https://junforge-dev.github.io/voxplane/assets/voxplane-zh.mp4?v=2.13.0)

**安装与升级**　可从 2.10.0 直接升级。先备份工作区并保留原始影像。Mac 包仅支持 Apple 芯片，采用临时签名，未经 Apple 公证，首次打开可能被系统拦截。部分组件以 macOS 15 为部署目标，更早的系统尚未验证。下文的 macOS 14+ 仅指可选 AI 工具的运行环境。

![MR 多平面联动](docs/screenshots/2.13/reader-dark-zh-CN.png)

## 本地阅片速度

在 Apple M5、32 GiB 内存的 Mac 上，用开发版 `bf61adcf` 打开合成 CT 和公开 T1 MR。每格是**从提交导入到应用内首幅画面就绪的中位秒数**，各测 6 次。应用已启动，保留系统文件缓存。每个视图单独计时，包含扫描，ZIP 还包含解压。

| 帧数 | 输入 | MB | 2D 首图 | MPR 三面 | 3D 体绘制 |
| :--- | :--- | ---: | ---: | ---: | ---: |
| 1 | 单张 CT 文件 | 0.53 | 0.225 | — | — |
| 100 | 增强 CT 单文件 | 52.44 | 0.275 | 0.362 | 0.558 |
| 192 | T1 MR 文件夹 | 48.08 | 0.305 | 0.436 | 0.736 |
| 192 | T1 MR ZIP | 13.07 | 0.323 | 0.436 | 0.760 |
| 100 | CT 文件夹 | 52.52 | 0.261 | 0.350 | 0.550 |
| 100 | CT ZIP | 29.97 | 0.279 | 0.361 | 0.553 |
| 1,000 | CT 文件夹 | 525.17 | 0.567 | 1.177 | 1.591 |
| 1,000 | CT ZIP | 299.75 | 0.777 | 1.387 | 1.791 |
| 3,600 | CT 文件夹 | 1,890.60 | 1.720 | 4.670 | 6.081 † |
| 3,600 | CT ZIP | 1,079.10 | 2.247 | 4.322 | 6.233 † |

单帧不适用体重建。† 3,600 层 CT 的 3D 在本机使用 2,048 层预览，2D 可查看全部原始切片。该组 MPR 波动较大，另做 12 对复测，文件夹和 ZIP 的中位数分别为 3.509 秒和 4.350 秒。表内保留首轮 6 次的结果。

另测空窗口启动。新副本首次启动的中位数为 1.690 秒，再次启动 0.887 秒。已发布的 2.13.0 早于这个开发版，其他设备和样本的表现可能不同。[完整用时、波动、编码、内存和逐次数据](docs/performance-bf61adcf.md) · [上轮屏幕实测与视图切换](docs/performance.md)

## 架构与生态

- **原生桌面工作站**：基于 Qt 6 / QML 与 OpenGL 本地渲染构建，提供低延迟大序列阅片、交互式三维重建与离线影像分析。
- **共享医学影像内核**：底层几何、像素编解码、PET 定量、MPR/CPR 重采样、QA 与 PACS 能力统一复用开源内核 [Isotome](https://github.com/junforge-dev/isotome)。
- **跨平台协同**：同一项目生态还提供面向 Web 与移动端的 C/S 架构查看器 [DicomVision](https://github.com/junforge-dev/DicomVisionClient)。

## 贡献者与致谢

感谢所有为 VoxPlane 提供贡献与支持的朋友。

<table>
<tr>
<td align="center">
  <a href="https://github.com/JennyTuan">
    <img src="https://avatars.githubusercontent.com/u/124764964?v=4&amp;s=128" width="64" height="64" alt="JennyTuan 的 GitHub 头像"><br>
    <strong>JennyTuan</strong>
  </a>
</td>
<td align="center">
  <a href="https://github.com/bjmvictor">
    <img src="https://avatars.githubusercontent.com/u/62158808?v=4&amp;s=128" width="64" height="64" alt="bjmvictor 的 GitHub 头像"><br>
    <strong>bjmvictor</strong>
  </a>
</td>
</tr>
</table>

## 功能概览

| 模块 | 功能 |
| --- | --- |
| 本地影像 | 文件、文件夹与 ZIP / RAR / 7z / TAR 等压缩包混选、拖入、后台导入；DICOM 标签查看与序列“当前阅片”指示。 |
| PACS | DICOMweb 查询下载；支持传统 DICOM（DIMSE）的连接测试、查询与回传导入。 |
| 二维与对比 | 调窗、反白、伪彩、播放、平铺、自定义多视口；2–4 序列对比、患者空间／相对进度联动。 |
| 重建与三维 | 三平面与斜面 MPR、手动 CPR（含路径编辑与 CSV / PDF 测量报告）、厚层投影、双序列 MPR 对比；体绘制、模板、裁剪、CT 去床板与 CT 多时相 4D。 |
| PET/CT 融合 | CT、PET、融合与 MIP 联动；SUV／源单位显示、手动刚性配准、融合比例与融合 3D。 |
| 测量与标注 | 长度、角度、曲线、矩形／椭圆／自由形状 ROI；文字和箭头、列表管理、复制粘贴、撤销重做；支持 `Esc` 退出空绘图工具与 `Q` 整体重置前二次确认。 |
| 分割与 VOI | CT/PET 阈值分割、球形／椭球 VOI；CT/MR/PET 掩膜管理、2D→MPR 定向分割导入、画笔／橡皮、「填充＋轮廓」内侧对比边界显示、连通区域编辑与统计。 |
| 本地 AI | TotalSegmentator CT 多器官与肾囊肿分割（3 mm 快速模型）、MONAI 肺结节候选检测与 PyRadiomics 14 项 CT 病灶组学；组学独立开关、慢网断点续传与清华镜像重试、底部全局状态栏取消、离线推理。 |
| 分析与导出 | CT 水模 QA／圆形 ROI、点源 MTF、斜坡线 FWHM 与层厚；PNG、DICOM（匿名导出保留 `StackID`/`ConvolutionKernel`）、统一范围 CSV / PDF、SEG / SR、NRRD。 |
| 工作区与偏好 | 多页签、独立窗口、新建／保存／恢复、关闭页签结果保留；主题、简中／英／巴西葡语三语切换、输入与显示设置、离线手册。支持工具栏排序、“更多”激活指示、窗模板收藏与视图区最大化。 |

## 从阅片到 CT 批量统计

2.13.0 一次交付[路线图](docs/roadmap.md)中的三个里程碑。只想看图时，拖入文件夹或 ZIP，双击序列即可。需要整理测量时，再打开页签栏右侧的 **结果**。

1. **设置阅片习惯**　按 **⌘,** 或 **Ctrl+,** 打开[设置](docs/display-settings.md)。搜索窗宽、PET、匿名或小数位。手选色表独立保留，点击 **恢复跟随默认** 可重新联动。重置窗模板会保留自定义项。
2. **找回结果**　切换到 **整个工作区（含已关闭）**，点 **定位** 回到原图。单击行可选择，**⌘A / Ctrl+A** 仅选当前筛选范围内可用的结果。可以为一位患者预览 PDF，或跨患者导出[科研 CSV](docs/workspace-results-v1.md)。
3. **汇总 CT 区域**　确认分割和 VOI 后，点 **只选 CT 区域 → CT 批量统计**。核对预检的病例数、区域数和样表，再选择目录并点 **运行统计**。也可以直接在左侧导入[样例清单](docs/examples/ct-batch/manifest.csv)。

| [工作区结果](docs/workspaces.md#工作区结果) | [CT 批量统计与续跑](docs/ct-batch.md) |
| --- | --- |
| ![筛选 CT 区域](docs/screenshots/2.13/results-zh-CN.png) | ![预检样表](docs/screenshots/2.13/batch-zh-CN.png) |

基础统计无需模型，14 项影像组学单独启用。从工作区启动批量统计会在本机保留 CT、掩膜和编号映射。研究编号仍能在本机回查，导出文件须按敏感数据管理。[查看完整步骤](https://junforge-dev.github.io/voxplane/zh/workspace.html#step-10)

## 显示与导出预设

在设置中分别配置 **影像初始显示、截图、报告**，通过实时预览确认效果。默认使用影像自带窗值；选择窗模板时显示具体 WW / WL。截图可设置图像大小、叠加与匿名选项，保存前查看实际输出；报告可设置纸张、方向、内容与署名，并放大预览和翻页。预设只影响后续操作，当前视口保持原状态。

![报告预设与放大的页面预览](docs/screenshots/76-report-presets-voxplane-2.7.0.png)

## 从 PACS 查询到阅片

在 **设置 → 数据源** 管理多个 PACS 连接，按患者、检查号、模态或日期查询，选择序列后后台导入并打开 2D；可继续进入 MPR、3D 或查看 Tag。导入支持进度、取消与重复序列合并，完整校验后才加入工作区。

- **DICOMweb**：QIDO-RS 查询与 WADO-RS 下载，支持无认证、Basic 和 Bearer。
- **传统 DICOM（DIMSE）**：C-ECHO 测试、Study Root C-FIND 查询、C-MOVE 回传，导入期间临时接收 C-STORE。填写 PACS 地址及远端 AE、本机接收 AE、监听 IPv4 与端口；PACS 端也需登记可回传的接收节点。

[![传统 DICOM 设置、查询与序列导入演示](docs/screenshots/52-dimse-import-voxplane-2.6.0.gif)](docs/screenshots/51-dimse-settings-voxplane-2.6.0.png)

原生界面演示，使用本机真实 DIMSE 服务和合成 DICOM 数据。C-ECHO 成功只代表连接测试通过；查询权限与回传链路需通过实际序列导入验证。当前 DIMSE 不含 C-GET、DICOM TLS、上传或常驻接收服务，具体部署条件见 [PACS 配置](docs/pacs.md) 与 [实际联调范围](docs/validation/dicom-dimse.md)。

## 本地 AI 自动分割 · TotalSegmentator

从 CT 阅片到器官分割，在同一工作区中完成（仅适用于规则正交、具备有效 HU 标定的 CT；不支持 MR、PET、2D、非 HU 或含无效填充像素的影像）：

- **按需选择器官**：在 CT 的 MPR / 4D 中搜索、勾选模型支持的结构，默认肝脏、脾脏和双肾。
- **离线推理与全局取消**：连接已有或应用隔离的 TotalSegmentator 环境，在本地离线计算当前时相的完整 CT，影像数据始终保留在本机；托管环境支持 CPU / Apple MPS（Windows x64、macOS 14+ Apple Silicon，需 10 GiB 空间；高级配置连接外部环境时还可选 CUDA）。安装依赖支持清华 PyPI 镜像自动重试，大权重带 SHA-256 校验与慢网字节范围断点续传，运行中可通过底部全局状态栏「取消任务」随时中止。
- **结果继续编辑**：三平面叠加查看，画笔／橡皮精修、「填充＋轮廓」内侧对比边界显示、显隐、撤销；随工作区保存，或导出 SEG / NRRD（自动分割结果用于研究与辅助核查，需由使用者确认和精修）。

| 设置 → AI 环境与模型管理 | CT 多器官分割实景演示（TotalSegmentator 示例 CT） |
| --- | --- |
| [![设置 → AI 环境与模型管理](docs/screenshots/2.13/ai-settings-zh-CN.png)](docs/screenshots/2.13/ai-settings-zh-CN.png) | [![CT 多器官分割演示](docs/screenshots/local-ai/zh-CN/organ-segmentation.gif)](docs/screenshots/local-ai/zh-CN/organ-segmentation.png) |

在 **设置 → AI** 打开 **启用本地 AI**，在 **CT 器官与病灶分割** 旁点击 **一键安装**。器官分割和肾囊肿分析共用同一份 TotalSegmentator（3 mm 快速模型）；兼容已有环境或缺失模型自动补齐，新装依赖隔离于应用目录。多器官分割示例数据来自 Jakob Wasserthal et al., [TotalSegmentator reference CT](https://github.com/wasserth/TotalSegmentator/blob/master/tests/reference_files/example_ct.nii.gz)（[TotalSegmentator 许可](https://github.com/wasserth/TotalSegmentator#license)）。

<details>
<summary>合成模体流程演示（选择、失败重试与成功导入）</summary>

[![VoxPlane 自动分割流程：合成模体中的选择、失败重试与成功导入](docs/screenshots/49-ai-workflow-voxplane-2.6.0.gif)](docs/screenshots/48-ai-complete-voxplane-2.6.0.png)

合成模体流程演示模拟推理输出以展示选择、失败重试和成功导入，不代表模型精度或计算耗时。手动指定环境可在 CT 的 **MPR / 4D → 分割 → 自动分割 → 高级配置** 中设置。

</details>

[配置与使用教程](https://junforge-dev.github.io/voxplane/zh/segmentation.html) · [TotalSegmentator 项目](https://github.com/wasserth/TotalSegmentator)

## CT 病灶分析与影像组学

1. **安装与运行条件**：在 CT 的 **CT AI 分析** 侧栏或 **设置 → AI → CT 自动分析** 打开 **启用本地 AI** 并按需安装 **CT 器官与病灶分割**（TotalSegmentator，10 GiB，CPU / Apple MPS）或 **CT 病灶候选检测**（MONAI `lung_nodule_ct_detection`，4 GiB，CPU，在可用硬件上支持 CUDA、不使用 Apple MPS；两者支持 Windows x64 与 macOS 14+ Apple Silicon）。开关默认关闭，单独启用不会下载；仅首次安装/补齐模型时联网（安装包支持清华 PyPI 镜像自动重试，模型权重带 SHA-256 校验与慢网字节范围断点续传），安装后全程离线本机推理，影像始终保留在本机。**病灶组学**（PyRadiomics，2 GiB，CPU）位于 **设置 → AI** 的独立区块，额外支持 **macOS 11+ Intel Mac**，且关闭本地 AI 开关时也可直接安装和使用。
2. **检测肺结节与分割肾囊肿（区分输出形态）**：打开规则正交、具备 HU 标定且无灰度填充冲突的 CT MPR 或 4D 页签（不支持 MR、PET、普通 2D 或非 HU 影像）。可单选肺结节、肾囊肿或依次运行：
   - **肺结节候选（MONAI）**：输出**三维候选框与置信度评分**（不自动生成分割掩膜），支持定位、隐藏候选框与 `待复核 / 已保留 / 已排除` 状态切换。如需提取结节组学，请先点击 **编辑病灶**（可用三维球形画笔）勾画或导入三维分割掩膜。
   - **肾囊肿候选（TotalSegmentator）**：直接输出**可查看和精修的三维候选掩膜**，并记录各自复核状态。
3. **跨切面复核与任务取消**：点击候选条跳转至三切面定位核查并按需精修掩膜；长耗时推理或下载可通过主窗口底部全局状态栏 **取消任务** 中止，并在分割显示中对比 [仅轮廓与「填充＋轮廓」内侧对比边界效果](docs/screenshots/local-ai/zh-CN/outline-modes.png)。再次分析可在侧栏切换新旧结果，保存工作区保留历次运行、掩膜和复核记录（自动结果仅供研究与辅助核查，需人工确认和精修）。
4. **病灶影像组学（PyRadiomics `CT-native-25HU-v1`）**：在 **病灶组学** 中确认一个与源 CT 正交网格一致的三维病灶掩膜——前景在 **层 × 行 × 列三个轴向均须至少覆盖 2 个体素**（单层二维轮廓不能计算三维组学）。软件以固定预设 `CT-native-25HU-v1`（原始体素网格不做重采样、**25 HU** 灰度分箱、最多 512 个分箱上限、GLCM 纹理距离 **1 个体素**）离线提取 **14 项指标**：形状 4 项（体素体积、网格体积、表面积、球形度）、一阶灰度统计 8 项（最低/P10/平均/中位/P90/最高 CT 值、方差、灰度熵）、GLCM 纹理 2 项（对比度、联合能量）；导出 CSV 附带引擎版本、预设参数、体素间距与局限说明。关闭 AI 时也可分析手绘、导入或由 2D 定向导入至 MPR 的掩膜；修改掩膜会自动标记旧报告为过期，重新计算即可更新。

| 肺结节检测（MONAI） | 病灶影像组学（PyRadiomics 14 项指标） |
| --- | --- |
| [![MONAI 肺结节检测演示](docs/screenshots/local-ai/zh-CN/lung-nodule.gif)](docs/screenshots/local-ai/zh-CN/lung-nodule.png) | [![PyRadiomics 病灶影像组学演示](docs/screenshots/local-ai/zh-CN/lung-radiomics.gif)](docs/screenshots/local-ai/zh-CN/lung-radiomics.png) |

肺结节与影像组学演示数据基于公开数据集 Armato SG III et al., [LIDC-IDRI](https://doi.org/10.7937/K9/TCIA.2015.LO9QL9SX) (TCIA, 2015) 与 Fedorov A et al., [DICOM-LIDC-IDRI-Nodules](https://doi.org/10.7937/TCIA.2018.H7UMFURQ) (TCIA, 2018)（[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)）。

[MONAI 肺结节检测模型](https://huggingface.co/MONAI/lung_nodule_ct_detection) · [PyRadiomics](https://pyradiomics.readthedocs.io/)

## 二维阅片与序列对比

原始切片与轴位／冠状位／矢状位重建可在视口内切换，各自保留位置和显示状态。CT / MR 支持调窗与反白，PET 使用定量显示范围；布局支持序列拖放、最多 6 × 6 网格和双击放大。

**四角信息与画布**：设置中定义全局显隐默认，视口可独立覆盖或恢复跟随。2D 左上角切面选择器随四角信息显隐。开启 **正方形视口** 会调整应用窗口，使当前 2D 画布为正方形；手动调整窗口或侧栏使其变形后自动取消。

**双指缩放**适用于各类影像视图：触屏围绕双指中心，触控板围绕鼠标位置缩放，无需切换工具。左侧序列树与缩略图以 **当前阅片** 标签标出正在查看的序列；工具栏收纳在 **更多** 中的激活工具也会保持高亮指示。选中序列后，按 **D / X / T / Y** 快速打开 2D / MPR / 3D / CPR；右键菜单显示可用快捷键。**A** 打开标注、**E** 打开导出；当前工具菜单、文本输入和弹窗优先处理自己的按键。空闲绘图工具按 **Esc** 直接退出返回浏览，按 **Q** 执行整体重置前会弹出确认对话框提示将清除对应测量与标注，保留结果前请先保存工作区。

[![序列右键菜单与视图快捷键](docs/screenshots/65-view-shortcuts-voxplane-2.6.0.png)](https://junforge-dev.github.io/voxplane/zh/workspace.html#step-6)

**2–4 序列对比**可逐项同步翻页、调窗、缩放等操作，重新开启同步时以当前选中视口为准。兼容的患者空间支持位置联动、定位线及 Alt＋单击定位；也可按相对进度比较不同层数。MR 默认独立调窗／反白。空间联动与进度对应均不执行自动配准。

<table>
<tr>
<td width="50%"><b>MR 阅片</b><br><a href="docs/screenshots/07-mr-reading-voxplane-2.6.0.png"><img src="docs/screenshots/07-mr-reading-voxplane-2.6.0.png" alt="MR 阅片" width="100%"></a></td>
<td width="50%"><b>自定义多视口</b><br><a href="docs/screenshots/10-2d-layout-voxplane-2.6.0.png"><img src="docs/screenshots/10-2d-layout-voxplane-2.6.0.png" alt="自定义多视口" width="100%"></a></td>
</tr>
</table>

### 辨识影像、收藏窗模板与专注阅片

页签第一行优先显示原始序列描述，第二行显示患者与有效检查信息；缺失字段不占位，悬停查看完整来源。身份隐藏设置同时覆盖新增的阅片身份信息。窗值统一按 **WW → WL** 显示；CT 模板可星标收藏并优先排列，点击星标不改变当前窗值，模板列表独立滚动。

![CT 窗模板收藏与独立滚动列表](docs/screenshots/55-window-favorites-voxplane-2.6.0.png)

点击页签栏右端的 **最大化视图区**，或按 **F12**（部分 Mac 键盘需 Fn+F12），同时隐藏左右面板和按钮栏；再次操作恢复原宽度与展开状态。此状态仅作用于当前窗口，与双击放大单个视口、系统全屏各自独立。

![最大化与还原视图区](docs/screenshots/54-focus-view-voxplane-2.6.0.gif)

## MPR、CPR、3D 与 4D

- **MPR**：轴位、冠状位、矢状位联动，支持斜面重建、七种布局及 MIP / MinIP / Mean / Sum 厚层投影；四宫格可显示 3D 空间参考并联动旋转。
- **CPR**：从 CT / MR 序列右键菜单或 MPR 的 **更多 → CPR** 进入。可绘制多条三维路径，编辑并撤销控制点。完成后保留参考平面，按 `V` 在参考图和结果双视图间切换。按 `J` / `K` 沿中心线逐点浏览，按 `S` / `E` 标记区间两端。支持薄层、最大和平均投影，可显示采样宽度及投影厚度。普通定量测量在参考平面与垂直横截面完成，点击已有测量可返回原切面，并支持导出 CPR **CSV / PDF 测量报告**。工作区可恢复路径与测量，也可匿名导出曲面图、横截面或布局 PNG。
- **3D**：CT、MR、PET 体绘制，支持模板、调窗、方向、旋转和圈选裁剪；CT 提供 20 个模板及去床板。
- **4D**：CT 多时相同步播放，分割和 VOI 按时相保存；可独立播放当前时相切片。影像及导出 PNG 标明实际显示的时相。

![CPR 曲面重建：参考视图、曲面图和垂直横截面](docs/screenshots/61-cpr-reference-voxplane-2.6.0.png)

**双序列 MPR 对比**提供常驻的位置、旋转、CT 调窗与物理显示比例开关，默认独立操作。开启调窗／比例同步以当前组为准；位置／旋转同步保留原有偏移并同步后续操作。双击切面可并排放大对应平面，联动不执行自动配准。

**MPR 布局切换**：三平面与 3D 同屏，可调整布局、放大单个视图并记住布局。

![MPR 四宫格与布局切换](docs/screenshots/11-mpr-layouts-voxplane-2.6.0.gif)

<table>
<tr>
<td width="50%"><b>斜面重建</b><br><a href="docs/screenshots/14-oblique-mpr-voxplane-2.6.0.png"><img src="docs/screenshots/14-oblique-mpr-voxplane-2.6.0.png" alt="旋转切面的斜面 MPR" width="100%"></a></td>
<td width="50%"><b>双序列 MPR 对比</b><br><a href="docs/screenshots/09-mpr-compare-voxplane-2.6.0.png"><img src="docs/screenshots/09-mpr-compare-voxplane-2.6.0.png" alt="两组影像的三平面联动对比" width="100%"></a></td>
</tr>
</table>

**3D 模板与旋转**

![CT 3D 模板切换与旋转](docs/screenshots/04-volume-presets-voxplane-2.6.0.gif)

**4D 多时相播放**

![CT 多时相同步播放](docs/screenshots/03-4d-playback-voxplane-2.6.0.gif)

## PET/CT 融合

CT、PET、融合切面与全体积 MIP 联动显示；可切换三向切面、调整色表与融合比例，进行手动刚性配准。PET 按元数据提供 SUV 或源活度单位；切面中的 VOI／阈值分割使用原始定量数据。融合 3D 可分别控制 CT 与 PET 的显示。

![PET/CT 切面与融合比例切换](docs/screenshots/05-pet-ct-fusion-voxplane-2.6.0.gif)

<table>
<tr>
<td width="50%"><b>二维融合</b><br><a href="docs/screenshots/05-pet-ct-fusion-voxplane-2.6.0.png"><img src="docs/screenshots/05-pet-ct-fusion-voxplane-2.6.0.png" alt="CT、PET、融合和 MIP 四视图" width="100%"></a></td>
<td width="50%"><b>三维融合</b><br><a href="docs/screenshots/06-fusion-3d-voxplane-2.6.0.png"><img src="docs/screenshots/06-fusion-3d-voxplane-2.6.0.png" alt="CT 解剖结构与 PET 信号的三维融合" width="100%"></a></td>
</tr>
</table>

## 测量、分割与报告

- **测量与标注**：长度、角度、曲线、矩形／椭圆／自由形状 ROI，提供面积、周长和强度统计；支持文字／箭头、列表定位、重命名、显隐、锁定、复制粘贴、撤销重做与 `Esc` 退出空绘图工具。
- **分割与 VOI**：CT/PET 阈值分割和球形／椭球 VOI；CT/MR/PET 掩膜可用画笔／橡皮精修、连通区域保留或删除。支持从 2D 视图定向导入分割至 MPR、自由形状 ROI 转单层分割、轮廓／填充（含 [「填充＋轮廓」一像素内侧对比边界](docs/screenshots/local-ai/zh-CN/outline-modes.png)）、不透明度、区域管理和撤销重做。
- **结果**：测量导出统一范围的 CSV / PDF 或 DICOM SR，PDF 自动匹配测量所在平面的参考图；分割支持 DICOM SEG（附带 `AUTOMATIC` 自动算法元数据并在缺少 `FrameOfReferenceUID` 时给出清晰引导）和 NRRD / Slicer 往返交换，保留重叠区域、名称与颜色。

**自由形状测量**：逐点单击至少三个控制点，按 Enter 或双击完成平滑闭合轮廓并查看统计。双击只提交已有点。

选中已完成的测量或标注后，可用 **⌘C / ⌘V（Windows：Ctrl+C / Ctrl+V）** 复制粘贴；操作栏获得焦点后仍有效。输入框和弹窗优先处理自己的按键，粘贴到当前视口后重新计算统计。QA 圆不使用这组剪贴板快捷键。

复制矩形、椭圆或自由手绘 ROI 后，在同一序列、同一时相的另一张原始 2D 切片选择“在本层原位粘贴 ROI”，即可保留轮廓并按目标层像素重算统计。默认使用 ⇧⌘V（Windows 为 Ctrl+Shift+V）。

[本层粘贴后的 ROI 统计](docs/screenshots/roi-in-place-2.8.0.png) · [导出前逐帧核对](docs/screenshots/export-frames-2.8.0.png)

未选中的 ROI 使用紧凑标签，选中后展开统计；点数不足时不显示指标。部分超出影像的 ROI 仅按有效像素计算灰度统计，面积和尺寸仍保留完整绘制范围。

![测量工具与分组结果列表](docs/screenshots/63-measurement-voxplane-2.6.0.png)

**曲线测量**：逐点单击至少三个控制点，按 Enter 或双击完成，即可测量平滑路径的实际弧长。

![曲线测量与控制点](docs/screenshots/33-curve-measurement-voxplane-2.6.0.gif)

**分割精修**：毫米或相对视图尺寸的画笔与橡皮，支持当前切面或 3D 球形范围。

![MR 分割绘制、擦除与撤销重做](docs/screenshots/38-segmentation-refinement-voxplane-2.6.0.gif)

<table>
<tr>
<td width="50%"><b>关联结果导入</b><br><a href="docs/screenshots/33-associated-import-voxplane-2.6.0.png"><img src="docs/screenshots/33-associated-import-voxplane-2.6.0.png" alt="右侧导入匹配影像的 SEG / NRRD" width="100%"></a></td>
<td width="50%"><b>分割与报告导出</b><br><a href="docs/screenshots/32-structured-report-voxplane-2.6.0.png"><img src="docs/screenshots/32-structured-report-voxplane-2.6.0.png" alt="SEG、SR 与 NRRD 导出" width="100%"></a></td>
</tr>
</table>

### CT 质量分析

- **QA**：分别查看 CT 值与均匀性、水中噪声和模体外空气；圆形区域支持移动、四个控制点缩放、删除及撤销重做，尺寸上限随当前区域变化。松开后自动计算，失败可点 **计算** 重试。指标按现有 ROI 条件显示，旧记录不自动重算。导出 PDF 包含截图与统计表，区分水模和空气报告；默认不署软件名称，可在导出设置中自定义。
- **MTF / FWHM**：点源 MTF 支持矩形选区、自动确定取样区域与边界显示，日常采用 110% 自适应积分范围；斜坡线 FWHM 和层厚独立分析。结果、ROI 与参数随工作区保存，旧结果仅在主动重新计算时更新。

<table>
<tr>
<td width="50%"><b>CT 水模 QA</b><br><a href="docs/screenshots/68-water-qa-voxplane-2.6.0.png"><img src="docs/screenshots/68-water-qa-voxplane-2.6.0.png" alt="CT 值、噪声与均匀性分析" width="100%"></a></td>
<td width="50%"><b>点源 MTF</b><br><a href="docs/screenshots/67-mtf-analysis-voxplane-2.6.0.png"><img src="docs/screenshots/67-mtf-analysis-voxplane-2.6.0.png" alt="独立的点源 MTF 曲线与空间分辨率分析" width="100%"></a></td>
</tr>
</table>

## 数据管理与工作区

左侧导入原始 DICOM 影像，右侧 **导入结果** 导入关联 SEG / NRRD 掩膜（缺少 `FrameOfReferenceUID` 时提供引导提示）。导出前可逐帧核对画面及烧录文字，分别查看所选帧数和实际输出数。源序列可导出 PNG 或 DICOM（匿名导出保留 `StackID` 与 `ConvolutionKernel` 以维持栈结构与重建核信息），当前视图可保存 PNG 截图；整序列导出与视口截图的作用域说明见 [导出说明](docs/export.md)。

多页签可拖出成为独立窗口；工作区保存影像引用、布局、测量、分割掩膜与分析结果，并恢复之前选择的工具和精修参数。从序列列表打开影像时，若同一序列已有同类页签则直接切换并保留阅片状态，否则新建页签。误关时可在页签栏右键菜单选择 **撤销关闭页签**，或按 Ctrl+Shift+T／⇧⌘T。会话保留最近关闭的 20 个已就绪且无编辑的阅片页签，已完成的编辑结果随工作区保存。工作区保存影像引用和结果，仍需保留原始文件；未完成草稿与撤销历史不保存。支持自动恢复、跟随系统或固定主题、本地 JSON 语言包与窗模板、离线手册、反馈和可关闭的启动更新检查。

按 **F1** 打开内置手册，离线搜索操作步骤、快捷键和可放大的静态配图。点击 **在线观看演示** 可在浏览器中打开对应步骤。无网络时可先[下载带动画的完整中英文手册](https://junforge-dev.github.io/voxplane/VoxPlane-manual.zip)，解压后打开 `index.html`。

![内置手册与在线演示入口](docs/screenshots/2.13/manual-zh-CN.png)

<table>
<tr>
<td width="50%"><b>导入后工作区</b><br><a href="docs/screenshots/69-workspace-home-voxplane-2.6.0.png"><img src="docs/screenshots/69-workspace-home-voxplane-2.6.0.png" alt="打开选中序列或继续导入" width="100%"></a></td>
<td width="50%"><b>PACS 浏览器</b><br><a href="docs/screenshots/16-pacs-browser-voxplane-2.6.0.png"><img src="docs/screenshots/16-pacs-browser-voxplane-2.6.0.png" alt="PACS 检查查询与序列下载" width="100%"></a></td>
</tr>
<tr>
<td><b>独立窗口</b><br><a href="docs/screenshots/13-detached-tabs-voxplane-2.6.0.png"><img src="docs/screenshots/13-detached-tabs-voxplane-2.6.0.png" alt="页签分离为独立窗口" width="100%"></a></td>
<td><b>工作区恢复</b><br><a href="docs/screenshots/72-workspace-voxplane-2.6.0.png"><img src="docs/screenshots/72-workspace-voxplane-2.6.0.png" alt="新建、打开与保存工作区" width="100%"></a></td>
</tr>
</table>

影像来源窗口左侧分区显示 **收藏目录** 与 **最近打开**，右侧浏览文件。路径栏的星标可收藏当前目录；最近记录单击打开，选中行末尾可清除单项，也可 **删除全部**。清除历史不删除文件或收藏。通过收藏标题旁的 **⋯** 管理名称、路径和顺序，重启后保留。

![收藏目录快捷切换](docs/screenshots/66-image-sources-voxplane-2.6.0.png)

### 核对外部文档

在 2D 打开单帧原图序列，选择右侧 **导入结果 → 打开 SR / GSPS**。按项目切换，可在对应切片上查看支持的测量与标注。青色叠加仅用于核对，关闭文档即移除，不写入工作区或报告。

CSV 和 PDF 现在也会列出 MTF50、MTF10 双向结果、实际算法及质量提示。报告固定使用 lp/mm，不受屏幕图表单位影响。导出 MTF 和 FWHM 前会重新核对原始切片。请保留原图，缺少像素指纹的旧结果需重新计算。

[![在合成模体原图上核对 SR 测量](docs/screenshots/2.10/sr-zh-CN.png)](docs/screenshots/2.10/sr-zh-CN.png)

[只读文档的支持范围](docs/document-review.md) · [查看 GSPS 标注叠加示例](docs/screenshots/2.10/gsps-zh-CN.png)

## 外观与操作偏好

在 **设置 → 外观与语言** 中选择 **跟随系统**，界面会随系统切换深浅色。也可固定为深色、中性深灰或浅色。中性深灰采用石墨灰面板与低饱和青色强调，保持影像区域突出。主题即时生效并在重启后保留，影像窗宽窗位与色表独立设置。

![中性深灰主题下的 MR 阅片](docs/screenshots/2.13/reader-graphite-zh-CN.png)

[深色主题](docs/screenshots/2.13/reader-dark-zh-CN.png) · [浅色主题](docs/screenshots/2.13/reader-light-zh-CN.png)

可设置界面大小、鼠标拖动、滚轮方向与工具快捷键，按钮标签会显示当前快捷键。支持数字键的菜单打开时，按数字可选取对应项。重复或保留按键会被拦截。四角信息直接显示示例，支持角内排序、跨角拖动、添加和删除，松手自动保存。十字线、比例尺、测量样式和 ROI 指标也可配置。内置中文、英文与巴西葡萄牙语，并支持添加本地 JSON 语言包。左侧栏操作与右侧工具说明文字可独立开关。隐私设置支持新视图隐藏身份叠加、清除最近工作区记录。

![主题、语言和按钮文字设置](docs/screenshots/2.13/settings-zh-CN.png)

![四角信息直接编辑与跨角移动](docs/screenshots/58-corner-editor-voxplane-2.6.0.gif)

[鼠标操作与工具快捷键设置](docs/screenshots/2.13/input-zh-CN.png)

### 按阅片任务组织工具栏

在 **设置 → 工具栏** 调整左侧视图入口，以及右侧的 **常用／更多** 工具。右侧以 **2D 阅片、MPR 重建、3D、平铺、4D、融合** 六类选择，展开细分选项后按单序列／对比模式和图像类型分别配置。

直接拖动带图标的按钮排序或跨组放置，也可选中后前移、后移、转组。常用区最多 7 项；修改先保留为草稿，**保存** 后应用到所有窗口并持久保留，**取消** 放弃草稿，**恢复当前默认** 只调整当前配置。文件、PACS 与底部系统入口位置固定。

![按视图分类拖动工具、调整常用与更多并保存](docs/screenshots/53-toolbar-customization-voxplane-2.6.0.gif)

已发布安装包支持下载校验与应用内更新。更新提示按界面语言显示简短摘要，可查看完整发布说明。[更新设置](docs/screenshots/43-update-settings-voxplane-2.6.0.png)

[整序列导出完成](docs/screenshots/46-export-complete-voxplane-2.6.0.png) · [自动分割失败与重试](docs/screenshots/47-ai-error-voxplane-2.6.0.png)

[查看完整界面图集](docs/screenshots/README.md)

## 支持范围

- 支持常规 CT / MR、经典静态／全身 PET、Enhanced CT / MR，以及 RLE、JPEG、JPEG-LS、JPEG 2000 像素解码。开发版新增 [HTJ2K 完整帧解码](docs/compressed-dicom.md)，含无损 RPCL。MPR / 3D 需要规则空间采样，PET 定量取决于影像元数据；Enhanced CT 时相按组浏览，暂不接入 4D。未进行 HU 标定或包含异常灰度填充的 CT 会在组学与病灶分析中给出适用提示并避免误计算。
- 常见 RGB、YBR 与 PALETTE COLOR DICOM 支持二维、平铺、多帧播放及 PNG 导出；物理尺寸测量需要有效像素间距，不开放彩色 MPR / 3D 或 HU 分析。
- 界面完整支持简体中文、English 与 Português (Brasil) 三语切换。
- NRRD 支持当前时相体数据导出，以及匹配原始网格的分割导入导出；暂不提供独立 NRRD 影像浏览或自动重采样。
- 暂不支持 NIfTI、动态／门控／Enhanced PET、MR 4D、fMRI / DTI 分析，以及将 SR / RTSTRUCT 导入为可编辑对象。
- SEG / SR 保留源身份与影像引用，不使用 PNG / 普通 DICOM 导出的匿名选项；匿名导出也不会擦除像素内烧录文字。

## 文档与运行

[在线操作手册](https://junforge-dev.github.io/voxplane/zh/) · [影像支持](docs/image-support.md) · [本地导入](docs/local-import.md) · [PACS](docs/pacs.md) · [PET 与融合](docs/pet-mpr-fusion.md) · [分割与 VOI](docs/mpr-segmentation-voi.md) · [导出](docs/export.md) · [离线手册说明](docs/manual.md) · [开发与打包](docs/packaging.md)

```bash
uv run voxplane
```
