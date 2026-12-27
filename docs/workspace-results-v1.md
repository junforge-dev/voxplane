# 工作区科研 CSV 字段字典

在页签栏打开 **结果**，筛选并勾选已完成对象，再选择 **科研 CSV**。文件使用 UTF-8 BOM，每个对象一行，首行是固定英文列名。数值按可往返读取的精度写出，不受界面小数位设置影响。空白表示未记录、不适用或不能安全输出，不应按 0 处理。原来的「导出 → 测量 CSV」仍使用其原有列名和显示精度。

| 字段 | 含义 |
| --- | --- |
| `schema` | 固定为 `voxplane.results.v1` |
| `study`、`series` | 当前结果列表中的检查和序列代号，仅用于本次分组 |
| `result_id` | 稳定对象标识，可在本地结果详情查找。复制产生新标识，改名、修改和重开保留标识 |
| `revision` | 对象内容与来源的 SHA-256 修订摘要。修改几何、数值、名称或复核结论可能改变修订 |
| `type` | length、curve、angle、rect、ellipse、freehand、voi、segmentation、radiomics、nodules 或 renalCysts |
| `view`、`slice`、`frame`、`phase` | 视图类型及可判定的切片、多帧图像帧号、时相序号。序号从 1 开始 |
| `algorithm`、`version` | 计算软件或分析模型系列，以及可用的版本号。历史记录可能没有版本 |
| `region_id`、`mask_revision` | 区域自身或相关分割的标识，以及区域几何、单位、阈值、二值掩膜等的修订摘要 |
| `review` | 已接受的 AI 候选为 accepted。未决、排除或过期结果不参与本表 |
| `length_mm`、`angle_deg`、`width_mm`、`height_mm`、`area_mm2`、`perimeter_mm` | 长度、角度、宽高、面积及周长，单位见列名 |
| `volume_cm3`、`pixel_count` | 原始网格计数体积（cm³）及 ROI 像素数或区域体素数 |
| `mean`、`std`、`minimum`、`maximum`、`threshold`、`unit` | 灰度均值、标准差、最小值、最大值、实际阈值及这些数值的单位。为保护隐私，无法确认的单位名称写作 `UNIT_WITHHELD`，数值保留原始量纲。两行出现相同的隐藏标记并不代表单位相同 |
| `score`、`estimate_ml` | 模型候选评分或原始体积估算（ml）。修改后的分割体积另见对应分割行 |
| `original_shape_*` | PyRadiomics 的 VoxelVolume、MeshVolume（mm³）、SurfaceArea（mm²）、Sphericity（无量纲） |
| `original_firstorder_*` | Minimum、10Percentile、Mean、Median、90Percentile、Maximum（HU）、Variance（HU²）、Entropy（bit） |
| `original_glcm_*` | Contrast（bin²）、JointEnergy（无量纲） |

本表不包含姓名、患者 ID、原始 UID、自由标注、凭据、路径及影像。结果代号允许本地回查，仍需按研究数据管理。需要 DICOM 引用或结构化报告时，请使用单独的 SEG / SR 导出并核对患者和来源。组学使用保存时的原始网格与 25 HU 分箱方案，体素计数体积与网格表面体积的边界定义不同。
