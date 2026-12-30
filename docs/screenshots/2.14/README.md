# VoxPlane 2.14.0 界面和 60 秒演示

[中文视频](https://github.com/junforge-dev/voxplane/raw/v2.14.0/docs/manual-site/voxplane-zh.mp4) · [English video](https://github.com/junforge-dev/voxplane/raw/v2.14.0/docs/manual-site/voxplane-en.mp4) · [应用图集](../README.md)

两段视频各 60 秒，1280 × 720，24 帧每秒，无声。影像来自 VoxPlane 自有窗口的输出。重剪时使用了局部放大、节奏调整和点击提示。时长不表示推理速度。界面中显示的合成数据只用于展示功能。

Both films use application captures with close-ups, edited timing and click indicators. The synthetic results illustrate the workflow. Playback duration does not measure inference time.

| 时间 | 操作 | 素材与许可 |
| --- | --- | --- |
| 0–4 秒 | 轻量阅片与三维体绘制 | 图集的体绘制预设动画 |
| 4–17 秒 | 翻阅 MR、联动三个切面 | Chris Rorden, [dcm_qa_mprage](https://github.com/neurolabusc/dcm_qa_mprage/tree/733b489fdea90371452014f4c1bbc19a9f5af463), [BSD 2-Clause](dcm_qa_mprage-LICENSE.txt)。同一组影像用于三种主题、官网和手册封面 |
| 17–31 秒 | 动态 CT、PET/CT 融合、修改轮廓 | 图集中已有的 4D、融合和分割精修动画片段 |
| 31–36 秒 | 本地分割 | Jakob Wasserthal et al., TotalSegmentator 参考 CT。详见[原始素材和许可](../local-ai/README.md) |
| 36–41 秒 | 肺结节候选 | Armato SG III et al., [LIDC-IDRI, TCIA (2015)](https://doi.org/10.7937/K9/TCIA.2015.LO9QL9SX) 与 Fedorov A et al., [DICOM-LIDC-IDRI-Nodules, TCIA (2018)](https://doi.org/10.7937/TCIA.2018.H7UMFURQ)。[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)。灰阶窗、裁切、放大及模型候选框见[原始记录](../local-ai/README.md) |
| 41–56 秒 | 勾选结果、只选 CT、核对统计值 | 两项合成检查、四个三维掩膜及一项长度。含已关闭页签。图中数值来自实际预检 |
| 56–60 秒 | 片尾 | [1,000 层合成 CT 的首图实测](https://github.com/junforge-dev/voxplane/blob/v2.14.0/docs/performance.md)，独立于演示画面计时 |

[专注阅片](https://github.com/junforge-dev/voxplane/blob/v2.14.0/docs/screenshots/2.14/focus-zh-CN.png) · [Focus view](https://github.com/junforge-dev/voxplane/blob/v2.14.0/docs/screenshots/2.14/focus-en-US.png) · [MR 和三种主题采集](https://github.com/junforge-dev/voxplane/blob/v2.14.0/tests/manual/capture_reader_film.py) · [设置、手册、结果与预检采集](https://github.com/junforge-dev/voxplane/blob/v2.14.0/tests/manual/capture_results.py) · [成片生成脚本](https://github.com/junforge-dev/voxplane/blob/v2.14.0/scripts/render_product_demo.py)

主题截图使用 2.14.0 版 MR 的同一位置。英文和中文分别在对应语言环境采集。示例原始帧和影像不进入应用包。
