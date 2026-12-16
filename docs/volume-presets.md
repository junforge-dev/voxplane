# 3D 模板参数与扩展约定

3D 模板由 `volume_presets.py` 汇总，新增 CT 曲线位于 `volume_ct_presets.py`，
类型定义位于 `model/volume_models.py`。运行时使用内置数据，无需安装参考软件或联网。
现有 20 个 CT 可用模板及 3 个 MR 模板；模板只调整强度到颜色、透明度、光照的映射，
不做器官分割，也不会改变原始体素。

## 看到「3D 预览 · 已降采样」时

当某一轴的体素数超过当前显卡支持的 3D 纹理尺寸时，VoxPlane 只沿超限的轴生成显示用预览。
例如，设备上限为 2,048 时，512 × 512 × 3,600 的体数据会显示为 512 × 512 × 2,048。
左下角提示会保留在 3D 截图中。融合时 CT 和 PET 各自保留原有的空间范围和配准关系，
只列出实际缩小的图层。

预览按原坐标线性插值，首末采样点对齐。参与插值的原始体素只要有一个被裁去，
相应预览点就会隐藏。2D、MPR 的数据源、原始测量与编辑掩膜不随预览缩小。
薄层细节、边缘和峰值可能发生变化，查看细微结构或比较强度时请回到源切片。
预览会限制单条射线的采样开销。使用 XRay 从侧面观察细长的预览时，
若射线能穿过的最大长度不足最长边的一半，软件会适当提亮投影，最大增益为 8。
这只影响该预览的最终亮度，切换预设后恢复。显存不足或驱动不支持时，仍可能无法显示 3D。

## 默认显示与调窗

CT 新建 3D 视图（包括 MPR 内的 3D 视图）默认使用 **AAA（骨骼与血管）**，
采用独立于二维切片的 3D 窗和暖色体渲染。MR 保持自动窗和 MR 通用模板；
其他模态保持通用灰度模板。手动选择通用、MIP、XRay 时仍使用序列默认窗。

