# 阅片准确性与交互回归

2026-12-20 至 23 日 · VoxPlane 开发分支 · [基础阅片覆盖范围](basic-images-20261218.md) · [测试入口](../../tests/manual)

本轮以 DICOM 原始像素、逐帧变换和患者坐标为准，分别检查 VoxPlane、Isotome 和 3D Slicer 5.12.4。以下为工程回归结果，覆盖指定样本和构建，不能替代临床评价。

## 修改了什么

| 工作流 | 原先的风险 | 现在的行为 |
| --- | --- | --- |
| CT、MR 与 4D | 小数舍入可能让规则薄层被拒绝，边缘层的窗位也会影响默认画面 | 按首末层确定步长，逐层检查间距和累计偏差，优先使用中部有效窗。未指定单位时保留 a.u. |
| PET 与融合 | 注射时间精度不足、多次给药或无效剂量时可能误报 SUVbw，光标移出后可能残留读数 | 只有给药和计时信息无歧义才自动换算。保留源单位及独立标定，退出清空读数，移动时只刷新对应值 |
| 2D 与电影播放 | 解码延迟会累积，旧画面的换帧通知可能提前确认下一帧 | 隐藏普通角标后仍保留必要提示。按时间轴播放，每张新图发布后等待场景同步及其后的画面交换 |
| 长序列 MPR | 固定的 1,024 行采样可漏掉单层细节，放大后仍看不到 | 标准 MPR 和 2D 正交重建按轴长及总像素数分配网格，保留旧测量的采样位置，降采样时提示核对原片 |
| 3D 与截图 | 0/255 掩膜再次乘 255 后溢出，复制有效性数组和重复绘制占用资源 | 统一掩膜值域，复用纹理范围，释放临时数组，避免额外绘制。保留预览分辨率提示 |
| 3D 交互 | 大 MR 切换预设反复遍历体数据，CT 预览可能丢掉影响调窗的峰值 | 后台计算 MR 体数据窗与最大强度投影窗。CT 调窗使用原始强度范围。预览复用已验证的像素和有效区，裁剪仍可撤销 |
| SEG、NRRD 与工作区 | 逐步误差很小，但远端掩膜可偏离原体素 | 验证所有边角的累计误差，每轴上限 0.001 个源体素。允许精确裁剪、轴交换和翻转 |
| 导出结果 | 同路径同 SOP 的源影像被替换后，旧测量仍可能被写出 | 按实际文件检查扫描版本，在发布目录前再次核对。失败时清除旧链接，自动显示完整错误，保留已成功导出的目录 |
| 匿名 DICOM | 设备写入的变换名称可能含身份信息，部分显式标定的单位也会丢失 | 按名称分配代号，保留常用技术单位和已知 PET 标定。若单位以 `ANON_UNIT_` 开头，回到源影像核对。[匿名范围](../export.md#匿名范围) |
| 匿名导出与旧式叠加层 | 位数标记缺失时，删除叠加层标签后仍能从像素高位还原文字。部分语言下，过长的来源说明会把错误原因挤出可视范围 | [按组检查位布局与独立数据](https://github.com/junforge-dev/isotome/blob/af8b44799a74ef6295a04e22afd400e34fc17259/tests/test_image_facts.py)，可疑数据停止匿名导出。失败消息滚动到可视区域，仅显示已知的隐私错误或通用提示。仍须人工核对像素 |

分割回归使用 8,192 列合成数据，分别制造约 0.737 和 0.074 个体素的边缘偏差。另设反向偏差互相抵消、极小舍入、同体素不同相位、写入中断和恢复修改时间等反例。测试见 [内核用例](https://github.com/junforge-dev/isotome/blob/ce69a83d6211eefcee62a4ab48e7e14b1cefe510/tests/test_segmentation_source.py)、[结果导出](../../tests/test_dicom_results.py) 和 [实际导出按钮](../../tests/test_dicom_results_controller.py)。历史调用方若没有保存扫描时的文件版本，只能复核留存的身份及几何，无法事后证明像素未变。

两处读数也已修正。角标和矩阵统一为行、列顺序，间距和源层厚保留最多六位有效数字。PET 重建平面和投影不继承某张源图的实例号、帧号或层位置。直线跨满一个图像像素或达到 1 mm 即可提交，两个条件均不满足的轻微移动仍会取消。正长度舍入为零时，画面、结果列表和常规测量报告改用三位有效数字。计算和工作区保留原值。

匿名测量、工作区和质控报告在生成、预览、保存失败时使用已知错误代码和系统生成的结果编号。回归检查原始异常、临时路径、权限、磁盘不足、旧文件保护及再次保存。匿名选项无法移除用户主动填写在报告中的身份信息。

保存对话框可能在用户选择文件期间继续处理事件。[报告和工作区](../../tests/test_save_scope.py)复核预览版本、结果集合、勾选顺序及工作区。DICOM、SEG、SR、NRRD 和影像组学 CSV 检查本次导出的来源是否被重新扫描。分割导出另核对掩膜内容及名称。影像组学 CSV 复核期相、分割区域和分析结果。无关序列的导入不会打断当前测量导出。

反馈草稿的确认绑定附件顺序、路径及实际内容。[反馈测试](../../tests/test_draft_integrity.py)覆盖同大小和修改时间的文件替换、撤回确认和跨工作区保存。写入本地邮件草稿前核对实际编码的附件。调用系统邮件编辑器后，外部应用何时读取文件由其自身决定。

从 A 层翻到 B 再返回 A，若读片失败，MTF、FWHM 的旧框和旧读数同时隐藏。重新读到相同来源的像素后才恢复。[界面回归](../../tests/test_mtf_qml.py)同时检查可见图形、结果和重试。

截图保存失败后保留预览。用三种语言检查 1280 × 720 窗口中的错误提示、重试按钮以及再次保存的字节。截图在编码后复核写入目标。整序列 PNG、DICOM 和当前页签 DICOM 在提交临时目录前复核源文件版本。对照覆盖先前已写出的原片被删除、被同路径替换以及最后一次检查期间取消。检查基于文件版本，不能排除检查结束后发生的并发修改。[截图预览](../../tests/test_screenshot_preview.py)和[源文件检查](../../tests/test_source_integrity.py)均已加入 Windows 验证。

### 刚完成的编辑与保存失败

工作区合并同一轮界面事件内的撤销记录。刚画完测量就保存、打开、新建或退出时，会先计入已完成的编辑。已有保存写入磁盘时发生的新编辑仍保留在原页，阻止自动切换。[六个时序用例](../../tests/test_workspace_pending_edits.py)覆盖确认、取消、保存及再次打开。

打开最近工作区时，检查文件期间完成的测量也会触发保存确认。如果读取源文件期间又有编辑，会停止切换并保留原页签。等待定位缺失图像时仍可返回原页编辑，之后继续定位或跳过会重新确认这期间的更改。保存失败或保存后又有新编辑，都不会自动切换。[延迟打开测试](../../tests/test_workspace_deferred_open.py)还检查了后台绘制、取消读取和避免覆盖待定位的工作区文件。

若系统无法启动后台线程，任务可能已排队。现在只让成功提交的任务接触写入内容。工作区、测量报告和 DICOM 结果可在失败后重试。[线程启动失败测试](../../tests/test_task_submission.py)在任务入队后注入异常，再选择另一个路径，核对旧文件未变、新文件可以打开，并检查分析和统计功能能继续使用。

## 4D、融合与匿名截图的复核

| 复核项目 | 怎样判断结果正确 |
| --- | --- |
| 从测量列表跨时相定位，随即保存工作区 | [工作区测试](../../tests/test_workspace_persistence.py)使用常量为 10 和 20 的两个时相。以前重开后可能出现 10、20、20。新时相只返回零至两个切面时，重开均应得到 20、20、20。三个切面全部返回后才一起变为 10。历史文件中的混合状态要提示复核，打开时不修改原文件 |
| 融合 3D 的纹理与实际数据 | [纹理测试](../../tests/test_volume_texture.py)模拟新旧数组的标识值相同，核对已经送入 VTK 的体素。分别覆盖无效区填充、降采样和未处理网格。[隐藏的视图](../../tests/test_mpr_refresh.py)也要释放补扫前的数据，重新打开时核对新增层 |
| 保存配准时源文件发生变化 | [配准测试](../../tests/test_pet_projection.py)分别替换或删除 CT、PT 文件，覆盖等待重建、保存框打开和视图空闲等状态。八组实际文件验证均阻止旧配准覆盖目标。普通操作失败仍可退回同一网格的有效结果 |
| 整页匿名截图和质控报告 | [匿名截图测试](../../tests/test_capture_integrity.py)保持像素不变，替换两侧的模拟身份、自定义区域名或异常中的文件名，读取实际保存的 PNG。匿名图不再随这些文字改变，普通带标注截图保留预期差异。另查[水模报告](../../tests/test_water_qa_qml.py)在 PDF 编码前的图像 |
| 高分屏复核和打印 | 在原生 100% 和模拟 125%、150%、200% 缩放下检查 [1:1 预览](../../tests/test_screenshot_preview.py)边缘与单像素条纹。整页 PNG 统一深色底，16 张合成图中原本不透明的 9,808,984 个像素全部保持原值。单视口透明 PNG 不套用整页背景 |

过去导出的图片不会因软件更新而改变。分享旧截图或报告前，请再看对比标题、自定义区域名、错误提示和像素内原有的文字。软件无法判断手工输入或影像本身能否识别个人。详见[匿名范围](../export.md#匿名范围)。

## 量化结果

测试机为 Apple M5、32 GB，VoxPlane 使用 Qt 6.11.3、VTK 9.5.2，Slicer 使用 VTK 9.6.2。空间比较统一转换到 LPS，按 [DICOM 图像平面定义](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_C.7.6.2.html) 检查像素中心。几何对照每轴容差 0.001 mm，分割贴合的体素容差另计。

| 数据与操作 | 已验证结果 |
| --- | --- |
| 37 组合成输入 | 22 组可直接比较，80,339 个有效体素最大差 0。4 组存在可解释差异。11 组无效几何未被接受为规则体积 |
| 公开 4D Lung | 10 期各 149 层，512 × 512，390,594,560 个体素与原始换算及 Slicer 逐点一致。实际从 7z 打开，逐期切换并返回首期，窗位 45、窗宽 350 及首期画面保持一致 |
| NEMA CT、灌注 CT、三组 MR | 共 5 组，31,850,496 个有效体素直接一致 |
| RIDER CT | 233 层，47,899,208 个有效体素直接一致，13,180,344 个填充值位置单独检查 |
| 五组无损压缩数据 | 共 1,267,236 个有效体素，换算后最大绝对差 0.000122。以绝对误差 0.0001 加相对误差 0.000001 判定 |
| MPR 与曲面重建 | Slicer 的 VTK 探针覆盖 162 个平面、6,714 个有效采样点，最大差 0.000061。17 组曲面重建最大强度差 0.0078 HU，中心线最大位置差 0.0000033 mm |
| 3D CT | 标准体模、斜轴体模和公开 CTA 裁剪共 14 组。匹配相机和采样后，前景 RGB 每通道平均绝对误差最大 0.348/255，前景交并比最低 0.9865 |
| 分割与统计 | 28 组 Slicer NRRD 回读。Slicer Segment Editor 扩张 3 mm 后，两个 SEG 的 22,105 与 8,032 个体素及 8,032 个重叠体素往返完全一致。单分割和多分割的体积 SR 表格数值、单位均核对 |
| 匿名导出后重开 | 整序列与页签两条路径，显式 VR、隐式 VR 和 RLE 共 6 组。合成 PET 的设备标签已替换，传输语法、像素和显式 SUVbw 标定保持一致。[导出回归](../../tests/test_series_export.py)与[内核定量回归](https://github.com/junforge-dev/isotome/blob/ab14ec58190929ad38dd3f69c2ce5aa938e6baa0/tests/test_pet_rwvm_decode.py) |
| 匿名导出后跨软件回读 | [21 组合成单体数据](../../tests/spatial_audit/anonymous.py)共 189 个文件。与独立真值核对全部 77,027 个体素。Slicer 回读 76,820 个有效体素，强度最大差为 0，另有 207 个填充点。移除体重或时间后，BQML 不再推算 SUV，原生 GML 保留显式 SUVbw。仅选取可直接比较的单期数据，排除缺陷样本、MONOCHROME1 和逐帧标定的增强对象。 |

### 长序列的单层细节

[完整尺寸体模](../../tests/manual/check_slicer_study_grid.py)使用与性能测试相同的 512 × 512 × 3,600 层 HU CT，文件名和实例号随物理层位递减。3D Slicer 5.12.4 的 GDCM 和 DCMTK 返回降序体素，VoxPlane 返回升序体素。按各自的患者坐标变换对齐后，逐层核对 943,718,400 个体素，所有层的校验值一致。核对前逐点确认整数转换无损。没有借用 3D 预览数据。

macOS 上遇到持续读盘等待时，内核可对同一系统卷上的大型单帧 CT 序列提前两层请求系统预读。原始读帧、文件版本和取消检查保持不变。文件发生变化、系统拒绝提示或遇到离线文件时停止预读。性能结果需分开记录有实际读盘和缓存命中的轮次。

[独立体模](../../tests/manual/check_slicer_long_mpr.py)含 3,600 层，每层 24 行、32 列。文件名和实例号均反向排列，层距 0.75 mm。只有第 1,801 层有高亮标记。原先的 1,024 行网格覆盖相同的 2,699.25 mm 中心间距范围，但冠状面和矢状面都漏掉了标记。新网格保留 3,600 行，两个视图的标记都位于从上数第 1,800 行。

VoxPlane 和 Slicer 5.12.4 的三种导入设置都读对了 2,764,800 个源体素。三张中心平面按患者坐标比较，默认导入和指定 GDCM 的 202,368 个采样值均与独立公式及 VoxPlane 完全一致。三个设置都保留了单层高亮标记。

指定 DCMTK 时，本例的局部矩阵将横纵间距从 0.875 / 0.625 mm 读为 0.625 / 0.875 mm。只用局部矩阵有 202,366 个采样值不同。导入插件还创建了网格变换。按 [Slicer 的节点变换](https://apidocs.slicer.org/main/classvtkMRMLTransformNode.html)把世界坐标转换到节点坐标后，再用 [vtkImageReslice](https://vtk.org/doc/nightly/html/classvtkImageReslice.html) 采样，180,729 个值仍有浮点差异，最大绝对差 0.001099 HU。所有采样位置相对解析网格的最大偏移为 0.0000655 mm。这里的误差界限只用于此体模的回归检查。

`long-mpr.json` 保留经父变换后的患者坐标差异、略过父变换的差异、体素索引对照和标记所在行。固定相同体素索引时，三张平面的插值结果都与解析值完全一致。

桌面新建的 MPR、PET 融合平面与 PET 最大强度投影（MIP）每条边最多 4,096 个采样点，单平面最多 2,097,152 个像素。旧工作区沿用原平面网格，保留测量和标注的位置。融合窗分别检查 CT 和 PET 的采样密度。出现降采样提示时请回看原片，或新开 MPR 核对。窗口缩放仍会影响屏幕上能分辨的细节。配准拖动时的快速预览、曲面和 3D 预览有各自的采样策略。

### PET 投影与融合

在[两组合成 DICOM](../../tests/manual/check_slicer_pet_mip.py)中分别沿对角线放置 128 个热点、在 3,600 层中的第 1,801 层放置单个热点。旧投影把 4.06 mm 行距的 127 个间隔向上取整为 128 个，导致 126 个峰值偏低，最大偏差 49.22%。旧的融合网格还漏掉了长序列的单层标记。现在使用已确定的深度和间距。网格与原片对齐时直接按体素取最大值，斜面仍按患者坐标插值。

Slicer 5.12.4 的 GDCM 和 DCMTK 各读取 503,120 个体素，与体模逐点一致。VoxPlane 的 47,440 个投影像素与原始体素逐列最大值、Slicer 内关闭优化的 VTK 厚层投影均一致。129 个热点的最大定位偏差为 0.000015 mm。桌面另在 3,600 层的融合窗点选热点，验证十字线返回预期的患者坐标。

另用公开 RIDER 的 267 层 PET 和 233 层 CT 做原生桌面复核。用 Slicer 读取的体素和患者坐标独立计算 34,176 个投影像素，对 34,170 条峰值唯一的射线核对定位。Bq/ml、kBq/ml 和 SUVbw 三种显示下，峰值位置最大偏差小于 0.000031 mm。六次投影点选后，在各联动切面中心的 128 × 128 区域隔点抽查 4,096 个像素，CT 最大偏差小于 0.000082 HU。

更换切面或配准参数后，[导航与输出测试](../../tests/test_pet_projection.py)验证联动图像尚未更新时不能沿旧图定位、落笔、截图或保存新变换。连续拖动保留起点偏移。配准失败时恢复上一组完整图像、矩阵及旋转中心，之后可继续播放。验证覆盖新变换改变旋转中心后渲染失败、导入对话框打开期间切换来源、未完成的变换写入文件或撤销历史等情形。工作区和独立 3D 融合均拒绝非刚性配准矩阵。

[补扫测试](../../tests/test_mpr_refresh.py)覆盖 CT、单独 PET、PET/CT 和关闭后重开的 MPR。补入首层或末层后，未标注的切面按新体积确定范围，同时保留十字线的患者坐标。已有像素测量或文字的切面保留原网格，其他切面可以扩展。融合窗以 CT 为重建参考，PET 决定自身投影范围。任一来源增加切片后，旧体积不能再充当渲染失败时的回退结果。重试成功后核对采样行数与首行的患者坐标。

同一组补扫另在四窗布局的 3D 参考图和单独打开的融合 3D 中验证。分别让 CT 与 PT 从三层增至四层，拦截新请求，模拟加载失败和旧应答晚到。等候期间检查截图和工作区保存，不允许覆盖已有结果。分别点击切面、参考图和融合窗的重试按钮，恢复后核对实际送入 VTK 的层数。

[4D 切换](../../tests/test_four_d_tools.py)使用各期所有体素分别为 10、20、30 的合成 CT。刻意先送回一个或两个切面，检查期相标签、二维图像、区域计算、3D 参考图及截图权限。再分别让第一、第二或第三个应答失败，同时令回退失败。旧版可能在第一期的标签下显示第二期的参考图。修复后，新期相的切面全部成功才一起更新。失败时拒绝迟到的应答并暂停区域计算，重新加载后核对第一期均值为 10。

公开 4D Lung 另按 0%、60%、30%、90%、10%、80%、50%、70%、20%、40%、0% 的顺序手动切换。每次逐一送回三个切面，在 20 次中间状态检查已显示图像和期相标签。10 个不同期相共 390,594,560 个体素与 3D Slicer 5.12.4 的 GDCM 读入值及 VTK 映射器输入一致。根据 Slicer 的空间变换独立插值，30 个切面的 4,147,200 个取样点最大绝对误差小于 0.000001 HU。返回首期后再次核对图像。此处比较的是原始强度与三维绘制输入，显示器的亮度和传递函数另行检查。

保存时还检查[新增测量与文字](../../tests/test_screenshot_preview.py)及[匿名检查期间旋转三维相机](../../tests/test_screenshot_presets.py)。这些操作不会改变底层切片编号，却能改变导出的画面。当选中的图层发生变化，拒绝过期截图并允许重新生成。

缺失像素附近另测插值精度。两个方向各偏离体素中心 1e-8 格，第三个方向仅有浮点舍入误差时，旧算法可能把数值 10 放大到约 531。现在[按各轴分别判断参与插值的邻点](https://github.com/junforge-dev/isotome/blob/faed1dd2c6ee5c0ca9b0e094e1337565d07cdb55/tests/test_mpr_sampling.py)。在 256 种有效角点组合、每轴 13 个坐标及两种缺失值策略下，1,124,864 个结果与独立张量积计算一致。

**保留的差异**。本例中 VTK 9.6.2 的默认线性厚层投影在 128 行体模上有 127 个峰值减半，与提前半个体素开始采样的结果逐点相同。沿采样方向补偿半步，差异消失。9 行体模无需补偿。见 [VTK 优化路径](https://github.com/Kitware/VTK/blob/v9.6.2/Imaging/Core/vtkImageReslice.cxx#L2562-L2564)和[通用路径](https://github.com/Kitware/VTK/blob/v9.6.2/Imaging/Core/vtkImageReslice.cxx#L1989)。这一观察限于脚本调用的滤镜及参数。复测会把默认路径及对照结果一起写入 `pet-mip.json`。

在 3D 融合中，窗位 −3,000、窗宽 12,000 时，CT 的填充值原本会显示为灰块。现在只将低于真实最小值的专用填充值设为透明。原生渲染复核了空白带与关闭 CT 层时的背景一致，真实值为 −4,096 的对照带仍可见。

### DX 标定、短线和行列顺序

按 [DICOM PS3.3 §10.7](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_10.7.html)，Pixel Spacing 先行后列。FIDUCIAL 标定适用于与标记同深度且接近中央射线的物体。Imager Pixel Spacing 描述探测器平面，不能直接据此推断被摄物体的长度。

在 6 张合成 DX 上分别横向、纵向测量相隔 10 个像素中心的标记，VoxPlane 的 12 条线均与标定值一致，绝对容差 0.0000001 mm。小间距组同时重开工作区检查。Slicer 5.12.4 使用同一 DICOM、相同端点和各自导入的 IJK 到 RAS 矩阵，通过 Markups 测量。下表为行距 0.625 mm、列距 0.875 mm 时的横向 / 纵向长度，单位为 mm。

| 探测器间距条件 | 标定值与 VoxPlane | Slicer 经 GDCM | Slicer 经 DCMTK |
| --- | --- | --- | --- |
| 与标定值相同 | 8.75 / 6.25 | 8.75 / 6.25 | 6.25 / 8.75 |
| 为标定值两倍 | 8.75 / 6.25 | 17.5 / 12.5 | 6.25 / 8.75 |
| 缺失，故意构造的不完整 DX | 8.75 / 6.25 | 10 / 10 | 6.25 / 8.75 |

另一组三张的标定值为 0.075 / 0.0375 mm，表现出相同的网格差异。该组只用于检查精度和导入行为。这些观察限于指定版本、读取路径和合成数据，不代表其他设备、读片软件或真实投照的准确度。

### 需要单独解读的差异

- **增强 MR**。Slicer 默认读取的 5 组中，4 组未直接匹配，1 组未能按预期组合。保留原始失败判定。另按文件和逐帧元数据检查 928 帧、29 个空间网格，共 12,077,056 个体素，含 1,548,831 个填充位置。多组数据中 Slicer 的读数符合套用首帧变换的结果，VoxPlane 的值与独立逐帧换算后的 float32 结果一致。
- **合成 CT 和 MR**。差异来自经典多期 CT 的交错堆叠与父变换、增强 CT 的期相组织、逐帧斜率与截距，以及有符号 MONOCHROME1 的取反时机。对照脚本逐点验证替代解释，缺少坐标或像素证据仍判失败。
- **RIDER PET**。267 帧、6 个床位，原始平面离等距网格最远约 0.04002 mm。Slicer 用父变换保留原平面，VoxPlane 在规则中心重采样。核对 4,374,528 个原始点并独立插值，重采样最大绝对差 0.00156 Bq/mL。另用 Slicer 的 SUV 模块对 6 个区域的最小值、最大值、均值做 18 项比较，最大相对误差低于 0.000005。
- **跨午夜 PET**。合成输入给药 23:50，次日 00:10 采集，实际间隔 1,200 秒。VoxPlane 的最大 SUVbw 为 0.771990，Slicer 此版本 CLI 返回 0.00008682，比例与差一天的衰变因子吻合。两组同日数据匹配。依据 [DICOM PET 模块](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_C.8.9.2.html) 和 [QIBA 换算说明](https://qibawiki.rsna.org/images/6/62/SUV_vendorneutral_pseudocode_happypathonly_20180626_DAC.pdf) 独立复算。要求明确到秒是产品自动换算的保守条件，[DICOM 时间格式](https://dicom.nema.org/medical/dicom/current/output/chtml/part05/sect_6.2.html) 允许降低精度。
- **平面 SR**。dcmqi 核实数值与引用，已安装的 Slicer TID 1500 插件在缺少可选 Finding 时读取失败。遵循 [TID 1410](https://dicom.nema.org/medical/dicom/current/output/chtml/part16/chapter_A.html#sect_TID_1410)，不补造临床发现。若需在该版本查看，另导出 PDF 或 CSV。仅在导出了平面测量时提示这一限制。

## 读图与 3D 交互的独立计时

[文件夹与 ZIP 读图](../../tests/manual/benchmark_study.py)分别测导入中打开 2D、完整扫描后打开 2D、切到 MPR 和直接打开 MPR。每次启动独立进程，交替先读文件夹和 ZIP。用文件名排序后连续计算 DICOM 内容的 SHA-256，便于跨平台核对输入。计时从提交导入开始，不含应用启动和文件选择。未清空操作系统文件缓存。

```sh
VOXPLANE_TEST_SCREEN=T27qs-20 QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM=1 \
  uv run --locked --group dev python tests/manual/benchmark_study.py build/ct-read.json \
  --hu --slices 100 1000 3600 --repeats 4 --routes 2d-mpr mpr --live-repeats 6
```

**尽早打开 2D**　`--live-repeats` 额外运行[首图测试](../../tests/manual/benchmark_live_ct.py)，结果单列在 `live`。序列行可见且可操作后立即打开，记录阅片区中央没有被进度窗遮挡、像素已经提交显示的时间 `first_ms`。随后抓取窗口核对灰度。等扫描完成，再核对文件、帧、层号和原始像素。只有 `partial` 为真且 `first_slices` 小于总层数，才能说明这一轮在部分切片到达时已显示首图。若扫描更早结束，仍保留该轮计时。

**完整扫描后打开**　常规 `runs` 等待扫描结束，可核对每个入口的首轮图片、灰度读数、三面网格、窗口尺寸和实际像素倍率。`2d-mpr` 的第二项从请求切换时开始计时，`mpr` 的首项包含整个导入过程。报告速度时应标明操作路径，不能将首图时间当成整卷可用时间。

Windows 的软件 OpenGL 在 3,600 层 CT 上报告纹理最长边为 2,048，但拒绝分配 512 × 512 × 2,048 的单通道浮点纹理。现在按 [VTK 的体纹理检查](https://github.com/Kitware/VTK/blob/v9.5.2/Rendering/VolumeOpenGL2/vtkVolumeTexture.cxx)在当前视图查询实际尺寸。超限时查找通过检查的最大边长，分别处理 CT 和 PET 两层。预览标明原始和实际分辨率，测量、MPR 与导出原始影像继续读取完整网格。容量检查不能保证后续显存分配一定成功，绘制失败时仍报告错误。

[控制器和纹理测试](../../tests/manual/benchmark_volume_interaction.py)按进程运行。用 `QT_QPA_PLATFORM=offscreen .venv/bin/python tests/manual/benchmark_volume_interaction.py mr` 检查 512 × 512 × 128 MR，再将末尾的 `mr` 换成 `mr-scaled` 和 `preview`。每次使用相同的合成像素，核对窗位、窗宽、插值和掩膜。

MR 计时从收到已建好的体数据开始，分别记录控制器返回、准备好窗值、界面事件间隔和每次预设调用耗时。预览测试模拟首次绘制时获知显卡只容纳 512 层，记录 768 层带填充值的 CT 缩小前后进程峰值常驻内存。两项均不包含文件导入和 GPU 出图时间。

在 [Windows 第 50603552086 次运行](https://github.com/junforge-dev/voxplane/actions/runs/50603552086) 中，100、1,000 和 3,600 层 CT 的文件夹及 ZIP 共完成 72 次独立进程测试。3,600 层 CT 的 16 次 3D 预览均为 512 × 512 × 1,791。相同上下文下再试 1,792 层被拒绝。MPR 保留 3,600 行，100 和 1,000 层 CT 的 3D 均使用原网格。这组上限只适用于该次运行的图形环境。

### 3D 裁剪、融合预览与截图

- [六面裁剪](../../tests/test_volume_edit.py)验证左右半幅选区、撤销与重做。中心恰好落在边界上的体素应包含在选区内。独立构造的 576 组中央边界中，修复前 256 组有遗漏，修复后均与解析结果一致。额外 2,592 组多边形与独立几何计算逐点一致。
- [显示掩膜](../../tests/test_volume_texture.py)以参与插值的全部源体素为准。去床板与裁剪保持独立，按目标切片计算交集，再叠加无效区。PET 与 CT 预览各自使用本层的有效区和填充值。只有深度超限时，逐层生成融合预览，避免复制两套全分辨率数据。
- [界面响应](../../tests/test_loading_responsiveness.py)用可控延迟验证后台计算、重置、切换数据、隐藏、销毁和失败重试。裁剪计算期间禁用截图。大型掩膜在后台生成，交回界面线程绑定 VTK，显示新帧后恢复导出。如果直接截图时显卡要求重建纹理，暂停本次导出。另在[原生窗口](../../tests/test_mpr_refresh.py)核对 CT 和 PET 的导出按钮、VTK 掩膜和重置前后的实际图片。
- [工作区与撤销](../../tests/test_workspace_persistence.py)覆盖 3,600 × 512 × 512 的合成裁剪。沿整条投影线检查首尾漂移，仅在屏幕浮点误差范围内复用裁剪平面。原先能保存的文件沿用完整掩膜。原先因体素预算超限而无法保存的重复平面可用单平面和 `cropGrid` 记录，旧版无法恢复这种新记录。重开时用当前影像校验三轴尺寸与唯一可展开方向。
- [斜向裁剪与去床板](../../tests/test_volume_edit_storage.py)对至少 16,777,216 个体素的连续三维布尔数组，在计算线程中每八个体素打包成一个字节。撤销记录只引用压缩数据，重做时在准备显示的线程按需恢复。验证覆盖首尾非整字节切片、取消后重试、双层交集、损坏数据以及原生 CT 和 PET 的延迟重做。工作区仍限制为 64 MiB，掩膜的总还原预算为 512 MiB。旧格式容量足够时继续写入原格式，超出后才将这类立体掩膜存为 `$volumeMask`。旧版无法打开含这种记录的工作区。保存前仍会检查合计容量，复杂的掩膜可能超限。
- 保存和自动恢复时，后台任务按合计容量读取已关闭页签。保存开始后的新测量保持未保存状态。重新打开大页签时会再次核对影像来源与快照，取消、失败或来源变化均保留原记录。[结果列表](../../tests/test_workspace_results.py)只核验相关的分割掩膜，跳过裁剪和去床板的显示层。

### 斜向体绘制的已知风险

一次 macOS 原生测试在反复打开斜向合成 CT 后因图形驱动报告 GPU 超时而退出。独立在 Mesa 软件渲染器中定位到部分边缘像素的射线参数为非有限值，可能让 [VTK 9.5.2 采样循环](https://github.com/Kitware/VTK/blob/v9.5.2/Rendering/VolumeOpenGL2/shaders/raycasterfs.glsl#L270-L310)无法正常终止。现在先丢弃这些无效射线，保留正常射线的采样距离和窗值。[复现测试](../../tests/manual/check_volume_rays.py)仅在隔离的软件渲染器运行。尚未确认这两次现象同因，也未在物理显卡上重复触发超时。

## 4D 重复播放与内存

对同一组 10 期、每期 149 层的公开 4D Lung，分别按顺序、逆序和交替跳转。首次打开后再切换 40 次，每次将三切面使用的完整体积与 Slicer 的对应时相逐体素比较。缓存中保留的时相从 6 期增加到 10 期，重建从 34 次降到 10 次，两种模式的缓存计数同为 894 MiB。该数值不包括视图仍在引用的体积、图形缓冲、解压和绘制中的临时内存。

仅在原有缓存容不下完整循环、而紧凑存储加一份当前浮点网格可以容纳时，桌面端才尝试[按时相缓存 CT](https://github.com/junforge-dev/isotome/blob/1e3d8fcc23a38d4580174b843ca16d33602120e1/tests/test_temporal_cache.py)。每块数据转回 float32 后须逐位一致。小数、负零、超范围值和缺失像素均有保留原值的回归。首次读入要多做一次验证。恢复缓存仍会复核来源，MPR、3D 和定量继续使用完整浮点网格。

在 Slicer 中另用 DCMTK 和分割统计模块计算固定物理球形区域及带阈值的盒形区域。10 期各取两组，保存工作区后再打开复算。40 组的入选体素一致。该样本中 Slicer 给出样本标准差，VoxPlane 给出总体标准差。按各自体素数换算后，两者的差异小于 0.000001 HU。固定物理区域没有跟踪器官运动。

[播放面板](../../tests/test_four_d_qml.py)将目标帧率与三切面更新速度分开。按完整更新的时相计数，等待单个切面、调窗和重复的时钟信号不会增加读数。3D 联动画面可能稍后完成。该速度不代表原始采集频率。

[右侧栏](../../tests/test_right_toolbar_groups.py)在切换时相和连续播放时保留 CT AI 入口，等三切面就绪并暂停后才恢复操作。使用合成 4D CT，将三切面的应答倒序逐个送回。在 240、300、420 像素三种栏宽下，播放工具与时相按钮的纵向位移均从 32 像素降为 0。没有明确 HU 标定的 CT 不显示该入口。

对同一 248,233,515 字节的 7z，单一 LZMA2 固实压缩块在输出第 250 个文件时，输入读取位置从约 237 MiB 降至约 40 MiB。只限制压缩数据读取，保留完整头部读取和多块并行解压。全部 1,490 个文件分别与未压缩输入逐字节比较，通过[归档测试](https://github.com/junforge-dev/isotome/blob/1e3d8fcc23a38d4580174b843ca16d33602120e1/tests/test_local_import.py)检查损坏、中途取消、嵌套和容量超限。

## 截图与本地模型

打开“另存为”后切换工作区，旧截图会失效，避免旧检查的 DICOM 在移出目录保护后被覆盖。直接截图期间换层也会中止保存。快速从 A 翻至 B 再返回 A 时，会等本次帧请求完成才允许粘贴文字或修改测量，防止旧 MTF、FWHM 结果错误沿用。相关回归只在临时合成检查上验证覆盖保护。

截图预览把清除继承文本、缩放、编码及重新解码移到后台。QML 用独立的影像编号读取已解码像素，保存使用相同的编码字节。取消、切换视图和窗口关闭均须丢弃未完成的预览。打开保存对话框期间若有新预览，先前选择的文件不会被覆盖。匿名设置不能清除原片像素内已有的文字。

[截图测试](../../tests/test_screenshot_preview.py)核对预览与保存、JPEG 质量、失败重试和失效的后台结果。用 `QT_QPA_PLATFORM=offscreen .venv/bin/python tests/manual/benchmark_screenshot_preview.py png 4096` 测量固定输入，另测 `jpeg 4096` 与 `png 8192`。每次独立启动进程，检查同版本 Qt 的输出哈希。计时从取得栅格到 QML 图像就绪，记录 5 ms 定时器最大事件间隔，不含窗口抓图、GPU 呈现或写盘。

本地分割在长临时目录下可能只显示退出码 1。真实模型日志与最小用例均指向进程通信地址过长。[Python 多进程监听器](https://github.com/python/cpython/blob/3.12/Lib/multiprocessing/connection.py#L65-L74)会在临时目录下追加文件名，[macOS 的套接字路径](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/sys/un.h#L77)受字节数限制。Isotome 只给受影响的 POSIX 任务创建短链接，实际数据放在所选临时目录中的私有子目录，进程组结束后清理。[回归用例](https://github.com/junforge-dev/isotome/blob/e1db900bb37da6ac083d47221f1fdd8a650bf2c1/tests/test_inference_tempdir.py)覆盖多字节路径、短路径及异常退出。

### 报告和定位线

对比匿名开关下重采样后的截图，校验同层号不同切面、时相和序列的测量与参考图。质控报告包含影像时，在后台读取压缩文件的来源标记，用户切换检查或修改测量后拒绝使用旧结果。直接导出 MPR 参考视图前刷新定位线。长表格检查末页正文和页脚，覆盖三种界面语言及横、竖版式。相关回归见[质控报告](../../tests/test_water_qa_qml.py)、[测量报告](../../tests/test_measurement_report_phases.py)和[参考视图](../../tests/test_mpr_layout.py)。

### 患者编号、机构和来源引用

两套合成 CT、PT 具有相同患者编号、检查和空间坐标，改变签发机构、[限定序列](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_10.15.html)或其中一张的字段。分别核对侧栏分组、同步定位、融合确认和关闭页签后的结果范围。不同机构的相位不能自动组成 4D，缺字段不能把两个明确不同的机构连接起来。

检查 [SEG、SR、GSPS 和三条匿名导出路径](../../tests/test_patient_identity.py)。原始结果保留签发机构信息，换成其他机构后不能作为当前影像的结果导入。两张原图复用同一个 SOP Instance UID 时，导出须拒绝含糊的引用。同一原图的多项测量仍应完整写出。匿名文件重开时检查图像数、像素和编号一致性。相关[内核测试](https://github.com/junforge-dev/isotome/blob/a9e4b5b96a95fa47e6ea4f0e14960754866c202b/tests/test_patient_identity.py)使用合成数据。

[重新定位工作区](../../tests/test_workspace_issuer_relocation.py)时，新格式可核验逐文件内容摘要。旧工作区若没有原始摘要，也没有保存签发机构，只能检查现有影像之间是否一致。整组影像被替换且仍相互一致时，无法仅凭旧记录证明与原片相同。

### 匿名 DICOM 的像素数据边界

用[同批次内的两份多帧影像](../../tests/test_photo_review.py)分别从页签、文件列表和侧栏导出。只在第二份的末帧、索引表或原始像素尾部加入合成标记。另测浮点数据超长、普通像素与浮点像素并存。即使可以正常显示，也必须在写出匿名副本前拦截。检查目标目录原文件、两个来源和选中批次的临时目录。另用正常未压缩与 RLE 文件核对压缩字节不变。[导出对话框](../../tests/test_export_qml.py)应显示具体原因并保留匿名选项。

[未压缩像素](https://dicom.nema.org/medical/dicom/current/output/chtml/part05/chapter_8.html)按整个多帧对象计算长度，兼容旧设备的全零填充。[RLE 段](https://dicom.nema.org/medical/dicom/current/output/chtml/part05/sect_G.3.html)和[头字段](https://dicom.nema.org/medical/dicom/current/output/chtml/part05/sect_G.5.html)逐项核对，另检查[基本](https://dicom.nema.org/medical/dicom/current/output/chtml/part05/sect_A.4.html)与[扩展偏移表](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_C.7.6.3.html)。以上检查不能识别写在图像里的文字和可辨识外观，不能证明旧文件已匿名。

### PACS 所选检查与实际回传

用 [DICOMweb 和 DIMSE 回环服务](../../tests/test_pacs_query_identity.py)保留相同 UID，分别改变查询行、实例清单或回传文件里的患者编号和签发机构。还要检查第一张缺少限定信息、仅末张提供冲突证据的情况。发现冲突时保留原工作区，清理本批下载。重新查询正确记录后应能打开并核对像素。[列表和读屏测试](../../tests/test_pacs_accessibility_qml.py)使用姓名、编号均相同的两组记录。

[Study Root 查询](https://dicom.nema.org/medical/dicom/current/output/chtml/part04/sect_C.6.2.html)将签发机构列为可选项，服务端返回的字段可能不同。两个服务均用合成记录做复测，覆盖 Orthanc、dcm4chee 的查询、导入和取消。任一侧缺编号时，还会检查显示姓名能否与回传文件的任一姓名表示对应。姓名一致不能覆盖明确的编号冲突。双方信息都缺失、资料本身一致地写错，现有技术检查无法确认归属。

## 如何复验

下面的命令适用于 macOS 和已安装的 3D Slicer。使用新建的本地目录和独立进程，测试目录可能包含原始图像、工作区和数据库。请勿提交或公开上传。

```sh
uv sync --locked --group dev
QT_QPA_PLATFORM=offscreen .venv/bin/python tests/run_isolated.py tests/test_patient_identity.py tests/test_workspace_issuer_relocation.py tests/test_pet_workspace_qml.py
mkdir -p build
work=$(mktemp -d "$PWD/build/reading-audit.XXXXXX")
slicer=/Applications/Slicer.app/Contents/MacOS/Slicer
PYTHONPATH=src:tests .venv/bin/python tests/manual/check_slicer_basic.py /Applications/Slicer.app/Contents/bin/PythonSlicer
QT_QPA_PLATFORM=offscreen .venv/bin/python tests/run_isolated.py tests/test_workspace_pending_edits.py tests/test_task_submission.py tests/test_background_checks.py
# 完整体模检查会在临时目录建立约 3 GB 的合成输入，每次只运行一个读取器。
PYTHONPATH=src:tests .venv/bin/python tests/manual/check_slicer_study_grid.py /Applications/Slicer.app/Contents/bin/PythonSlicer
QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software PYTHONPATH=src:tests .venv/bin/python -m pytest -q tests/test_projection_review.py -k spacing_corner --basetemp="$work/dx"
VOXPLANE_SPATIAL_AUDIT="$work/dx" "$slicer" --no-main-window --no-splash --ignore-slicerrc --disable-settings --python-script "$PWD/tests/manual/check_slicer_measurements.py"
PYTHONPATH=src:tests .venv/bin/python tests/manual/check_slicer_long_mpr.py "$work/long-ct"
VOXPLANE_SPATIAL_AUDIT="$work/long-ct" "$slicer" --no-main-window --no-splash --ignore-slicerrc --disable-settings --python-script "$PWD/tests/manual/check_slicer_long_mpr.py"
PYTHONPATH=src:tests .venv/bin/python tests/manual/check_slicer_pet_mip.py "$work/pet-mip"
VOXPLANE_SPATIAL_AUDIT="$work/pet-mip" "$slicer" --no-main-window --no-splash --ignore-slicerrc --disable-settings --python-script "$PWD/tests/manual/check_slicer_pet_mip.py"
PYTHONPATH=src:tests .venv/bin/python -m spatial_audit --output "$work/phantoms"
for script in collect_spatial_slicer validate_slicer_suv
do
  VOXPLANE_SPATIAL_AUDIT="$work/phantoms" "$slicer" --no-main-window --no-splash --ignore-slicerrc --disable-settings --python-script "$PWD/tests/manual/$script.py"
done
PYTHONPATH=src:tests .venv/bin/python -m spatial_audit.compare "$work/phantoms"
PYTHONPATH=src:tests .venv/bin/python -m spatial_audit.anonymous "$work/anonymous"
VOXPLANE_SPATIAL_AUDIT="$work/anonymous" "$slicer" --no-main-window --no-splash --ignore-slicerrc --disable-settings --python-script "$PWD/tests/manual/collect_spatial_slicer.py"
PYTHONPATH=src:tests .venv/bin/python -m spatial_audit.compare "$work/anonymous"
CPR_VALIDATION_ROOT="$work/cpr" .venv/bin/python tests/manual/validate_cpr_slicer.py
CPR_VALIDATION_STAGE=slicer CPR_VALIDATION_ROOT="$work/cpr" "$slicer" --no-main-window --no-splash --ignore-slicerrc --disable-settings --python-script "$PWD/tests/manual/validate_cpr_slicer.py"
CPR_VALIDATION_STAGE=check CPR_VALIDATION_ROOT="$work/cpr" .venv/bin/python tests/manual/validate_cpr_slicer.py
VOXPLANE_TEST_SCREEN=T27qs-20 CPR_VALIDATION_ROOT="$work/cpr" .venv/bin/python tests/manual/validate_volume_slicer.py
VOLUME_VALIDATION_STAGE=slicer CPR_VALIDATION_ROOT="$work/cpr" "$slicer" --no-main-window --no-splash --ignore-slicerrc --disable-settings --python-script "$PWD/tests/manual/validate_volume_slicer.py"
```

1. [2D 多帧](../../tests/manual/check_slicer_basic.py) 检查 US、XA、RF、SC 等 16 组文件，乱序读取后与独立梯度真值及 Slicer 的 GDCM、DCMTK 分别比较。另有 [MTF 和 FWHM 操作回归](../../tests/manual/test_resolution_workflow.py)，核对数值输入、可见结果和翻片恢复。
2. [空间对照](../../tests/spatial_audit/slicer_evidence.py) 的原始结果在 `phantoms/comparison.json`。真实样本可用 `python -m spatial_audit.real manifest.json OUTPUT` 准备，清单为包含 `name`、`paths` 的数组，各路径指向本地 DICOM。用同一个 OUTPUT 收集 Slicer 和比较结果。[增强 MR](../../tests/manual/validate_slicer_enhanced_mr.py) 是单独的解释性检查。
3. [3D 渲染](../../tests/manual/validate_volume_slicer.py) 默认比较两组合成数据。按 [曲面重建验证步骤](cpr-slicer-20261030.md) 加入公开 CTA 可在同一组源数据上复现全部 14 例。Slicer 使用自身 GDCM、预设和离屏 VTK 渲染器，VoxPlane 走原生窗口。匹配平行投影、光照、采样距离，关闭方向标。前景取两图中任一 RGB 通道大于 25 的区域并集。结果写入 `cpr/render-comparison/report.json`。这项验证不覆盖其他显卡或不同的默认相机。
4. [SEG 与 SR 往返](../../tests/manual/check_slicer_roundtrip.py) 的 `sr_gui_loaded` 逐类记录插件结果。即使脚本数值校验成功，也应检查此字段。

## 数据来源

- Hugo, G. D., Weiss, E., Sleeman, W. C., Balik, S., Keall, P. J., Lu, J., & Williamson, J. F. (2016). [Data from 4D Lung Imaging of NSCLC Patients (Version 2)](https://doi.org/10.7937/K9/TCIA.2016.ELN8YGLE). The Cancer Imaging Archive. [数据说明](https://www.cancerimagingarchive.net/collection/4d-lung/)
- Muzi P, Wanner M, & Kinahan P. (2015). [Data From RIDER Lung PET-CT](https://doi.org/10.7937/k9/tcia.2015.ofip7tvm). The Cancer Imaging Archive. [数据说明](https://www.cancerimagingarchive.net/collection/rider-lung-pet-ct/)

这两组数据采用 [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)，通过 [IDC](https://learn.canceridc.dev/data/downloading-data) 获取选定序列。4D 测试将原文件无修改地重新打为 7z。本文只报告汇总数值。

其余参考包括 [NEMA 多帧样本](https://www.pixelmed.com/nemamf.html)、[Enhanced MR](https://github.com/neurolabusc/dcm_qa_enh/tree/58953e7b0150c6b866b2cc2fc2b40366625672dc)、[不同体位 MR](https://github.com/neurolabusc/dcm_qa_decubitus/tree/92cd635dc0a8f971d0e1d4e4ce69efff70fdc04e)、[MPRAGE](https://github.com/neurolabusc/dcm_qa_mprage/tree/733b489fdea90371452014f4c1bbc19a9f5af463)、[Slicer CTACardio](https://github.com/Slicer/Slicer/blob/main/Modules/Scripted/SampleData/SampleData.py) 与 [PyRadiomics v3.1.0](https://github.com/AIM-Harvard/pyradiomics/tree/6a761c4eb01905cfcb1139b0b158547c55edd4df/data)。
