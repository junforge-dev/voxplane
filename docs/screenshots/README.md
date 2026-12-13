# 功能图集

VoxPlane 的实际应用界面：当前界面截图与操作动画。[中文首页](../../README.md) · [English README](../../README.en.md)

## 2.13.0 阅片、结果与研究

| 任务 | 简体中文 | English |
| --- | --- | --- |
| MR 多平面联动 | [当前外观](2.13/reader-dark-zh-CN.png) | [Linked MR views](2.13/reader-dark-en-US.png) |
| 工作区结果 | [选择 CT 区域](2.13/results-zh-CN.png) | [Select CT regions](2.13/results-en-US.png) |
| CT 批量统计 | [预检样表](2.13/batch-zh-CN.png) | [Sample table](2.13/batch-en-US.png) |
| 鼠标与快捷键 | [设置](2.13/input-zh-CN.png) | [Preferences](2.13/input-en-US.png) |
| 内置手册 | [快速开始](2.13/manual-zh-CN.png) | [Quick start](2.13/manual-en-US.png) |

[主页视频的素材和许可](2.13/README.md)。下方保留了以往版本的任务演示，旧画面的按钮位置可能不同。

## 2D 结果核对

合成模体演示。青色标注只用于核对外部文档，原图不变。

| 文档 | 中文 | English |
| --- | --- | --- |
| SR | [测量与来源切片](2.10/sr-zh-CN.png) | [Measurements and source slice](2.10/sr-en-US.png) |
| GSPS | [只读图形与标签](2.10/gsps-zh-CN.png) | [Read-only graphics and labels](2.10/gsps-en-US.png) |

## 本地 AI 与影像组学

实景界面截图与操作动画（含 `zh-CN` / `en-US` 双语图集、LIDC-IDRI 与 TotalSegmentator 公开示例署名及说明见 [local-ai/README.md](local-ai/README.md)）：

<table>
<tr>
<td width="50%"><b>设置 → AI 环境与模型管理</b><br><a href="2.13/ai-settings-zh-CN.png"><img src="2.13/ai-settings-zh-CN.png" alt="设置 → AI 环境与模型管理" width="100%"></a></td>
<td width="50%"><b>CT 多器官分割（TotalSegmentator）</b><br><a href="local-ai/zh-CN/organ-segmentation.gif"><img src="local-ai/zh-CN/organ-segmentation.png" alt="CT 多器官分割" width="100%"></a></td>
</tr>
<tr>
<td width="50%"><b>MONAI 肺结节检测</b><br><a href="local-ai/zh-CN/lung-nodule.gif"><img src="local-ai/zh-CN/lung-nodule.png" alt="MONAI 肺结节检测" width="100%"></a></td>
<td width="50%"><b>PyRadiomics 14 项病灶影像组学</b><br><a href="local-ai/zh-CN/lung-radiomics.gif"><img src="local-ai/zh-CN/lung-radiomics.png" alt="PyRadiomics 14 项病灶影像组学" width="100%"></a></td>
</tr>
<tr>
<td width="50%"><b>轮廓与「填充＋轮廓」内侧对比边界对照</b><br><a href="local-ai/zh-CN/outline-modes.png"><img src="local-ai/zh-CN/outline-modes.png" alt="仅轮廓与填充＋轮廓内侧对比边界对照" width="100%"></a></td>
<td width="50%"><b>English Screenshots Index</b><br>详见 <a href="local-ai/README.md">local-ai/README.md</a>（包含 <code>en-US/</code> 完整截图与 GIF）</td>
</tr>
</table>

## 2.8.0 测量与导出

- [在目标切片上查看原位粘贴后的 ROI 统计](roi-in-place-2.8.0.png) · [English](en/roi-in-place-2.8.0.png)
- [导出前逐帧核对影像与烧录文字提示](export-frames-2.8.0.png) · [English](en/export-frames-2.8.0.png)

## 2.6.0 界面

中英文截图与动画均由 VoxPlane 2.6.0 候选版本重新捕获，使用合成或匿名展示影像。窗口内容与相应功能状态一同核对；AI 动画使用模拟推理输出，仅说明操作流程。

- [水模 QA](68-water-qa-voxplane-2.6.0.png) · [English](en/68-water-qa-voxplane-2.6.0.png)
- [空气 QA](71-qa-air-voxplane-2.6.0.png) · [English](en/71-qa-air-voxplane-2.6.0.png)
- [工作区](72-workspace-voxplane-2.6.0.png) · [English](en/72-workspace-voxplane-2.6.0.png)
- [四角信息](73-corners-voxplane-2.6.0.png) · [English](en/73-corners-voxplane-2.6.0.png)

## 操作动画

