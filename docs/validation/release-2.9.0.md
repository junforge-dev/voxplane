# VoxPlane 2.9.0 发布验收

安装包来自提交 `692a6bb29c9fc34ee5447067067020a79200dd2e`（tag `v2.9.0`）。[公开版本](https://github.com/junforge-dev/voxplane/releases/tag/v2.9.0) · [Windows 构建与原生验收](https://github.com/junforge-dev/voxplane/actions/runs/46241424718) · [本地 AI 与界面验收记录](user-workflow-ui-20261128.md)

| 验收范围 | 结果 |
| --- | --- |
| macOS 成品打包与校验 | 本机 Apple Silicon (`arm64`) 通过 `scripts/build_macos.sh` 打包生成 `VoxPlane.app` 与 DMG；`Info.plist` 版本 `2.9.0`、`codesign --verify --deep --strict`、`verify_pixel_codecs.py`、`hdiutil verify` 及只读挂载均通过；使用 ad-hoc 签名，未经 Apple 公证 |
| macOS 前序完整回归与原生 AI 界面验收 | `user-workflow-ui-20261128.md` 记录提交 `4bea5584` 的 331 个测试文件全部运行（4,490 通过，107 条件跳过，0 失败）、真实 MONAI / TotalSegmentator / PyRadiomics 流程与 Slicer 5.12.4 像素/组学对照及冷启动断点续传验收；此后提交 `692a6bb2` 覆盖 `model_download.py` 等修正并通过专项测试 |
| Windows 完整回归 | GitHub Actions 运行 `46241424718`（提交 `692a6bb2`）：331 个文件，4,597 项通过，133 项按条件跳过，0 失败，0 错误 |
| Windows 原生界面与着色器 | 同次运行中通过原生更新交接、3D/unavailable-driver、中文 PDF 报告、CPR、QA/剪贴板/教程（169/169）、显示与导出预设（143/143）、页签转移与确认（64/64）及 Direct3D 标量着色器（8/8）检查 |
| Windows 成品与迁移 | 生成 x64 安装版与单文件便携版（无 Authenticode 签名），通过便携版与安装版像素解码校验、默认目录覆盖升级、v2.5.0 固定基线迁移与工作区恢复、图标检查、来源清单（provenance）核对及 SHA-256 校验上传 |

## 未在本轮实际执行项说明

- 本轮仅以 `2.8.0` 旧版客户端“下载并更新”按钮自动触发在线升级至 `2.9.0` 属于 `not_exercised`；Windows CI 中已实际验证更新助手交接（`Verify native update helper handoff`）、默认目录覆盖安装及固定基线升级与工作区恢复。
- 当前本机仅配置 Apple Development 身份、未配置 Developer ID Application 证书，因此 macOS 包采用 ad-hoc 签名且未公证，Windows 双包未做 Authenticode 签名；已在 `docs/releases/v2.9.0.md` 的「安装兼容性与已知限制」中如实写明。

## 公开下载核验与 SHA-256

Release 公开后已对全部 3 个下载直链验证返回 `HTTP 200`，并核对 6 个附件（含 3 份 `.sha256`）大小与校验和如下：

| 安装包 | 大小（字节） | SHA-256 |
| --- | --- | --- |
| VoxPlane-2.9.0-macos-arm64.dmg | 140363463 | `4628bdaea6fa036f1591372aa87c43e54c0d62b236491a78ea2513f3d39992f7` |
| VoxPlane-2.9.0-windows-x64-portable.exe | 216591275 | `6f2b2ad98de52012f9366e8599fb2da3477d2bff0e21406b7a292f5e6640b009` |
| VoxPlane-2.9.0-windows-x64-setup.exe | 139316515 | `4de7f153177ec6fdd654b093280eea17306c8e4312609bb59bcaeb42ababde9b` |
