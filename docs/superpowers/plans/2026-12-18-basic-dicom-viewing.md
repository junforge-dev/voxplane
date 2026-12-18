# VoxPlane 基础 DICOM 阅片 Implementation Plan

> **For agentic workers** — REQUIRED SUB-SKILL · Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal**　让用户从同一入口打开投影片、照片、截图、超声和造影片段，能确认自己看到、标注和导出的是哪张图。

**Architecture**　Isotome 提供对象、像素、帧身份、标定和时间事实。VoxPlane 决定哪些操作可用、如何呈现、缓存和保存。先打通单帧，随后复用同一条二维显示链加入普通多帧。DicomVision 可单独选择接入时间。

**Tech Stack**　Python `>=3.11,<3.15`、pydicom 3.0.2、NumPy、PySide6 / QML、uv、pytest。

**Spec**　[范围、复现实测和准入条件](../../modality-roadmap.md) · [22 个样本的验证表](../../validation/basic-viewing-baseline-20261218.csv) · [当前能力](../../image-support.md) · [已有像素编码器](../../compressed-dicom.md)

## Global Constraints

- 新能力按 SOP、用途、像素、传输语法和帧结构逐项开放。CT、增强 CT/MR、MR、PT 和已有文档对象继续走各自的规则。保持原文件、UID、源帧、单位和旧工作区语义。
- 本轮只增加 DICOM 浏览。无独立影像文件导入、视频解码依赖、AI 模型或科室首页。保留已有快捷键、工作区、PACS 入口和三种界面语言。
- 代码路径以两个仓库为准。`K/` 表示 Isotome 的 `packages/isotome-core/src/isotome_core/`，`V/` 表示 VoxPlane 的 `src/voxplane/`，`C/` 表示 `V/ui/controller/`，`Q/` 表示 `V/qml/sections/`。新接口均为建议，复用现有记录类型。
- 内核用例放 Isotome 的 `tests/`，界面与导出用例放 VoxPlane 的 `tests/`。每项在对应仓库运行表内命令，先验证新断言捕获缺口，再修改并重跑。已有行为先做保留性测试，不人为制造失败。
- 本地集成先用临时环境加载待测内核，核对实际导入路径。依赖提交可由其他人获取后，才一并更新 VoxPlane 的 `pyproject.toml` 中三处 Isotome 引用和 `uv.lock`。保持单一提交来源，不覆盖工作区其他改动。

## Review Focus

| 易遗漏情况 | 预期 | 责任项 |
| --- | --- | --- |
| 截图的 Modality 是 CT，或供处理 DX 被误当作成片 | 保留对象身份，限制工具或只读标签 | 1 |
| 灰阶反转两次、像素长宽比被忽略、把探测器间距当患者距离 | 正确显示、标明尺度来源、必要时禁用毫米 | 2 |
| 画面已隐藏姓名，像素中仍有烧录文字 | 导出前提示，不声称完成像素脱敏 | 3 |
| 多帧像素重复，或同序列有两段从第 1 帧开始的影像 | 分开定位、保留重复帧，重开标注不串段 | 4、5 |
| 帧增量异常、播放时切页、减影操作缺失 | 不假造采集时间，不覆盖新图，明确未减影 | 5、6 |

---

## 2.15 · 先完成静态阅片

### Task 1 · 确认身份与可用工具

**文件**　新建 `K/image_facts.py`、`V/application/view_capabilities.py`。修改 `K/model/ui_models.py`、`K/dicom_scanner.py`、`V/application/series_catalog.py`、`C/panel_controller.py`、`C/workspace_controller.py`、`C/tab/tool_controller.py`、`V/core/compare.py`。

**接口**　`image_facts(ds: Dataset) -> ImageFacts` 只读取头部，保留 SOP、用途、类别、标定、帧布局和冲突原因。将可选事实附在 `DicomInstanceMeta` 的末尾。桌面端 `view_capabilities(series: DicomSeriesRecord) -> ViewCapabilities` 返回允许的视图、工具、禁止原因及每帧尺度策略，不从单个 `supports_ct_analysis` 推断模态。

- [x] 内核新建 `tests/test_image_facts.py`。以 pydicom UID 常量覆盖 CR、DX Presentation、DX Processing、SC 标成 CT、ES 照片与内镜视频。断言 SC 保留原始 CT 字段且分类为 SC，处理片与用途冲突各有原因，视频不能走普通多帧。
- [x] 应用新建 `tests/test_view_capabilities.py`。同一对象分别从双击、拖放、快捷键、恢复、对比进入，检查图像和标签页结果一致。禁用不适用的重建、CT 水模、MTF、FWHM、HU/SUV、体分割及分析导出。保留合法 CT、MR、PT 原路径与原有错误页。
- [x] 分别运行 `uv run --locked --group dev pytest -q tests/test_image_facts.py` 和 `uv run --locked --group dev pytest -q tests/test_view_capabilities.py tests/test_open_view_shortcuts.py`。首轮应暴露分类缺失或错误入口。
- [x] 在扫描时采集事实，在应用创建视图和恢复工具选择时复用同一份判定。遇到同序列混合对象，逐对象保留差异，序列级操作只开放安全交集。不可读像素保留标签及原因。
- [x] 重跑上述命令。确认前后端均阻止不适用操作后，两个仓库分别提交对象识别和入口限制。

