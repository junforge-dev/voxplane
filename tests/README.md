# 测试与验证

`test_*.py` 为 pytest 回归用例，`qml/` 为测试使用的 QML 场景。`manual/test_*.py` 同样会被普通 pytest 和隔离 runner 递归收集，外部样本、原生桌面及 PACS 环境不满足时按用例条件跳过；目录名本身不会排除收集。`manual/` 内其他桌面检查、性能基准和 PACS 工具脚本需显式执行。所有命令均从项目根目录执行。

```sh
QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software \
  uv run --group dev python tests/run_isolated.py --timeout 300
```

## 桌面与性能检查

以下命令需要桌面会话；3D 检查还需要原生 OpenGL。使用合成数据，截图和基准输出放在临时目录。

```sh
uv run python tests/manual/smoke_3d.py /tmp/volume.png
# 可选：单个本地 CT 序列/时相的所有模板截图
uv run python tests/manual/render_ct_presets.py DICOM_DIR build/validation/ct-presets
uv run python tests/manual/smoke_pet_3d.py /tmp/pet-3d
uv run python tests/manual/smoke_water_qa.py /tmp/water-qa.png
uv run python tests/manual/benchmark_pet_locator.py /tmp/pet-locator.json
```

PET 基准使用接近实际规模的体积，需要足够内存。各项验收范围见 [三维编辑](../docs/volume-editing.md)、[PET 验证](../docs/validation/pet-fusion-workflow/README.md)和[水模 QA](../docs/water-qa.md)。

Windows 构建完成后，`manual/verify_windows_icons.py --icon <ICO> <EXE...>` 逐帧检查 PE 图标资源与品牌 ICO 一致，需要 build 依赖组；Windows 自动打包工作流会执行此检查。

### 公开 XA 逐帧复查