上下拖动同时平移颜色与透明度曲线；左右拖动同时拉伸或压缩曲线。
这与 [3D Slicer 的体渲染调窗](https://slicer.readthedocs.io/en/latest/user_guide/modules/volumerendering.html)
采用的交互含义一致。CT 按 Slicer 5.12 的公式处理：上移提高阈值，移动量由原始影像
强度范围和视口短边决定；右移围绕透明度曲线完整范围的中点拉伸。因此水平拖动时
有效窗 WL 也可能随之改变。使用拖动起始值及总偏移，不会累加事件误差。
每次拖动的伸缩比例限制为 0.1～10，CT 窗宽下限为 1；MR 保留原有灵敏度和 0.001 下限。
源强度范围按体数据缓存，拖动事件不重复扫描像素。

3D 调窗面板保留 WL/WW 数值输入，说明颜色与透明度同时变化，并隐藏二维切片窗预设和
保存二维窗模板入口。3D 模板在专用模板面板选择。

视角 `VolumeViewState` 与显示 `VolumeDisplayState` 分离。
切换模板或再次点击当前模板恢复该模板默认窗，保留相机姿态；调窗重置恢复当前模板；
模板重置和全部重置恢复模态默认模板（CT 为 AAA），全部重置还恢复相机和裁剪状态。
后端收到只有模板 ID 的显示状态时，优先应用该模板默认窗，再回退到序列默认窗。

## 参数约定

颜色点为 `(t, r, g, b)`，透明度点为 `(t, alpha)`，实际强度为：

```text
HU = WL + WW × (t − 0.5)
```

RGB、alpha 必须在 0～1。位置 t 可超出 0～1：它表示相对于有效调窗区间的位置，
这样可保留 −3024 / 3071 等边界控制点，又不必以整个 HU 范围作为拖动灵敏度。
Slicer 来源模板使用其 `effectiveRange` 确定 WL/WW；默认状态精确恢复原 HU 控制点。

模板分别保存颜色、透明度、混合模式、环境光、漫反射、镜面反射和镜面指数。
透明度单位距离参数为 1，与 Slicer 相同；当前引用的 Slicer 模板梯度透明度均为常数 1，
无需额外梯度函数。

| ID | 分组 / 名称 | 默认 WL / WW | 混合模式 |
| --- | --- | --- | --- |
| general | General / 通用 | 序列默认窗 | composite |
| mip | General / MIP | 序列默认窗 | mip |
| xray | General / XRay | 序列默认窗 | additive |
| aaa | General / AAA（骨骼与血管） | 281.6460 / 276.1800 | composite |
| cardiac | General / 心脏 | 91.3758 / 338.1265 | composite |
| muscle | General / 肌肉 | 132.1645 / 575.1430 | composite |
| red | General / 红色血管 | 375 / 550 | composite |
| bone | CT / 骨骼 | 300 / 1500 | composite |
| lung | CT / 肺 | -400 / 1500 | composite |
| bones | CT / 骨骼（自然色） | 312.4696 / 657.8308 | composite |
| lung2 | CT / 肺 2（密度分色） | -499.5000 / 201 | composite |
| bone-plate | CT / 骨骼与钢板 | 1160 / 2080 | composite |
| fracture | CT / 骨折 | 500 / 800 | composite |
| lumbar | CT / 腰椎 | 540 / 920 | composite |
| hardware | CT / 金属植入物 | 1850 / 2300 | composite |
| lung3 | CT / 肺 3（低密度） | -625 / 650 | composite |
| renals-stomach | CT / 肾脏与胃 | 160 / 480 | composite |
| vessel | CTA / 血管 | 400 / 700 | composite |
| carotid | CTA / 颈动脉 | 356.7605 / 456.2350 | composite |
| vessel-outline | CTA / 血管轮廓 | 400 / 600 | composite |
| mr-general | MR / MR 灰度体绘制 | 自动 MR 窗 | composite |
| mr-bright | MR / MR 高信号 | 自动 MR 窗 | composite |
| mr-mip | MR / MR MIP | 自动 MR 窗 | mip |

General 分组中的 AAA、Red、Cardiac、Muscle 也仅供 CT 使用。
MR 界面只显示其 3 个模板；其他非 CT 模态禁用 HU 模板。

## 来源与边界

- 原有骨骼、血管配色仍参考本机小赛看看 DICOM Viewer 2.6.2 的可读
  `VRBones.clut`、`VRRedVessels.clut`；骨骼、肺窗参考 `WLWW.xml`。
  颜色以索引 0、32、64、96、128、160、192、224、255 取样后线性插值。
- AAA、Cardiac、Muscle、Bones、Lung2 分别取自 3D Slicer 的 CT-AAA、CT-Cardiac、
  CT-Muscle、CT-Bone、CT-Lung；Carotid 使用其 CT-Coronary-Arteries-3 强度映射，
  用作血管显示配置，不代表颈动脉识别或分割。
  [固定版本参数来源](https://github.com/Slicer/Slicer/blob/74c135801f704ade9660d894a928d8b4b93d7a28/Modules/Loadable/VolumeRendering/Resources/presets.xml)，
  完整许可证保存在 `licenses/Slicer.txt`，现有打包流程会携带 licenses 目录。
- Red、Bone Plus Plate、Fracture、Lumbar、Hardware、Lung3、Renals–Stomach、
  Vessel Outline 是本项目编写的独立 HU 曲线；参考截图用于功能分类和视觉比较。
  原有透明度、血管默认窗等也是本项目配置。
- 没有取得小赛看看二进制 `vrConifg.xml` 的完整模板参数，故不声称逐像素复制参考软件。
  未复制其图标、缩略图或二进制资源。模板名字表示显示用途，实际可见组织取决于序列强度，
  例如无金属或高密度结构的序列可能在 Hardware 下接近全空。

## 投影与采样

Composite 使用逐采样点的颜色、透明度及模板光照。
MIP 使用真实最大强度混合，关闭光照；XRay 使用 Additive，并将线性透明度乘以
`min(1, 3 × opacityUnitDistance / diagonal)`，diagonal 是体数据物理对角线。
VTK 已根据射线步长校正透明度，此处不再乘一次步长，避免提高采样密度后 XRay 变暗。
XRay 是灰度射线累加显示，不是包含能谱和散射的 X 光物理模拟。

CT/MR 单体渲染采用与 Slicer 相同的单位体素网格和 actor 患者 LPS 变换，
包含间距、方向和原点；二值裁剪掩膜与体素网格保持一致。物理位置与原始像素值不变。
该表示修正各向异性体数据在 GPU 映射器中的光照差异。PET 保留其物理网格约定。

CT/MR 固定射线步长为最小体素间距的 1/4，图像采样距离为 1，关闭 spacing lock
和交互采样自适应，不默认加入随机抖动；
旋转、平移、缩放及调窗期间与松手后保持相同质量。
视口以 16 ms 定时器合并事件。调窗只更新传递函数和属性，相机变化复用它们；
不会重新读取 DICOM、重建体数据或替换原始像素数组。

## 验证

自动回归覆盖 HU 锚点、曲线同步变换（含窗外点）、透明空气、模态限制、CT 默认显示、
序列窗独立性、后台默认窗回退、模板/相机重置和全部模板的可滚动选择。
`tests/manual/smoke_3d.py` 使用含肺、软组织、骨骼、金属和床板的合成数据，
验证全部 20 个 CT 模板的实际 GPU 输出，以及交互质量、调窗、旋转、裁剪和 Tab 生命周期。

单个真实 CT 序列可本地检查：

```sh
PYTHONPATH=src python tests/manual/render_ct_presets.py DICOM_DIR build/validation/ct-presets
```

该脚本导出每个模板的体绘制 PNG 和不含患者标识的渲染统计；输出图包含影像内容，
保持在本地忽略的 build 目录。详见 [P113 验证记录](validation/volume-3d-20260915/README.md)。

最新的 [Slicer 5.12.4 同数据对照](validation/slicer-3d-comparison-20260916/README.md)
包含五组模板、四方向调窗、固定相机的像素差和本次渲染修正。
