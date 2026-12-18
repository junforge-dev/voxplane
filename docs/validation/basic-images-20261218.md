# VoxPlane 2.15–2.17 基础阅片验证

2026-12-18 · 开发分支 · [按对象查看功能](../image-support.md) · [原始问题与验收目标](../modality-roadmap.md)

本轮考察从 DICOM 原文件到屏幕、标注、工作区和导出文件的对应关系。仅登记实测过的组合。没有完成全机型适配、临床评价或签名安装包验收。

## 与 2.14.0 的区别

- **2.15**　CR 和供显示 DX 可以区分侧别、视位和标定来源。静态 ES、XC 与 SC 在 2D 保留颜色和对象类型。SC 即使含 CT 和 HU 标签，也不能作为 CT 分析或历史 HU 报告的来源。
- **2.16**　修复普通灰度多帧只登记一项、读取任意帧却解码出整个三维数组的问题。US 和多帧 SC 按物理源文件分段。逐帧读取和时间轴独立，像素重复时仍保留原帧号。
- **2.17**　经典 XA、RF 按片段查看原文件帧。保留设备派生标记和减影指令，VoxPlane 没有执行减影。方向和设备角度的来源不同，信息缺失时留空。

## 像素与帧号

[基线 CSV](basic-viewing-baseline-20261218.csv) 记录每份输入的 SOP Class UID、编码、位深、矩阵、声明帧数与开发前行为。M01–M17 根据表中配置生成，不依赖设备或私有文件。[回放测试](../../tests/test_basic_baseline.py) 逐像素比较 2D 输出、原始梯度或色块与 PNG。M18–M22 来自 pydicom 3.0.2 自带测试数据。

| 样本 | 实测情况 | 判定 |
| --- | --- | --- |
| M01 | 8 位 MONOCHROME1 CR | 灰阶只反转一次，PNG 相同 |
| M02 | 8 位 MONOCHROME2 DX 供显示 | 原始灰阶与导出匹配 |
| M03 | 供处理 DX | 阻止显示及预览，标签可查 |
| M04 | IO 口内片 | 仅确认现有通用路径返回图像，未验证专用工具和标定 |
| M05、M06 | RGB 内镜静态图及照片 | 原始色块、2D 和 PNG 一致 |
| M07–M09 | 单帧灰度或 RGB 截图，含标为 CT 的截图 | 保留 SC 身份，灰阶或 RGB 一致 |
| M10、M11 | 灰度和 RGB 静态 US | 保留亮度或颜色，局部标定不生成全图毫米标尺 |
| M12、M14–M16 | US、XA、RF、SC 灰度多帧 | 每份登记 3 帧，按 1→3→2→1 逐像素复核，PNG 为 3 张 |
| M13、M17 | US、SC 真彩多帧 | 同一跳转序列，逐帧颜色与 PNG 一致 |
| M18、M19 | US RGB 显式小端、大端 | 与字节的分量和排列顺序一致 |
| M20 | 8 位索引 US 调色板 | 独立展开 16 位查找表并换算 8 位 RGB，一致 |
| M21 | US JPEG 2000 无损 YBR_RCT | 与 Pillow 独立解码结果一致 |
| M22 | 30 帧 US JPEG Baseline YBR_FULL_422 | 原序、倒序、跳转对照 Pillow 均一致，仅 28 种画面，保留全部 30 帧 |

**独立读取**　用本机 3D Slicer 5.12 的 PythonSlicer 分别调用原生 GDCM 和 DCMTK 读取器。US 和灰度 SC 各 8、16 位，XA 和 RF 各 8、12 位。每种深度各有显式小端和 RLE 无损两份，每份 3 × 64 × 128。16 个文件、48 帧、每条路径 393,216 个样本。Isotome 按 3→1→2 读取后复原顺序。三条路径均与独立生成函数逐点一致。该检查只涉及像素矩阵和顺序，不用 Slicer 推断投影片的空间方向、读片窗或采集时间。

