# VoxPlane 2.14.0 发布验收

2026-12-17 · [下载和校验文件](https://github.com/junforge-dev/voxplane/releases/tag/v2.14.0) · [受测提交 37369477](https://github.com/junforge-dev/voxplane/commit/37369477d12cca35fc548c71f522c2b172bb3a56) · [与 2.13.0 比较](https://github.com/junforge-dev/voxplane/compare/v2.13.0...v2.14.0) · [Full benchmark in English](../performance.en.md)

**1,000 层 CT 的两轮首图中位数相差不到 0.05 秒。** 复测 3,600 层时差距增大，其中 ZIP 的 3D 预览从 5.990 秒变为 7.259 秒。以下给出两轮结果和测试条件，便于估算不同负载下的等待时间。

## 大序列导入复测 · Repeated timings

每格为 **[首轮](../performance.md) → [2.14.0 复测](voxplane-214-imports.csv)**，单位为秒。每个值来自 6 次独立导入。复测共 72 次，统计 CSV 的 `confirmed_ms` 列。所有时间都包含扫描，ZIP 还包含解压。

| CT 层数 | 输入 | 2D 首图 | 三个 MPR 切面 | 3D 体绘制 |
| ---: | :--- | ---: | ---: | ---: |
| 1,000 | 文件夹 525.17 MB | 0.565 → 0.571 | 1.195 → 1.238 | 1.570 → 1.643 |
| 1,000 | ZIP 299.75 MB | 0.771 → 0.812 | 1.376 → 1.473 | 1.787 → 1.914 |
| 3,600 | 文件夹 1,890.60 MB | 1.479 → 1.851 | 4.055 → 4.774 | 4.671 → 6.678 |
| 3,600 | ZIP 1,079.10 MB | 2.268 → 2.776 | 4.348 → 4.914 | 5.990 → 7.259 |

- **设备与负载**　同一台 10 核 Apple M5、32 GiB、macOS 27.2.1。两次都用 1,440 × 900 窗口。首轮 Retina 2 倍，复测外接屏 1 倍，1,000 层测试期间的整机 CPU 使用率中位数由 21.3% 变为 43.4%，3,600 层由 22.0% 变为 45.1%。两次运行条件同时变化，无法分离每个因素的影响。
- **数据与计时**　合成 CT，每层 512 × 512，16 位。应用已打开，工作区为空，保留系统文件缓存。2D 与 MPR 等待画面就绪后的 Qt 交帧，3D 等待原生视口可导出，随后回读画面。3,600 层在这台 Mac 上使用 2,048 层 3D 预览，MPR 长轴最多采样 1,024 点，2D 保留全部原图。没有测量冷启动或 Windows 的加载速度。
- **版本**　官网与 README 展示[开发版 39821751 的首轮数据](performance-39821751/import.csv)。从该提交到发布标签，`src/` 下只有版本号变化。复测在独立计时副本中完成，核对了发布包的 Python 归档、原生代码段及其余 1,694 个文件和链接。测试副本加入后台计时入口并重新临时签名。
- **稳定性**　并行跑回归时，单独的 1,000 层 MPR 功能测试曾在数据就绪后等待 Qt 交帧超时。保持代码不变复查 4 次均通过，随后 72 次计时中的 24 次 MPR 均完成。该超时未计入计时样本。

The table shows the initial median and the repeat median in seconds. Each used six independent opens on the same Mac with the app running and file cache retained. Display scale and system load changed. ZIP times include extraction. For 3,600 slices, 3D used a 2,048-slice preview and all source slices remained available in 2D.

## 下载、安装与升级

| 平台 | 2.13.0 | 2.14.0 | 缩小 | 2.14.0 SHA-256 |
| :--- | ---: | ---: | ---: | :--- |
| [macOS arm64](https://github.com/junforge-dev/voxplane/releases/download/v2.14.0/VoxPlane-2.14.0-macos-arm64.dmg) | 85.5 MB | 80.2 MB | 6.2% | `bc2e0b7795aca991381d1cda773037b6a6e56abbbf64bacef3a7620cf86a9857` |
| [Windows 安装版](https://github.com/junforge-dev/voxplane/releases/download/v2.14.0/VoxPlane-2.14.0-windows-x64-setup.exe) | 86.3 MB | 84.5 MB | 2.1% | `45c27b14091538711f1ad1f171d5a38393967180bad09840a6af12768c3c5990` |
| [Windows 便携版](https://github.com/junforge-dev/voxplane/releases/download/v2.14.0/VoxPlane-2.14.0-windows-x64-portable.exe) | 128.4 MB | 124.1 MB | 3.3% | `bbb99b3770b08e45be557360bc2c1555850bd4065806956710dd120ab9324ea2` |

大小用十进制 MB。分别从 GitHub 草稿和公开地址取回三个包及三个同名校验文件，逐字节核对本地构建、平台构建记录、校验文件与 GitHub 摘要。公开后再次核对 `latest` 和更新服务选择的平台、版本、大小与哈希。

- **Mac**　DMG 内 1,697 个文件和链接与本地构建一致，282 个原生二进制均支持 arm64。临时签名严格校验通过，**未经 Apple 公证**，首次启动可能被拦截。建议使用 macOS 15 或更高版本，未在较早系统或第二台 Mac 上测试。
- **Windows x64**　[官方构建](https://github.com/junforge-dev/voxplane/actions/runs/49957176962)及[归档校验](https://github.com/junforge-dev/voxplane/actions/runs/49968197377)通过。安装版和便携版均未签名。分别从[固定的 2.5.0 基线](../../tests/fixtures/upgrades/windows-baseline-v2.5.0.json)验证安装迁移，复查旧工作区的像素、测量、QA、CPR、视图和设置。
- **在线升级**　公开后实际点击 Mac、[Windows 安装版与便携版](https://github.com/junforge-dev/voxplane/actions/runs/49969938682)的 2.13.0 更新按钮。三者都从正式渠道获取对应的新包，完成校验、替换及 2.14.0 重启，保留原设置并成功重开非空测试工作区。故障、取消、忽略版本和关闭自动检查另用受控测试覆盖。

## 回归范围

发布时收集 5,177 项。Mac 与 Windows 完整回归均无失败，分别有 113 项和 136 项因平台、运行时或样本条件未执行。叠加原生桌面、网络服务等复查并跨平台去重后，覆盖 5,120 项。隔离 X11 桌面上又验证了 13 项，共 5,133 项。

发布后继续在相同源码上补测。原来跳过的 40 项通过，另有 1 个压缩样本占位项展开为 8 个实际文件用例，全部通过。最终去重 **5,184 项，其中 5,181 项通过，3 项未按指定原始影像复跑**。

- **外部样本和可选工具**　使用固定版本的公开 MR、增强 MR、增强 CT、压缩 DICOM 及对应参考数据。补测 PyRadiomics 的两组肺部 CT 参考值、CSV 输出、NIfTI 空间坐标往返、模型下载与复用、MONAI 和 TotalSegmentator 本地任务、结果恢复与重跑。多任务样本没有产生候选，未据此判断检出率。
- **三项替代验证**　PET/CT 显示与融合、未指定单位的多时相 CT、4D CT 压缩包切相，均使用新生成的合成数据通过原测试流程，未计入上述通过数。原始 4D 用例在阅片代码相同的 39821751 上曾单独通过。
- **4D 范围**　使用同一批 1,490 张合成 CT，只改变序列 UID 的分配。每相一个序列时，10 相各 149 层，4D 入口可用。所有时相共用同一序列 UID 时，2D 可浏览全部 1,490 张，4D 入口不可用。与[影像支持范围](../image-support.md)一致。

- **界面与读取**　复核三种主题和窗口尺寸、更新摘要、2D、MPR、3D、工作区恢复与导出。使用合成数据在本地 Orthanc 和 dcm4chee 服务上通过 15 项 DICOMweb 和 10 项 DIMSE 测试。
- **压缩影像**　Mac 和两个 Windows 包对本次 HTJ2K 测试样本均给出相同结果。传输语法末尾为 .201 和 .202 的无损帧与原像素完全一致，.203 有损样本的最大绝对误差为 3，仅适用于本组样本。[支持完整帧读取](../compressed-dicom.md)，暂不支持渐进式网络预览。
- **文档与网站**　[网站构建](https://github.com/junforge-dev/voxplane/actions/runs/49970532530)通过。抽查线上中英文首页、图集、手册和性能报告，核对两段演示、两版 README 及六张主截图。静态站 85 页和[公开离线包](https://junforge-dev.github.io/voxplane/VoxPlane-manual.zip)内 81 页的链接与锚点检查通过。

本次记录软件功能与性能，未开展医院现场试用或临床有效性验证。