### Task 2 · 投影片灰阶、几何与独立对照

**文件**　修改 `K/image_facts.py`、`K/dicom_loader.py`、`C/viewport/image_2d/image_2d_viewport_controller.py`、`C/viewport/controller/cursor_controller.py`、`C/tab/compare_tab_controller.py`、`V/qt_export/export_images.py`。

**接口**　`ImageFacts` 分开记录 `pixel_aspect`（行高比列宽）、`spacing_basis` 和标定说明。保留原始 `pixel_spacing`。应用的 `physical_spacing(instance: DicomInstanceMeta) -> PixelSpacing | None` 供标尺、测量、报告与导出共同使用。单独的显示比例不生成物理间距。

- [x] 新建内核 `tests/test_projection_display.py` 和应用 `tests/test_projection_review.py`。用已知 12 位黑白端点、MONOCHROME1/2、Presentation LUT Shape、正负强度关系、VOI LUT 和 padding 覆盖反白与窗。像素纵横比 2∶1 时，原始 20 行 × 40 列矩形应显示为正方形，旋转 90° 后仍保持比例。
- [x] 仅提供 Imager Pixel Spacing、仅有比例、校准不明时，不显示患者毫米值。有效标定样例按行 0.4、列 0.2 mm，横向间隔 10 像素应为 2 mm，纵向为 4 mm。侧别缺失时不推断。两张正侧位片独立调窗，单侧旋转不改变另一侧。
- [x] 内核运行 `uv run --locked --group dev pytest -q tests/test_projection_display.py`，应用运行 `uv run --locked --group dev pytest -q tests/test_projection_review.py tests/test_compare_2d.py tests/test_spatial_missing_calibration.py`，记录偏差。
- [x] 复用现有窗口和 LUT 路径，只应用一次亮暗变换。将显示比例用于画布、坐标逆变换与参考图，原始像素导出保留矩阵。载入含既有测量的旧工作区时保留历史值和来源，标定存疑时不据此产生新报告。
- [x] 重跑并核对原图与 PNG 的黑白端点、比例和标记。通过后按仓库提交投影片显示与测量限制。

### Task 3 · 照片、截图和静态超声

**文件**　修改 `K/color_image.py`、`V/application/view_capabilities.py`、`V/ui/workers/dicom_render_worker.py`、`V/qt_export/series_thumbnail.py`、`V/qt_export/export_images.py`、`C/export_controller.py`、`C/series_export_controller.py`、`Q/right/panels/ExportPanel.qml`。若现有颜色转换通过测试则不改动。

**接口**　沿用 `DicomLoader.read_frame`、`color_pixels` 和 `frame_image`。展示 `ImageFacts` 中的二次采集、图像用途、已知或未知烧录状态。2.15 接入 ES、XC、单帧 SC。2.16 A 以同一测试集单独开放静态 US。

- [x] 新建应用 `tests/test_photo_review.py`。合成红绿蓝色条、调色板、灰度 SC、标 CT 的 SC，以及带合成文字的图。缩略图、平铺、2D、当前图导出、切回原页签都核对颜色和帧归属。测试含局部区域标定的 US 不显示全图毫米。
- [x] 运行 `uv run --locked --group dev pytest -q tests/test_photo_review.py tests/test_color_dicom.py tests/test_export.py`。先记录截图对象误选工具、导出提示或颜色差异。
- [x] 按实例保留源颜色与原始文字，YBR 只转换一次。灰度 SC 允许显示调窗，屏蔽定量推断。核对匿名导出对 Burned In Annotation 为 YES、NO、缺失的处理，不放宽已有拒绝条件。不同导出入口不可绕过隐私提示。
- [x] 重跑并用样本 `examples_palette.dcm`、`examples_jpeg2k.dcm`、`examples_rgb_color.dcm`、`ExplVR_BigEnd.dcm` 在本地对照。通过后将照片与静态 US 分开提交和验收。

## 2.16 · 逐帧读取与超声播放

### Task 4 · 修通普通灰度多帧

**文件**　修改 `K/dicom_scanner.py`、`K/dicom_loader.py`、`K/source_identity.py`、`K/model/ui_models.py`、`V/application/series_catalog.py`、`V/ui/workers/dicom_render_worker.py`、`V/core/series_export.py`。沿用 `K/pixel_codecs.py` 的按索引解码。