**奇数尺寸和位深**　[44 个合成组合](../../tests/test_basic_baseline.py)各有 7 帧、47 行、65 列，包含像素完全相同的连续两帧。对照 US 8/16 位、XA 与 RF 12 位、SC 8/16 位及有符号 12 位兼容输入。每种均测试原生显式小端、隐式小端、显式大端、RLE、无损 JPEG-LS 和无损 JPEG 2000。大端 8 位另测 OB 与 OW 的跨帧拼字。原生 12 位的未使用高位写随机值。逐帧比对构造整数、原帧号、2D 亮度与导出顺序，允许线性窗取整相差 1 级，PNG 与渲染值要求完全相同。

本机用 pydicom 默认插件生成奇数尺寸测试文件时，GDCM 3.2.1 的 **RLE 编码** 进程异常退出。这组测试和 Slicer 交叉检查显式使用 pydicom 编码。产品的 RLE 读取固定使用 pydicom，保留源 DICOM 时也不需要重新编码。

**可见光静态图**　[颜色测试](../../tests/test_photo_review.py)使用 96 × 64、每通道 8 位的色块和字母。另用 Slicer 随附的 DCMTK `img2dcm -vlp` 从 BMP 和三份 JPEG Baseline 生成 XC，核对 RGB 和 4∶4∶4、4∶2∶2、4∶2∶0 采样，再以相同像素构造 ES。4∶2∶0 是编码器发出警告的兼容样本。8 组均验证缩略图采样、2D、平铺和 PNG。JPEG 与封装前的同一压缩流经 Pillow 解码后的结果比较，不与有损压缩前的色块做相等断言。尚无真实 ES 或 XC 设备导出覆盖。

**异常颜色声明**　RGB 或 YBR 的直接颜色分量如果被声明为有符号数，旧读取路径可能把高亮分量截成黑色。复现样本的橙色 RGB 值为 (255, 130, 0)。新版本在建缩略图、显示或导出 PNG 前拒绝这种输入，保留[错误说明和标签入口](../../tests/test_failed_view_actions.py)。有符号灰度和带负索引的调色板分别验证，不按直接 RGB 处理。[真彩多帧 SC 的像素约束](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_A.8.5.4.html)

**帧数边界**　[16 位灰度 US](../../tests/test_basic_baseline.py) 每帧 16 × 16，像素值等于从零计数的帧索引。16,384 帧、间隔 40 ms 时，最后一帧位于 655,320 ms。跳到末帧、折返、再跳到末帧都与源值一致。逐帧共享同一份时序和显示信息，设置两帧解码缓存时只保留两帧的像素。16,385 帧时仅开放标签，禁止把第一帧当作整段内容展示。

### 公开互操作样本