- [本地 AI 自动分割：器官选择、失败重试与成功导入](49-ai-workflow-voxplane-2.6.0.gif)（合成模体流程演示，模拟推理输出）
- [ZIP 压缩包拖拽导入](06-zip-drag-voxplane-2.6.0.gif)
- [测量工具与分组结果列表](63-measurement-voxplane-2.6.0.png) · [English](en/63-measurement-voxplane-2.6.0.png)
- [绘图样式设置](64-drawing-styles-voxplane-2.6.0.png) · [English](en/64-drawing-styles-voxplane-2.6.0.png)
- [画笔、橡皮与撤销重做](38-segmentation-refinement-voxplane-2.6.0.gif)
- [4D 多时相播放](03-4d-playback-voxplane-2.6.0.gif)
- [CT 3D 模板与旋转](04-volume-presets-voxplane-2.6.0.gif)
- [PET/CT 切面与融合比例](05-pet-ct-fusion-voxplane-2.6.0.gif)
- [MPR 布局切换](11-mpr-layouts-voxplane-2.6.0.gif)
- [曲线测量](33-curve-measurement-voxplane-2.6.0.gif)
- [新增本地语言包](../../src/voxplane/qml/assets/help/language-pack-voxplane-2.6.0.gif)

## 阅片与布局

<table>
<tr>
<td width="50%"><b>MR 阅片</b><br><a href="07-mr-reading-voxplane-2.6.0.png"><img src="07-mr-reading-voxplane-2.6.0.png" alt="MR 阅片" width="100%"></a></td>
<td width="50%"><b>Enhanced MR 分组对比（模体）</b><br><a href="08-enhanced-mr-compare-voxplane-2.6.0.png"><img src="08-enhanced-mr-compare-voxplane-2.6.0.png" alt="Enhanced MR 分组对比（模体）" width="100%"></a></td>
</tr>
<tr>
<td width="50%"><b>2D 多视口</b><br><a href="10-2d-layout-voxplane-2.6.0.png"><img src="10-2d-layout-voxplane-2.6.0.png" alt="2D 多视口" width="100%"></a></td>
<td width="50%"><b>序列平铺</b><br><a href="12-mr-montage-voxplane-2.6.0.png"><img src="12-mr-montage-voxplane-2.6.0.png" alt="序列平铺" width="100%"></a></td>
</tr>
<tr>
<td width="50%"><b>双序列 MPR 对比</b><br><a href="09-mpr-compare-voxplane-2.6.0.png"><img src="09-mpr-compare-voxplane-2.6.0.png" alt="双序列 MPR 对比" width="100%"></a></td>
<td width="50%"><b>MPR 四宫格</b><br><a href="11-mpr-3d-layout-voxplane-2.6.0.png"><img src="11-mpr-3d-layout-voxplane-2.6.0.png" alt="MPR 四宫格" width="100%"></a></td>
</tr>
<tr>
<td width="50%"><b>斜面重建</b><br><a href="14-oblique-mpr-voxplane-2.6.0.png"><img src="14-oblique-mpr-voxplane-2.6.0.png" alt="斜面重建" width="100%"></a></td>
<td width="50%"><b>厚层投影</b><br><a href="27-thick-slab-voxplane-2.6.0.png"><img src="27-thick-slab-voxplane-2.6.0.png" alt="厚层投影" width="100%"></a></td>
</tr>
</table>

## 曲面重建 CPR

完成路径后留在参考视图。按 `V` 切换到结果双视图，曲面图上 A、B 标出沿中心线测量的区间，横截面上的实线和虚线标出采样宽度与投影厚度。

[参考四视图（中文）](61-cpr-reference-voxplane-2.6.0.png) · [English](en/61-cpr-reference-voxplane-2.6.0.png)

[结果双视图（中文）](60-cpr-results-voxplane-2.6.0.png) · [Results (English)](en/60-cpr-results-voxplane-2.6.0.png)

![CPR 曲面图与垂直横截面](61-cpr-reference-voxplane-2.6.0.png)

## 三维与融合