**接口**　`_read_frames(path)` 为已验证的普通多帧对象登记零基 `frame_index`，沿用 `DicomInstanceMeta.frame_identity`。同一文件的帧共用不可变元数据。保持 `DicomLoader.read_frame(instance_path, frame_index=None, *, expected_instance=None)` 签名和返回类型。

- [x] 内核新建 `tests/test_ordinary_multiframe.py`。构造 3 帧 64 × 128 的 US、XA、RF、灰度 SC，预期帧首值为 0、55、110，按索引 0 → 2 → 1 → 0 读。先用已知数组和 pydicom 独立检查，再检查扫描和加载。

```python
assert [i.frame_index for i in series.instances] == [0, 1, 2]
for n in (0, 2, 1, 0):
    item = series.instances[n]
    _, pixels = loader.read_frame(item.path, n, expected_instance=item)
    assert pixels.shape == (64, 128)
    np.testing.assert_array_equal(pixels, expected[n])
```

- [x] 运行 `uv run --locked --group dev pytest -q tests/test_ordinary_multiframe.py`。基线观察为扫描只登记一项，显式索引仍返回三维数组。加入 8/16 位灰度、压缩帧、现有彩色 US、同图异帧、截断、越界、帧数非法或异常大、源文件被替换等用例。
- [x] 仅对选定对象校验帧数和像素布局，按需调用 `decode_pixels(path, header=header, index=n)` 后做单帧 rescale。无效索引拒绝，禁止失效后静默返回首帧。沿用现有缓存容量、原始来源校验和取消逻辑。禁止按像素去重，避免声明帧数异常时无界展开。增加无全片解码的调用断言。
- [x] 应用新建 `tests/test_multiframe_review.py`。断言现有渲染请求、缩略图、标注恢复、单帧 PNG 与整段 PNG 都指向原帧。原 DICOM 复制按文件一次，选帧导出不得暗示仅复制了选帧的 DICOM。测试不同文件同一序列、追加、重复导入、跨文件重开。
- [x] 运行 `uv run --locked --group dev pytest -q tests/test_multiframe_review.py tests/test_series_export.py tests/test_color_dicom.py`。先确认缺口，再把列表中的文件、片段、帧数分开计算。UI 采用一基帧号。原帧号与自定义显示顺序分开保存。
- [x] 重跑两套测试，另跑应用 `tests/test_enhanced_ct.py`、`tests/test_enhanced_mr.py`、`tests/test_four_d.py`。XA/RF 先只在内核验证。按仓库提交，不提前宣传。

### Task 5 · 超声和多帧 SC 播放

**文件**　新建 `K/cine_timing.py`。修改 `K/dicom_scanner.py`、`K/model/ui_models.py`、`C/tab/tab_controller.py`、`Q/right/panels/PlaybackPanel.qml`、`Q/right/panels/ScrollToolPanel.qml`、`C/workspace_controller.py`、`V/ui/workspace_snapshot.py`、`V/core/workspace_document.py`。

**接口**　`cine_timing(ds: Dataset, count: int) -> CineTiming` 返回可选的帧相对时间、建议显示速度和异常原因。原始时间按片段保存一份，不能复制到每一帧。播放状态只在 VoxPlane 中保存。沿用现有播放、暂停、翻帧和跳转控件。

- [x] 内核新建 `tests/test_cine_timing.py`。指针指向 Frame Time 且间隔 40 ms 时，四帧相对时间为 0、40、80、120 ms。指向 Frame Time Vector 且增量为 0、25、60、15 ms 时，结果为 0、25、85、100 ms。无指针、负数、非有限值、向量长度不符或首项非零时，返回无可靠时间，不伪造采集帧率。
- [x] 执行 `uv run --locked --group dev pytest -q tests/test_cine_timing.py`。缺少该接口时先建立失败用例。按指针取值并验证，独立保留建议显示速度。总时长和跨周期首尾间隔未知时不臆测。
- [x] 应用新建 `tests/test_cine_review.py`。用可控时钟检查正常速度、手动速度、慢解码、来回拖动、切页、窗口关闭、最后一帧和同系列第二段。按下暂停后，编号、屏幕像素、标注和导出必须属于同一已显示帧。
- [x] 执行 `uv run --locked --group dev pytest -q tests/test_cine_review.py tests/test_slice_playback.py tests/test_playback_combinations.py`。现有固定 FPS 无法复现变间隔。按片段时间安排下一帧，解码跟不上时等待已提交画面并显示实际速度，丢弃迟到请求。没有有效时间时切换到明确标记的手动速度，默认不跨片段播放。
- [x] 重跑两套测试，验证 `examples_ybr_color.dcm` 的全部 30 帧和倒序跳转。另测两个不同帧率的片段，重开后回到保存的片段和帧，保持暂停。分开提交时序读取和播放交互。