将 [GDCMData 中的 12 帧 XA](https://sourceforge.net/p/gdcm/gdcmdata/ci/9b38ac7a8baee4e943505ab3c56fb7d19d54754f/tree/XA-MONO2-8-12x-catheter.dcm) 原文件路径传给 `VOXPLANE_XA_SAMPLE`。测试不会联网，也不把样本放进仓库。

```sh
VOXPLANE_XA_SAMPLE=/path/to/XA-MONO2-8-12x-catheter.dcm \
  QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software VOXPLANE_TEST_SCREEN=T27qs-20 \
  uv run --locked --group dev python -m pytest tests/manual/test_public_xa.py -q
```

该样本是无损 JPEG、8 位灰度、512 × 512、33 ms 帧间隔。文件和解码后按帧顺序拼接的字节各有独立的 SHA-256。后者由 3D Slicer 的 GDCM 与 DCMTK 解码结果交叉核对。测试检查乱序寻帧的全部像素、可见角标与中心灰度、逐帧播放顺序及末帧 PNG。旧式 UID 可能引起 pydicom 警告。此例仅验证这份公开测试文件。

### 公开 XC 摄影图复查

从 [ISIC 2020 挑战数据页](https://challenge.isic-archive.com/data/) 的 Test Data 一栏选 DICOM Corrected。遵守页面所列的 CC BY-NC 条件。把包含 [8 个测试文件](manual/test_public_xc.py) 的解压目录传给 `VOXPLANE_XC_SAMPLE_DIR`。脚本只读取指定文件并核对摘要，不下载或提交影像。

```sh
VOXPLANE_XC_SAMPLE_DIR=/path/to/test \
  QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software VOXPLANE_TEST_SCREEN=T27qs-20 \
  uv run --locked --group dev python -m pytest tests/manual/test_public_xc.py -q
```

样本是 ISIC 整理的 VL Photographic Image Storage，尺寸从 1,872 × 1,053 到 6,000 × 4,000，声明 YBR_FULL_422，使用 JPEG Baseline。以 Pillow 解码同一条内嵌 JPEG，逐像素核对 2D 显示缓冲和 PNG，检查窗口中心取色、缩略图及工具限制。对比只涵盖这些数据集对象，不推断有损编码前的颜色或其他相机的原生 DICOM 兼容性。

### 公开内镜照片的 ES 封装复查

从 [HyperKvasir](https://datasets.simula.no/hyper-kvasir/) 的标注照片中，找到 `labeled-images/lower-gi-tract/quality-of-mucosal-views/bbps-2-3`。来源和使用条件见 [Borgli 等，2020](https://doi.org/10.1038/s41597-020-00622-y)。只需[脚本列出的八张原始 JPEG](manual/test_public_es.py)，无需下载视频。

```sh
VOXPLANE_ES_JPEG_DIR=/path/to/bbps-2-3 \
  QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software VOXPLANE_TEST_SCREEN=T27qs-20 \
  uv run --locked --group dev python -m pytest tests/manual/test_public_es.py -q
```

脚本核对源文件摘要，保持 JPEG 码流，临时构造单帧 ES。逐像素核对显示缓冲及 PNG，另查可见中心、缩略图和工具限制。参考值用原始 YCbCr 样本独立计算。Pillow 和 DCMTK 的两处绿色分量在半整数舍入边界与参考值相差 1，测试分别限定坐标和差值。此检查覆盖照片内容和封装路径，设备直接导出的元数据与颜色配置仍需单独验证。

### 本地 CT 阅片速度

`manual/benchmark_reader.py` 在 `wheel_timings` 中分开保存第一轮 16 次和预热后 48 次的输入到交帧时间。首个输入见 `wheel_first_ms`。P95、`wheel_max_ms` 和 `wheel_over_250`（超过 250 ms 的次数）均按后 48 次计算。

[测试条件、逐次数据和完整复测命令](../docs/performance.md)覆盖单文件、同一批 DICOM 的文件夹与 ZIP、六种传输语法和切换视图。以下命令可用少量样本检查本机是否能完成测量，请使用新的输出路径。

```sh
VOXPLANE_TEST_SCREEN=T27qs-20 uv run --locked --group dev python tests/manual/benchmark_study.py build/ct-smoke.json --slices 100 --repeats 2 --routes 2d-mpr-3d 2d-3d-mpr mpr 3d
VOXPLANE_TEST_SCREEN=T27qs-20 uv run --locked --group dev python tests/manual/benchmark_individual.py build/single-smoke.json --repeats 2
```

三个脚本都会列出输入大小、计时中位数和进程常驻内存的采样峰值。首个视图的时间包含导入，括号内为最短和最长时间。箭头后只计算切换视图的用时。若设备只能显示降采样的 3D 预览，摘要还会列出实际渲染网格。JSON 中的 `prepare_ms` 包含输入枚举和 ZIP 解压，`catalogue_ms` 包含准备完成后到扫描结束的时间。这两项均已计入首图用时。

找不到指定显示器时使用主屏。运行时请保持测试窗口可见，不向其发送其他输入。脚本会检查打开的视图、图像像素和 MPR 的实际覆盖范围。首轮系统缓存、硬件和压缩编码都会影响用时，避免把单机数据作为跨平台的通过阈值。

## PACS 联调

入口为 `uv run python tests/manual/pacs_lab.py --help`。工具仍使用 `docker/pacs/` 下的 Compose、配置和产物目录，迁移不改变已有实验环境。启动服务及选择性运行端到端用例的步骤见 [PACS 联调说明](../docs/pacs-lab.md)。

## 专项分析与产物

一次性分析脚本与报告放在对应的 `docs/validation/<主题>/` 目录，额外科研依赖和原始数据要求由该报告说明，不加入应用运行依赖。例如本地 `spiral-mtf-slice11/` 中的 MTF 分析脚本与报告配套使用。

新增 pytest 用例放在本目录；新增手动验收工具放在 `manual/`；生成的临时图片、日志和缓存不放进 `scripts/`。`scripts/` 仅维护打包入口。

完整回归推荐使用隔离 runner，避免不同测试模块共享 Qt 全局对象；Windows 发布和安装包工作流统一使用 `uv run --group dev python tests/run_isolated.py`，逐文件启动独立 pytest 进程，保留全部用例。每个文件的输出、JUnit XML 与汇总写入 `build/test-results/`，失败或超时阻止打包；Actions 同时归档这些诊断资料。可传入测试文件路径执行局部复查；单个文件也可直接用 pytest。退出成功但缺失、空白或失败的 JUnit 记录也视为失败。

对明确要求全部执行的原生子集，添加 `--fail-on-skip`，任何跳过都会令该阶段失败并保留日志。默认仍允许环境相关的可选跳过；不要给包含其他平台用例、外部数据或可选系统权限的混合全集启用此选项。Windows 的更新 helper 包含 macOS 专属用例，导入 UI 包含可选目录符号链接能力，分别保留其跳过规则；必需的原生导入窗口、窗口控件、弹窗快捷键、PDF、工作区、QA 和 D3D 阶段单独禁止跳过。offscreen 全绿不代表原生字体、GPU 或外部联调已经完成。

Enhanced CT 多帧的公开原始样本、复跑命令与验收边界见 [Enhanced CT 测试数据](../docs/enhanced-ct-test-data.md)。合成用例为 `test_enhanced_ct.py`，外部样本与原生界面用例为 `manual/test_enhanced_ct_samples.py`。

显示映射回归：`tests/test_display_mapping.py` 覆盖数值／显示分离、源色还原、无效范围、实时预览、工作区状态与 QML；`tests/manual/test_display_mapping_samples.py` 使用文稿影像验证灌注、PET/CT 与 4D。详见 [显示映射](../docs/display-mapping.md)。

## 网站与旧工作区验收

网站部署前运行 `tests/test_manual_site.py`、`tests/test_manual_tasks_site.py` 和 `tests/browser/` 的浏览器检查。浏览器测试使用已生成的目录，覆盖中英文四种宽度及搜索/演示；依赖由 `tests/browser/package.json` 固定，截图和 JSON 报告作为 Actions 产物保留。

Windows 真实包迁移使用 `manual/verify_windows_package_updates.py --baseline tests/fixtures/upgrades/windows-baseline-v2.5.0.json`，仅允许一次性的 GitHub-hosted Windows runner。它固定旧包哈希并使用旧版本保存的合成非空工作区；候选包的 `--verify-workspace` 诊断检查真实恢复结果。该诊断不替代原生界面和旧客户端更新按钮操作；详细来源与边界见 fixture 的 `provenance.json`。
