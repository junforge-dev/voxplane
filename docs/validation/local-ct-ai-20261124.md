# 本地 CT 病灶分析验证 · 2026-11-24

测试平台为 Apple Silicon macOS。使用实际的 Qt Quick 界面、本地 MONAI 肺结节检测、TotalSegmentator 2.18.0 CT 快速模型和 PyRadiomics 3.1.0。文件选择器由测试提供路径，图像经过软件自己的 DICOM 导入、MPR 显示和分析流程。

## 测试影像和结果

| 输入 | 核对方式 | 结果 |
| --- | --- | --- |
| TotalSegmentator 官方胸腹示例 CT，112 张 | 一次勾选两项任务，核对来源序列、时相、指纹、批次和各自的运行记录 | 两项均完成，均返回 0 个候选。此示例用于验证双任务和零检出状态，没有针对两项病灶的人工真值 |
| KiTS23 case_00002，261 张腹部 CT | 逐层比较 DICOM 和原始图像的 HU 与患者坐标，再把本地模型输出与官方标签 3 比较 | 右侧检出 1 个囊肿，模型体积 26.616 mL。左侧标注的较小囊肿漏检 |
| PyRadiomics lung1、lung2 和对应掩膜 | 在界面导入、确认掩膜、计算并导出。逐项比较表格、CSV、上游基准值和单位 | 两例各 14 项通过，相对容差为 10⁻⁶ |
| 已知位置的肺结节模体 | 运行真实 MONAI 模型，定位三个切面，检查候选框，绘制再擦除掩膜，保存重开 | 首个候选中心与预期相距小于 2 mm，候选复核状态和编辑后的掩膜均可恢复 |

KiTS23 的人工标注包含 45,137 个囊肿体素，其中右侧 40,648 个、左侧 4,489 个。模型预测了 30,157 个右侧体素，与标注重叠 28,887 个。右侧病灶 Dice 为 0.816，计入漏检的左侧病灶后为 0.767。该病例用于验证定位、分割及保存流程，样本量不足以估计临床检出率。[KiTS23 标注](https://github.com/neheller/kits23/blob/main/dataset/case_00002/segmentation.nii.gz) · [原始 CT](https://huggingface.co/datasets/neheller/KiTS-Challenge-Imaging/blob/main/images/case_00002.nii.gz)

在同一 CT 上，先裁剪囊肿区域再推理的流程两侧都输出空掩膜。最终实现对完整视野推理，再提取左右囊肿类别，并在原始图像网格上拆分连通病灶。独立运行与应用托管环境的输出逐体素一致。使用 DICOM 填充值时只在推理副本中以空气替换，原始体素仍用于测量。

胸腹联合测试使用的示例为 `example_ct.nii.gz`，以原始体素和空间方向转换为 DICOM 后导入。[TotalSegmentator 官方参考文件](https://github.com/wasserth/TotalSegmentator/tree/master/tests/reference_files)

## 界面与工作区

- 在 800×600 窗口验证了从启用、运行、三平面定位、确认掩膜、计算到导出 CSV 的操作。侧栏与阅片区各自占用独立空间。
- 在真实肾囊肿掩膜上使用橡皮，确认旧组学报告变为过期。关闭 AI、保存重开、再运行同一任务后，历史轮次仍保留人工复核和修改过的掩膜。
- 重叠掩膜回归覆盖切换轮次、单独隐藏、恢复显示和工作区重开。队列回归覆盖取消、部分失败后只重试失败任务，以及切换 4D 时相时的结果归属。

## 重跑

在开发环境中指定本地 DICOM 文件夹及模型安装目录后运行桌面验收用例。若目录为空，首次分析会下载相应运行环境和权重。

```sh
VOXPLANE_MULTI_CT_DICOM="/path/to/ct-dicom" \
VOXPLANE_MULTI_AI_ROOT="/path/to/ai-tools" \
.venv/bin/python -m pytest -q tests/test_ct_multitask_real_qml.py
```

默认同时选择肺结节和肾囊肿。对 KiTS23 阳性病例设置 `VOXPLANE_MULTI_TASKS=renalCysts` 和 `VOXPLANE_MULTI_REQUIRE_CYSTS=1`。设置 `VOXPLANE_MULTI_RERUN=1` 检查历史轮次，`VOXPLANE_MULTI_EDIT=1` 在标准窗口验证实际擦除掩膜，`VOXPLANE_MULTI_COMPACT=1` 验证 800×600 布局。PyRadiomics 参考用例见 [两例肺部 CT 的数值核对测试](../../tests/test_radiomics_reference_table_qml.py)。