<table>
<tr>
<td width="50%"><b>3D 体绘制</b><br><a href="04-volume-rendering-voxplane-2.6.0.png"><img src="04-volume-rendering-voxplane-2.6.0.png" alt="3D 体绘制" width="100%"></a></td>
<td width="50%"><b>3D 圈选裁剪</b><br><a href="29-volume-crop-voxplane-2.6.0.png"><img src="29-volume-crop-voxplane-2.6.0.png" alt="3D 圈选裁剪" width="100%"></a></td>
</tr>
<tr>
<td width="50%"><b>4D 多时相</b><br><a href="03-4d-mpr-voxplane-2.6.0.png"><img src="03-4d-mpr-voxplane-2.6.0.png" alt="4D 多时相" width="100%"></a></td>
<td width="50%"><b>PET/CT 融合</b><br><a href="05-pet-ct-fusion-voxplane-2.6.0.png"><img src="05-pet-ct-fusion-voxplane-2.6.0.png" alt="PET/CT 融合" width="100%"></a></td>
</tr>
<tr>
<td width="50%"><b>融合 3D</b><br><a href="06-fusion-3d-voxplane-2.6.0.png"><img src="06-fusion-3d-voxplane-2.6.0.png" alt="融合 3D" width="100%"></a></td>
</tr>
</table>

## 测量、分割与分析

### 本地 AI 自动分割 · TotalSegmentator

支持在 **设置 → AI** 一键安装或复用已有的 TotalSegmentator 环境，与肾囊肿分析共用本地安装，对 CT 当前时相进行分割并使用现有工具精修与保存。

[![自动分割成功导入与 MPR 叠加（合成模体）](48-ai-complete-voxplane-2.6.0.png)](49-ai-workflow-voxplane-2.6.0.gif)

<table>
<tr>
<td width="50%"><b>测量与标注</b><br><a href="01-2d-measurement-voxplane-2.6.0.png"><img src="01-2d-measurement-voxplane-2.6.0.png" alt="测量与标注" width="100%"></a></td>
<td width="50%"><b>MPR 阈值分割</b><br><a href="02-mpr-segmentation-voxplane-2.6.0.png"><img src="02-mpr-segmentation-voxplane-2.6.0.png" alt="MPR 阈值分割" width="100%"></a></td>
</tr>
<tr>
<td width="50%"><b>VOI 分析</b><br><a href="20-voi-voxplane-2.6.0.png"><img src="20-voi-voxplane-2.6.0.png" alt="VOI 分析" width="100%"></a></td>
<td width="50%"><b>CT 水模 QA</b><br><a href="68-water-qa-voxplane-2.6.0.png"><img src="68-water-qa-voxplane-2.6.0.png" alt="CT 水模 QA" width="100%"></a></td>
</tr>
<tr>
<td width="50%"><b>点源 MTF</b><br><a href="67-mtf-analysis-voxplane-2.6.0.png"><img src="67-mtf-analysis-voxplane-2.6.0.png" alt="点源 MTF" width="100%"></a></td>
<td width="50%"><b>自由形状 ROI 转分割</b><br><a href="31-freehand-to-seg-voxplane-2.6.0.png"><img src="31-freehand-to-seg-voxplane-2.6.0.png" alt="自由形状 ROI 转分割" width="100%"></a></td>
</tr>
<tr>
<td width="50%"><b>SEG / SR / NRRD 导出</b><br><a href="32-structured-report-voxplane-2.6.0.png"><img src="32-structured-report-voxplane-2.6.0.png" alt="SEG / SR / NRRD 导出" width="100%"></a></td>
<td width="50%"><b>SEG / NRRD 导入</b><br><a href="33-associated-import-voxplane-2.6.0.png"><img src="33-associated-import-voxplane-2.6.0.png" alt="SEG / NRRD 导入" width="100%"></a></td>
</tr>
<tr>
<td width="50%"><b>画笔与橡皮精修</b><br><a href="38-segmentation-refinement-voxplane-2.6.0.png"><img src="38-segmentation-refinement-voxplane-2.6.0.png" alt="画笔与橡皮精修" width="100%"></a></td>
<td width="50%"><b>多个分割区域管理</b><br><a href="34-segment-management-voxplane-2.6.0.png"><img src="34-segment-management-voxplane-2.6.0.png" alt="多个分割区域管理" width="100%"></a></td>
</tr>
</table>

## 数据与工作区

