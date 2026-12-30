# 本地 AI 演示素材

这些中英文素材来自 macOS 上运行的 VoxPlane。为减少重复，图集与操作手册共用同一份原图。演示压缩了等待时间，播放时长不代表推理速度。

**2.15 肺部演示**使用 149 层合成 CT，在已安装所需组件的环境中录制。MONAI 在本机运行并返回候选框。组学演示从单独预设的三维掩膜开始，使用 PyRadiomics 计算 14 项指标。合成数据仅演示操作，结果供研究与人工复核。

| 素材 | 建议图注 | 中文 | English |
| --- | --- | --- | --- |
| AI 设置 | 按阅片任务查看可安装的工具与当前支持的功能。 | [截图](../2.15/ai-settings-zh-CN.png) | [Screenshot](../2.15/ai-settings-en-US.png) |
| 器官分割 | 在 CT 中选择器官，本地分割肝、脾和双肾，在三个切面核查轮廓。 | [截图](../../../src/voxplane/qml/assets/help/tutorials/organ-segmentation-voxplane-2.8.0.png) · [动图](../../../src/voxplane/qml/assets/help/tutorials/organ-segmentation-voxplane-2.8.0.gif) | [Screenshot](../../../src/voxplane/qml/assets/help/en/tutorials/organ-segmentation-voxplane-2.8.0.png) · [Animation](../../../src/voxplane/qml/assets/help/en/tutorials/organ-segmentation-voxplane-2.8.0.gif) |
| 肺结节候选 | 从右侧 **CT AI 分析** 面板底部开始或取消任务。点击 **定位**，在三个切面核对候选框。 | [截图](../../../src/voxplane/qml/assets/help/tutorials/lung-nodule-voxplane-2.15.0.png) · [动图](../../../src/voxplane/qml/assets/help/tutorials/lung-nodule-voxplane-2.15.0.gif) | [Screenshot](../../../src/voxplane/qml/assets/help/en/tutorials/lung-nodule-voxplane-2.15.0.png) · [Animation](../../../src/voxplane/qml/assets/help/en/tutorials/lung-nodule-voxplane-2.15.0.gif) |
| 病灶组学 | 在 **分割 → 病灶组学** 确认掩膜，在结果表下方开始分析或导出 CSV。 | [截图](../../../src/voxplane/qml/assets/help/tutorials/lung-radiomics-voxplane-2.15.0.png) · [动图](../../../src/voxplane/qml/assets/help/tutorials/lung-radiomics-voxplane-2.15.0.gif) | [Screenshot](../../../src/voxplane/qml/assets/help/en/tutorials/lung-radiomics-voxplane-2.15.0.png) · [Animation](../../../src/voxplane/qml/assets/help/en/tutorials/lung-radiomics-voxplane-2.15.0.gif) |

另有一套[肾囊肿定位与组学素材](kits23-noncommercial/README.md)，使用条款为 CC BY-NC-SA 4.0。为主页选用时请留意非商业限制。该旧版演示的组学操作行现已移至结果表下方。

[查看同一切面、同一缩放下的仅轮廓与增强轮廓对照](zh-CN/outline-modes.png)。两种显示使用相同掩膜。增强模式将对比线画在边界内侧。

## 影像来源与署名

**2.15 合成 CT。** 两种语言使用同一组体素，间距 0.5 × 0.5 × 0.75 mm。掩膜包含 4,164 个体素，体素体积为 780.75 mm³。演示使用 MONAI Lung Nodule CT Detection 0.6.10 和 PyRadiomics 3.1.0，组学预设为 `CT-native-25HU-v1`。

**器官分割。** Jakob Wasserthal et al., TotalSegmentator。输入取自项目发布的参考影像 `example_ct.nii.gz`，以原有体素及空间方向封装为 112 层 DICOM。四个器官的轮廓由 VoxPlane 调用本机 TotalSegmentator 2.18.0 快速模型生成。[原始演示影像](https://github.com/wasserth/TotalSegmentator/blob/master/tests/reference_files/example_ct.nii.gz) · [项目署名与许可](https://github.com/wasserth/TotalSegmentator#license)

## 历史演示与许可

[2.15 视频](../2.15/README.md) 第 36–41 秒沿用 2.8 版真实公开病例的[中文原图](../2.14/lung-candidate-zh.png)和[英文原图](../2.14/lung-candidate-en.png)。以下记录对应这段视频及旧版演示。

**肺部 CT。** Armato SG III et al., LIDC-IDRI, The Cancer Imaging Archive (2015)。本例为 LIDC-IDRI-0001 的 133 层公开 CT，来自 NCI Imaging Data Commons。候选检测演示选取公开结节标注附近的 160 × 160 × 32 体素作为输入，保留原始 HU、间距与患者坐标，得到 2 个候选。动图定位的是评分最高的一项，其中心与参考轮廓包围盒中心相距约 2.3 mm。这段演示用于说明局部候选复核。整套 133 层影像的 CPU 检测在本轮录制的 15 分钟等待时限内未完成。组学演示使用完整 CT 和原始 DICOM SEG。截图与动画中的窗位、切面、十字线和模型叠加由 VoxPlane 生成。使用这些素材时，请在图片说明或主页的素材来源中保留数据署名、数据链接和许可链接。[原始 CT](https://doi.org/10.7937/K9/TCIA.2015.LO9QL9SX) · [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)

**结节轮廓。** Fedorov A et al., DICOM-LIDC-IDRI-Nodules, The Cancer Imaging Archive (2018)。组学演示使用公开的 DICOM SEG 标注 “Nodule 1 – Annotation Nodule 001”。MONAI 演示单独运行肺结节候选检测，显示检测框和评分。组学表使用所导入的三维轮廓，体素体积约 7,298.355 mm³，以掩膜体素数和 CT 空间间距独立复核。[DICOM SEG 数据与署名](https://doi.org/10.7937/TCIA.2018.H7UMFURQ) · [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) · [MONAI 模型说明](https://github.com/Project-MONAI/model-zoo/tree/dev/models/lung_nodule_ct_detection)