## 2.17 · 造影与透视

### Task 6 · 经典 XA/RF 原始帧

**文件**　修改 `K/image_facts.py`、`V/application/view_capabilities.py`、`C/panel_controller.py`、`C/viewport/controller/overlay_presenter.py`、`Q/center/viewportArea/Overlay.qml`、`C/series_export_controller.py`。

**接口**　`ImageFacts` 增加 `has_mask_operation` 和派生标记。复用任务 4 的帧身份与任务 5 的时序，一个多帧实例默认作为一个片段。未知采集关系不自动合并。

- [x] 扩充内核 `tests/test_image_facts.py`，新建应用 `tests/test_projection_cine.py`。同序列放入不同帧数、速度、方向的两个片段。覆盖单帧、灰度多帧、带掩模指令、已派生影像、增强对象和视频传输语法。
- [x] 运行 `uv run --locked --group dev pytest -q tests/test_image_facts.py` 及 `uv run --locked --group dev pytest -q tests/test_projection_cine.py tests/test_cine_review.py`。先验证当前能力矩阵不能满足新片段选择和减影提示要求。
- [x] 只对已核对的经典 XA/RF 放开逐帧浏览。显示片段、原帧号和可信的方向信息。带掩模指令时查看器和导出预览均标明尚未执行减影。无法判定时给出原因和标签入口，增强对象保留独立处理空间。
- [x] 重跑测试，检查任一片段损坏时仍可查看其他片段。核对受支持的导出路径不生成软件未计算过的减影结果或毫米值。按仓库提交。

## 逐批验收

### Task 7 · 把结果写回支持表

**文件**　沿用 `tests/run_isolated.py`、`tests/manual/benchmark_study.py`。新增 `tests/manual/benchmark_basic_images.py` 和 `docs/validation/basic-images-<里程碑>.md`。同步 `V/qml/assets/languages/{zh-CN,en-US,pt-BR}.json`、`V/qml/assets/help/manual.json`、`docs/image-support.md`、`README.md` 和 `README.en.md`，按现有流程生成站点预览。

**接口**　建议新基准命令接收 `output.json --group projection|photo|us|xa --repeats 6`，自动生成[规格表](../../modality-roadmap.md)定义的合成输入。每次记录输入大小、预定视图、确认帧号、交帧耗时、跳帧延迟、实测 FPS、峰值 RSS 和平台，未测项留空。不要保存真实源路径或识别信息。

- [x] 各批分别验证一组预期通过、一组预期限用、一组损坏输入。混入同一 ZIP，检查已有序列仍可用。通过本机 PACS 测试端取回同一组并对照实际收到的传输语法。导入取消、重试、关闭和重复打开后不能重复实例、残留临时影像或崩溃。
- [x] 按[精确操作指南](../../automation-ui.md)同时核对可见画面和状态。macOS 仅给独立测试进程传 `VOXPLANE_TEST_SCREEN=T27qs-20`，未连接时使用主屏。每一批都复测紧凑布局、三种语言、旧工作区重新关联、源文件被替换、快速反向翻帧与跨页签迟到帧。
- [x] 在 VoxPlane 使用开发和构建依赖运行下列本地回归，并带上本批新增的测试文件。站点测试会重新编码动画，单文件超时设置为 900 秒。涉及桌面图形的用例另在 Apple 芯片 Mac 和 Windows x64 真实环境复核。命令示例使用 macOS shell。

```sh
VOXPLANE_TEST_SCREEN=T27qs-20 QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software \
  uv run --locked --group dev --group build python tests/run_isolated.py --timeout 900 --fail-on-skip \
  tests/test_color_dicom.py tests/test_dicom_scanner.py tests/test_slice_playback.py \
  tests/test_enhanced_ct.py tests/test_enhanced_mr.py tests/test_pet_fusion.py \
  tests/test_four_d.py tests/test_workspace_integrity.py tests/test_series_export.py \
  tests/test_manual.py tests/test_manual_site.py --output build/basic-view-regression
```

- [x] 先在原版本采样，再同机对照候选版本。新输入若原版无法显示，写明失败原因，禁止用错误页耗时作首图基线。沿用[性能记录](../../performance.md)的首图定义。对无损像素、时间、长度和帧号用已知真值及独立读取复核，不能只拿另一款共用 Isotome 的产品作标准。
- [x] 将样本来源、对象、编码、位深、帧数、支持操作、平台、实测值和已知限制逐行填入[验证记录](../../validation/basic-images-20261218.md)。按[产品验收条件](../../modality-roadmap.md)审核证据，补丁集内独立提交文档。准备打包或正式发布时另按[发布检查表](../../release-checklist.md)执行。