<table>
<tr>
<td width="50%"><b>拖拽 ZIP 到内容区</b><br><a href="35-zip-drop-voxplane-2.6.0.png"><img src="06-zip-drag-voxplane-2.6.0.gif" alt="拖拽 ZIP 到内容区并完成导入的动画" width="100%"></a></td>
<td width="50%"><b>PACS 浏览器</b><br><a href="16-pacs-browser-voxplane-2.6.0.png"><img src="16-pacs-browser-voxplane-2.6.0.png" alt="PACS 浏览器" width="100%"></a></td>
</tr>
<tr>
<td width="50%"><b>本地导入</b><br><a href="15-mixed-import-voxplane-2.6.0.png"><img src="15-mixed-import-voxplane-2.6.0.png" alt="本地导入" width="100%"></a></td>
<td width="50%"><b>工作区全景</b><br><a href="69-workspace-home-voxplane-2.6.0.png"><img src="69-workspace-home-voxplane-2.6.0.png" alt="工作区全景" width="100%"></a></td>
</tr>
<tr>
<td width="50%"><b>PACS 导入</b><br><a href="23-pacs-import-voxplane-2.6.0.png"><img src="23-pacs-import-voxplane-2.6.0.png" alt="PACS 导入" width="100%"></a></td>
<td width="50%"><b>DICOM 标签</b><br><a href="21-dicom-tags-voxplane-2.6.0.png"><img src="21-dicom-tags-voxplane-2.6.0.png" alt="DICOM 标签" width="100%"></a></td>
</tr>
<tr>
<td width="50%"><b>整序列导出完成</b><br><a href="46-export-complete-voxplane-2.6.0.png"><img src="46-export-complete-voxplane-2.6.0.png" alt="导出" width="100%"></a></td>
<td width="50%"><b>工作区保存对话框</b><br><a href="17-workspace-voxplane-2.6.0.png"><img src="17-workspace-voxplane-2.6.0.png" alt="工作区保存对话框" width="100%"></a></td>
</tr>
<tr>
<td width="50%"><b>独立窗口</b><br><a href="13-detached-tabs-voxplane-2.6.0.png"><img src="13-detached-tabs-voxplane-2.6.0.png" alt="独立窗口" width="100%"></a></td>
<td width="50%"><b>阅片工具栏</b><br><a href="24-compact-sidebars-voxplane-2.6.0.png"><img src="24-compact-sidebars-voxplane-2.6.0.png" alt="阅片工具栏" width="100%"></a></td>
</tr>
<tr>
<td width="50%"><b>深色主题</b><br><a href="2.13/reader-dark-zh-CN.png"><img src="2.13/reader-dark-zh-CN.png" alt="深色主题" width="100%"></a></td>
<td width="50%"><b>浅色主题</b><br><a href="2.13/reader-light-zh-CN.png"><img src="2.13/reader-light-zh-CN.png" alt="浅色主题" width="100%"></a></td>
</tr>
<tr>
<td width="50%"><b>显示设置</b><br><a href="22-display-settings-voxplane-2.6.0.png"><img src="22-display-settings-voxplane-2.6.0.png" alt="显示设置" width="100%"></a></td>
<td width="50%"><b>离线手册</b><br><a href="2.13/manual-zh-CN.png"><img src="2.13/manual-zh-CN.png" alt="离线手册" width="100%"></a></td>
</tr>
</table>

## 外观与预设

在 **设置 → 外观与语言** 选择跟随系统，也可固定为深色、中性深灰或浅色。下图为中性深灰主题的完整 MR 阅片界面，主题偏好会在重启后保留。

![中性深灰主题下的 MR 阅片](2.13/reader-graphite-zh-CN.png)

- [跟随系统主题（中文）](2.13/settings-zh-CN.png) · [Follow system (English)](2.13/settings-en-US.png)
- [本地 JSON 窗模板](39-window-presets-voxplane-2.6.0.png)

## 设置与开始页面

- [鼠标与工具快捷键](2.13/input-zh-CN.png)
- [隐私设置](41-privacy-settings-voxplane-2.6.0.png)
- [导入后工作区入口](69-workspace-home-voxplane-2.6.0.png) · [English](en/69-workspace-home-voxplane-2.6.0.png)
- [导出完成与再次导出](46-export-complete-voxplane-2.6.0.png) · [English](en/46-export-complete-voxplane-2.6.0.png)
- [自动分割失败与重试](47-ai-error-voxplane-2.6.0.png) · [English](en/47-ai-error-voxplane-2.6.0.png)
- [自动分割成功导入](48-ai-complete-voxplane-2.6.0.png) · [English](en/48-ai-complete-voxplane-2.6.0.png)

其他示例沿用相应版本的界面，按钮文字及快捷键提示可能不同。自动分割为合成模体及模拟推理输出的流程演示，不表示模型精度或耗时。

- [更新摘要（中文）](43-update-settings-voxplane-2.6.0.png) · [Update summary (English)](en/43-update-settings-voxplane-2.6.0.png)

## 2.7.0 显示与导出预设

当前版本原生窗口截图，使用内置示例；报告按页面宽度显示并可滚动。

- [影像初始显示](75-initial-display-voxplane-2.7.0.png) · [English](en/75-initial-display-voxplane-2.7.0.png)
- [报告预设](76-report-presets-voxplane-2.7.0.png) · [English](en/76-report-presets-voxplane-2.7.0.png)
- [截图预设](77-screenshot-presets-voxplane-2.7.0.png) · [English](en/77-screenshot-presets-voxplane-2.7.0.png)