另取[公开脱敏测试集](https://github.com/uavila/dicom-test-files/tree/main/files)的四个文件，仅本机核对。摘要为 SHA-256 前 16 位。每份均生成缩略图，并比较渲染和 PNG。不保留检查数据。

| 测试文件 | 对象、矩阵和编码 | 对照结果 |
| --- | --- | --- |
| `gdcm-CR-MONO1-10-chest.dcm` · `cd42cef235034564` | CR，440 × 440，10 位，单帧，显式小端 | 独立解析存储字、窗值与反白，最大像素差 0 |
| `gdcm-US-RGB-8-epicard.dcm` · `10204a2cb948fe18` | US，640 × 480，8 位，单帧，显式大端，RGB 分平面 | 按原始分量重排，最大通道差 0 |
| `nema-us1_j2ki.dcm` · `22340375674ff253` | US，640 × 480，8 位，单帧，JPEG 2000 有损，YBR_ICT | 与 Pillow 解码相同，不推断压缩前像素 |
| `nema-vl2_j2kr.dcm` · `42bd2775fcaf1401` | SC，756 × 486，8 位，单帧，JPEG 2000 无损，YBR_RCT | 与 Pillow 解码一致，依 SOP 识别为二次采集 |

### 设备导出文件

从 [NCI Imaging Data Commons](https://learn.canceridc.dev/) 公开索引 v26 中选取 20 个已脱敏对象，均标注 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)，来源集合及其作者见各行 DOI。平台说明见 [Fedorov 等，Radiographics，2023](https://doi.org/10.1148/rg.230180)。核对公开对象的长度、可用的校验值和文件声明的身份清理标志。只记录技术结果和 SHA-256 前 16 位，不分发原始图像、检查标识或患者字段。

19 个对象共 311 帧。倒序请求每一帧，核对文件内原帧号和缩略图能否生成，比较 2D 渲染数组与逐帧 PNG。另以源字节、位掩码和符号、线性变换、首组有效窗值或灰阶查找表独立计算灰度，彩色文件按原分量顺序重排。原值指应用文件规定的变换后、窗变换前的样本。显示层和 PNG 均逐像素一致。另 1 份供处理 DX 只核对限制及标签入口。这里没有让受试者影像出现在桌面截图中。

下表均为小端编码，默认显式 VR，隐式另标。M1 和 M2 分别表示 MONOCHROME1 和 MONOCHROME2。矩阵以宽 × 高登记，括号内为文件的 Modality。

| 来源集合 · 文件摘要 | 对象与光度解释 | 矩阵 × 帧，存储位数 | 实测 |
| --- | --- | --- | --- |
| [cmb_mml](https://doi.org/10.7937/szkb-sw39) · `e67d4f32642add55` | CR · M2 | 1255 × 1368 × 1，14 位 | 原值、显示、PNG 一致 |
| [covid_19_ar](https://doi.org/10.7937/tcia.2020.py71-5978) · `dc0f21f5dbb91014` | CR · 隐式 · M1 | 2045 × 1378 × 1，10 位 | 原值、显示、PNG 一致 |
| [covid_19_ar](https://doi.org/10.7937/tcia.2020.py71-5978) · `aeca28499565b98c` | DX · 隐式 · M2 | 2140 × 2051 × 1，12 位 | 原值、显示、PNG 一致 |
| [covid_19_ny_sbu](https://doi.org/10.7937/tcia.bbag-2923) · `b21388ff130b4e82` | DX · M2 | 2899 × 1850 × 1，12 位 | 原值、显示、PNG 一致 |
| [cmb_lca](https://doi.org/10.7937/3cx3-s132) · `a592593d3a424d92` | DX · M1 | 1353 × 1693 × 1，14 位 | 供处理，只读标签，阻止预览 |
| [cmb_pca](https://doi.org/10.7937/25t7-6y12) · `c1fcb18536d73d14` | RF · M2 | 1024 × 1024 × 1，10 位 | 原值、显示、PNG 一致 |
| [varepop_apollo](https://doi.org/10.7937/ghkn-md15) · `1e77d4263416e80c` | RF · M2 | 768 × 768 × 2，12 位 | 原值、显示、PNG 一致，帧间隔 250 ms |
| [cmb_crc](https://doi.org/10.7937/djg7-gz87) · `295770ae44faf79d` | XA · M2 | 1280 × 1280 × 1，10 位 | 原值、显示、PNG 一致 |
| [eay131](https://doi.org/10.7937/c5ke-yx42) · `d07b6a93e183d20e` | XA · M2 | 1536 × 1536 × 1，16 位 | 原值、显示、PNG 一致 |
| [cmb_aml](https://doi.org/10.7937/pcte-6m66) · `a54d305de77eda4d` | XA · M2 | 1024 × 1024 × 1，12 位 | 原值、显示、PNG 一致 |
| [cmb_crc](https://doi.org/10.7937/djg7-gz87) · `9d9d5f5baf4da5ba` | US · M2 | 819 × 590 × 1，8 位 | 原值、显示、PNG 一致 |
| [cmb_lca](https://doi.org/10.7937/3cx3-s132) · `23d6b0475a74d6ae` | US · M2 | 1024 × 768 × 1，8 位 | 原值、显示、PNG 一致 |
| [cmb_crc](https://doi.org/10.7937/djg7-gz87) · `f9f6878f2ca98aed` | US · M2 | 552 × 421 × 28，8 位 | 原值、显示、PNG 一致，帧间隔 30.38784 ms |
| [prostate_mri_us_biopsy](https://doi.org/10.7937/tcia.2020.a61ioc1a) · `b6098ee29d41a139` | US · M2 | 342 × 342 × 227，8 位 | 原值、显示、PNG 一致，空间帧，手动速度 |
| [remind](https://doi.org/10.7937/3rag-d070) · `41a3cbb1b1c1c9ec` | SC（US） · M2 | 725 × 599 × 39，8 位 | 原值、显示、PNG 一致，空间帧，手动速度 |
| [cmb_crc](https://doi.org/10.7937/djg7-gz87) · `0564c6590b3edc7d` | SC（CT） · M2 | 512 × 512 × 1，16 位 | 原值、显示、PNG 一致 |
| [covid_19_ar](https://doi.org/10.7937/tcia.2020.py71-5978) · `380beb71e6090320` | SC（CT） · 隐式 · M2 | 512 × 512 × 1，12 位 | 原值、显示、PNG 一致 |
| [cmb_crc](https://doi.org/10.7937/djg7-gz87) · `d105d0a6f7395095` | SC（MR） · RGB | 554 × 576 × 1，8 位 | RGB 与 PNG 一致 |
| [cmb_mml](https://doi.org/10.7937/szkb-sw39) · `4a2823d0a48d1663` | SC（PT） · M2 | 512 × 512 × 1，12 位 | 原值、显示、PNG 一致 |
| [cmb_mml](https://doi.org/10.7937/szkb-sw39) · `53e23057f2ae34a2` | CT（XA） · M2 | 512 × 512 × 1，16 位 | 原值、显示、PNG 一致，仅二维，未开放 HU |

**XA 样本的限制**　另按 v26 索引筛选经典 XA 存储对象，核对 39 个序列中 48 份文件的技术头。来自上表的 cmb_mml、cmb_aml、cmb_crc 和 eay131 各 31、10、6 和 1 份，均为单帧。这里统计的是文件头，包含表中的 XA 样本。多帧造影的帧序、时间、角度、减影指令和播放速度仍用可独立计算的合成文件核对。

**两个从实际文件发现并修复的边界**

- 39 帧 SC 以每帧功能组记录位置。仅当共享像素比例有效、灰度变换一致且逐帧没有其他显示变换时，才逐帧显示这种布局。227 帧 US 的帧增量指针指向切片索引。两者都保留原文件帧序，使用手动速度，不推断采集时间或重建几何。参见 [SC 功能组](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_A.8.3.5.html)和[多帧顺序](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_C.7.6.6.html)。
- CT 存储对象的设备模态是 XA，文件声明 HU。保留窗值和数值变换，标注 CT/XA，限制在二维，不把它当作已验证的定量 CT。另用合成样本确认 [RF 设备可以生成 XA 对象](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_C.7.3.html)，按 XA 对象解释帧号与减影指令。与设备模态不同的 SC 始终保留截图身份。

## 交互与失败处理

- [投影](../../tests/test_projection_review.py)　已知 12 位阶梯的亮度为 255、170、85、0。行距 0.4、列距 0.2 mm 的已标定平面上，横向 10 像素间隔为 2 mm，纵向为 4 mm。只有宽高比、探测器间距或来源不明时保留形状与标注，关闭毫米测量。正侧位可分别调窗、旋转。
- [照片与截图](../../tests/test_photo_review.py)　绘制、截图及导出分别检查颜色和像素风险。清理身份标签不会擦除像素。烧录文字或可识别外观标为 YES 时阻止匿名导出。NO 和缺失都需要人工复核。
- [片段](../../tests/test_multiframe_review.py) 与 [播放](../../tests/test_cine_review.py)　同一序列追加不同长度的文件，保留原始帧和重复像素。按固定或逐帧间隔播放，时序缺失或矛盾时使用手动速度，末帧停止。跨页签、反向拖动、暂停、关闭、替换来源或解码失败时检查可见帧和标注。当前帧默认 PNG，完整 DICOM 需要明确选择片段或序列。
- [造影](../../tests/test_projection_cine.py)　首段损坏仍可打开其他段。按文件检查设备角度、派生图和减影指令。DICOM 保留原像素和指令。PNG 保留原矩阵，不写入软件没有计算的减影或物理量。
- [导入](../../tests/test_basic_import_matrix.py)　混合正常、受限和损坏输入，验证文件夹、ZIP、本机回环 QIDO/WADO 与 C-FIND、C-MOVE、C-STORE。核对收到的传输语法、实例标识与字节，检查取消、重试、重新关联和重复导入。未连接医院 PACS。
- [桌面](../../tests/test_modality_ui.py)　简中、英文、巴西葡语，包含 940 × 672 紧凑布局，检查可见画面、片段和源帧号、实际导出内容。macOS 使用独立测试窗口和已连接的外接显示器。

### 复核发现的边界

- [导出](../../tests/test_photo_review.py)　[CS 前后空格](https://dicom.nema.org/medical/dicom/current/output/chtml/part05/sect_6.2.html)和非法多值不应掩盖 YES。源 DICOM、PNG、视口截图和带参考图的 PDF 分别检查。去除标签时一并移除可能含身份信息的标定说明和依赖这段说明的[标定类型](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_10.7.html)。重开时保留像素比例，旧版匿名占位符不能赋予测量权限。
- [工作区](../../tests/test_multiframe_review.py)　移动源文件并反转文件名顺序后，按已核验的原对象和帧恢复。[缺帧、重复和打乱片段](../../tests/test_basic_import_matrix.py)会拒绝载入。[历史值缺乏标定](../../tests/test_projection_review.py)时可以查看过期记录，禁止继续按有效结果导出。
- [显示](../../tests/test_voi_lut_qml.py)　沿用手动窗或切回各文件自己的默认窗。[平铺模式](../../tests/test_cine_review.py)分别核对窗值、反白和双击。[造影片段](../../tests/test_projection_cine.py)只在对应图块上显示减影提示。
- [手动跳段](../../tests/test_cine_review.py)　人为延迟下一段解码时，播放栏继续显示屏幕上这一帧的片段、帧号和时间。导出范围保持未选择，须等待画面就绪后重新打开或明确选择整个序列。重新打开后单帧默认 PNG。

## 性能

### macOS Apple 芯片

Apple M5，32 GiB，macOS 27.2.1，Python 3.13.14，Qt 6.11.3，原生窗口 1440 × 900，DPR 1。对照 [VoxPlane 2.14.0](https://github.com/junforge-dev/voxplane/tree/v2.14.0) 与 Isotome `4047dacb`，开发版使用 [VoxPlane `f22bc6ee`](https://github.com/junforge-dev/voxplane/commit/f22bc6ee297ef378964079985703285ad78ff19e) 与 [Isotome `8e55767`](https://github.com/junforge-dev/isotome/commit/8e557671760778843f9dc5f5f022d4c313dc04cc)。[逐次记录 CSV](basic-images-20261218-macos.csv)

两个版本用同一环境、同一组合成输入，交替先后，每次启动独立进程和临时用户配置。不清空系统文件缓存。每项各 6 次，CT 文件夹和 ZIP 再各追加 6 次。场景生成、安装和 Python 解释器启动不计时。以下均为源码实测，不能代替安装包冷启动、医院网络或诊断设备测速。

- **首图**以毫秒计。空工作区从应用导入到首次交帧。影像从发起导入到目标视图交帧，含目录扫描或解压。每次核对帧身份和窗口像素。PET/CT 同时检查 CT、PET、融合和 MIP 四窗。旧版灰度 US 和 XA 只登记 1 帧并报错，不记首图时间。
- **跳帧 P95** 以毫秒计。每次跳到 24 个不重复位置，取第 23 个有序耗时，再按各轮取中位数。US 和 XA 按 40 ms 帧间隔播放，检查末段 50 次间隔的连续帧号和不同的窗口交帧事件。数字代表软件交帧速度，不是采集帧率。
- **数据量**以十进制 MB 计，**峰值内存**以 MiB 计。每 50 ms 采样一次桌面进程的常驻内存，列出各轮最高采样值。短暂峰值可能漏采。除内存以外，各列显示中位数，耗时变化负值表示更快。

| 合成输入 | MB | 首图 2.14.0 → 开发版 | 变化 | 跳帧 P95 | 实际 FPS | 峰值内存 2.14.0 → 开发版 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 空工作区启动 | — | 847.4 → 838.2 | -1.1% | — | — | 280 → 269 |
| DX · 4096 × 4096 · 16 位 | 33.56 | 356.8 → 295.2 | -17.3% | — | — | 1544 → 819 |
| ES · 100 张 RGB · 1920 × 1080 | 622.17 | 188.4 → 193.9 | +2.9% | 20.6 | — | 423 → 430 |
| US · 300 帧 · 640 × 480 · 8 位 | 92.16 | 未显示 → 194.7 | — | 12.4 | 24.6 | — → 367 |
| XA · 300 帧 · 1024 × 1024 · 12 位 | 629.15 | 未显示 → 218.6 | — | 20.3 | 24.3 | — → 426 |
| CT · 1000 层 · 512 × 512 | 525.17 | 582.8 → 576.1 | -1.2% | — | — | 366 → 356 |
| 同规格 CT · ZIP | 299.75 | 786.2 → 797.8 | +1.5% | — | — | 374 → 364 |
| MR · 128 层 · 256 × 256 | 16.90 | 247.2 → 256.9 | +3.9% | 12.6 | — | 347 → 349 |
| PET/CT · 各 128 层 · 256 × 256 | 33.80 | 719.4 → 725.3 | +0.8% | — | — | 485 → 476 |

**CT 复查**　前 6 轮文件夹为 588.9 → 578.8 ms，ZIP 为 803.0 → 830.6 ms。第二轮先测 ZIP，得到 783.2 → 777.0 ms，文件夹为 579.0 → 576.1 ms。上表包括两轮全部样本，CSV 中序号 7–12 为复测。ZIP 两轮变化方向不同，不能据此承诺加速。开发中改用稀疏标签扫描，保留来源、CT 单位和时相验证。此前版本 `bb9ab122` 的 ZIP 单轮曾慢 28.3%，可查[先前的原始记录](https://github.com/junforge-dev/voxplane/blob/f22bc6ee297ef378964079985703285ad78ff19e/docs/validation/basic-images-20261218-macos.csv)。

**体积**　与 2.14.0 比较，应用依赖清单与锁文件只更新三个 Isotome 包的提交。按 Git 中 `src/voxplane` 和三个内核包的 `src` 目录统计，含资源的总字节数增加 151,918。逐文件 zlib 级别 6 压缩后合计增加 44,799 字节。不含运行环境和打包器，安装包大小仍需发布构建时实测。

## 复测

在 VoxPlane 源码根目录安装锁定依赖。普通测试使用软件渲染。3D Slicer 只用于额外交叉验证，不是程序依赖。

```sh
uv sync --locked --python 3.13 --group dev --group build
QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software \
  uv run --locked --group dev --group build python tests/run_isolated.py \
  --fail-on-skip --timeout 900 --workers 2 --output build/basic-review \
  tests/test_basic_baseline.py tests/test_basic_import_matrix.py tests/test_view_capabilities.py \
  tests/test_projection_review.py tests/test_photo_review.py tests/test_static_ultrasound.py \
  tests/test_multiframe_review.py tests/test_cine_review.py tests/test_projection_cine.py \
  tests/test_modality_ui.py tests/test_benchmark_basic.py tests/test_failed_view_actions.py \
  tests/test_voi_lut_qml.py tests/test_workspace_results.py tests/test_montage_rendering.py
uv run --locked --group dev --group build python tests/manual/check_slicer_basic.py \
  /Applications/Slicer.app/Contents/bin/PythonSlicer
```

在装好上述依赖的 Mac 上，可用临时目录放两份基线源码。需有本地 Isotome 仓库并包含基线提交。下面示例假设两个仓库相邻。测试只使用脚本创建的合成图像。

```sh
base=$(mktemp -d)
git archive 37369477d12cca35fc548c71f522c2b172bb3a56 src | tar -x -C "$base"
git -C ../isotome archive 4047dacb139d97e2af7dae07d14e4dfac98c9ac0 packages | tar -x -C "$base"
VOXPLANE_TEST_SCREEN=T27qs-20 PYTHONDONTWRITEBYTECODE=1 \
  .venv/bin/python tests/manual/benchmark_basic_images.py "$base/full.jsonl" --reference "$base" --repeats 6
VOXPLANE_TEST_SCREEN=T27qs-20 PYTHONDONTWRITEBYTECODE=1 \
  .venv/bin/python tests/manual/benchmark_basic_images.py "$base/ct.jsonl" --reference "$base" --cases ct-zip ct --repeats 6
```

## 范围

普通多帧按文件最多登记 16,384 帧。未验证的设备、编码和厂家字段仍需单独复核。部分对象只有合成样本，未达到每个对象至少两种获准设备或导出来源的建议目标。未纳入独立 JPEG/PNG 导入、视频码流、单比特 SC、增强 XA/XRF、双平面联动、减影、专科定量、骨龄评分或临床诊断。
