"""Render the two 60-second product tours from the published screen recordings.

Authoring only. On a Mac with the project environment and FFmpeg (libx264):
    .venv/bin/python scripts/render_product_demo.py
Pass --ffmpeg /path/to/ffmpeg when it is not on PATH. The Pages build uses the
checked-in MP4s, never Qt or FFmpeg. Review both cuts after changing a recording.
See docs/screenshots/local-ai/README.md for data credits and licensing.
"""
from __future__ import annotations

import argparse
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (
    QColor, QFont, QGuiApplication, QImage, QImageReader, QPainter, QPainterPath, QRadialGradient,
)
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]
MEDIA = ROOT / "docs/screenshots"
FPS = 24
WIDTH, HEIGHT = 1280, 720

# Times in the finished film, followed by the region of the original capture.
# Each shot retains the source aspect ratio. The three AI cuts use public
# reference volumes. Lung radiomics uses a separate, imported DICOM SEG.
SHOTS = [
    (4, "04-volume-presets", (.47, .54, .48), "VoxPlane", "VoxPlane",
     "本地 DICOM 影像工作台", "A local DICOM workspace"),
    (4, "06-zip-drag", (.55, .52, .70), "导入影像", "Open a study",
     "拖入压缩包，\n直接查看 MR 序列。", "Drop a ZIP archive to\nopen an MR series."),
    (6, "11-mpr-layouts", (.58, .52, .81), "多平面重建", "Explore in 3D",
     "切换布局，从三个切面\n和三维视图观察结构。", "Switch between linked\nplanes and a 3D view."),
    (6, "38-segmentation-refinement", (.46, .53, .64), "精修轮廓", "Refine a mask",
     "用画笔调整边界，\n在另外两个切面核对。", "Edit the boundary, then\ncheck the other planes."),
    (4, "03-4d-playback", (.47, .54, .615), "动态 CT", "CT in motion",
     "逐期播放，\n对照三个切面的变化。", "Compare CT phases\nacross three planes."),
    (6, "05-pet-ct-fusion", (.57, .52, .818), "PET/CT 融合", "PET/CT fusion",
     "调整 PET 叠加比例，\n对照同一位置的 CT。", "Adjust the PET overlay\nand compare it with CT."),
    (8, "organ-segmentation", (.608, .52, .78), "本地分割", "Organ masks",
     "用 TotalSegmentator\n分割肝、脾和双肾。", "Use TotalSegmentator\nto outline the liver,\nspleen and kidneys."),
    (7, "lung-nodule", (.608, .52, .78), "复核候选", "Review a finding",
     "在局部 CT 上复核\nMONAI 标出的候选框。", "Check a MONAI nodule\ncandidate in a cropped\nchest CT."),
    (8, "lung-radiomics", (.608, .52, .78), "影像组学", "Radiomics",
     "导入 DICOM SEG 轮廓，\n提取 14 项指标，\n可导出为 CSV。", "Import a DICOM SEG\nmask and extract 14\nfeatures for CSV export."),
    (4, "72-workspace", (.5, .5, 1.), "保存进度", "Save your work",
     "保留原始影像，\n下次打开工作区继续。", "Keep the source files\nand reopen your saved\nworkspace later."),
    (3, None, None, "VoxPlane", "VoxPlane", "macOS   /   Windows", "macOS   /   Windows"),
]


def frames(key, language, count):
    if key is None:
        for _ in range(count):
            yield None
        return
    if key in {"organ-segmentation", "lung-nodule", "lung-radiomics"}:
        directory = "zh-CN" if language == "zh" else "en-US"
        path = MEDIA / "local-ai" / directory / f"{key}.gif"
    else:
        ext = "png" if key == "72-workspace" else "gif"
        path = MEDIA / ("en" if language == "en" else "") / f"{key}-voxplane-2.6.0.{ext}"
    reader = QImageReader(str(path))
    source = []
    time = 0
    for frame in range(reader.imageCount()):
        image = reader.read()
        if image.isNull():
            raise ValueError(f"{path} frame {frame}: {reader.errorString()}")
        if key == "04-volume-presets" and frame < 4:
            continue  # Start with the rotation.
        time += max(1, reader.nextImageDelay())
        source.append((time, image))
    if not source:
        raise ValueError(path)
    if key == "03-4d-playback":
        source += [(time + t, image) for t, image in source]
    index = 0
    for n in range(count):
        while n * source[-1][0] >= count * source[index][0]:
            index += 1
        yield source[index][1]


def label(p, x, y, text, size, color, weight=QFont.Medium, *, center=False):
    font = QFont("PingFang SC" if not text.isascii() else "Avenir Next")
    font.setPixelSize(size)
    font.setWeight(weight)
    p.setFont(font)
    p.setPen(QColor(color))
    for line in text.splitlines():
        width = p.fontMetrics().horizontalAdvance(line)
        if not center and x + width > 453:
            raise ValueError(f"Line too long: {line}")
        p.drawText(round(x - width / 2) if center else x, y, line)
        y += round(size * 1.48)


def render(language, ffmpeg, output):
    logo = QSvgRenderer(str(ROOT / "src/voxplane/qml/assets/brand/voxplane-mark.svg"))
    bg = QRadialGradient(1140, 50, 1180)
    bg.setColorAt(0, QColor("#153f50"))
    bg.setColorAt(1, QColor("#071320"))
    canvas = QImage(WIDTH, HEIGHT, QImage.Format_RGB32)
    zh = language == "zh"
    args = [ffmpeg, "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgra",
            "-s", f"{WIDTH}x{HEIGHT}", "-r", str(FPS), "-i", "-", "-an", "-c:v", "libx264",
            "-threads", "4", "-preset", "slow", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            "-metadata", "title=VoxPlane", "-metadata", "comment=Image credits: https://github.com/junforge-dev/voxplane/tree/main/docs/screenshots/local-ai",
            str(output)]
    with subprocess.Popen(args, stdin=subprocess.PIPE) as movie:
        for number, (seconds, key, region, cn, en, cn_detail, en_detail) in enumerate(SHOTS):
            count = seconds * FPS
            print(output.name, key or "outro", flush=True)
            for i, frame in enumerate(frames(key, language, count)):
                t = i / (count - 1)
                ease = t*t*(3 - 2*t)
                p = QPainter(canvas)
                try:
                    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
                    p.fillRect(canvas.rect(), bg)
                    p.setOpacity(min(1, (i+1)/7, (count-i)/7) if key else min(1, (i+1)/9))
                    if key is None:
                        logo.render(p, QRectF(553, 133, 174, 174))
                        label(p, 640, 390, "VoxPlane", 76, "white", QFont.Bold, center=True)
                        label(p, 640, 467, en_detail, 30, "#85e6e1", center=True)
                        label(p, 640, 585, "junforge-dev.github.io/voxplane", 24, "#c3dae2", center=True)
                    else:
                        if number:
                            logo.render(p, QRectF(46, 53, 54, 54))
                            label(p, 108, 90, "VoxPlane", 25, "white", QFont.DemiBold)
                            label(p, 52, 247, f"{number:02}   /   09", 22, "#77e1d8")
                        else:
                            logo.render(p, QRectF(40, 135, 125, 125))
                        label(p, 50, 328, cn if zh else en, 68 if not number else 46, "white", QFont.Bold)
                        label(p, 53, 402, cn_detail if zh else en_detail, 27, "#c3dae2")
                        if 6 <= number <= 8:
                            label(p, 53, 581, "演示已缩短等待时间" if zh else "Wait times shortened", 20, "#77e1d8")
                        cx, cy, w = region
                        scale = frame.width() * w
                        # Keep tool positions steady and avoid re-encoding moving UI text.
                        w = scale if number else scale * (1 - .13 * ease)
                        h = min(frame.height(), scale * .79) * w / scale
                        source = QRectF(max(0, min(frame.width() - w, frame.width()*cx - w/2)),
                                        max(0, min(frame.height() - h, frame.height()*cy - h/2)), w, h)
                        dest = QRectF(457, 360 - 390*h/w, 780, 780*h/w)
                        clip = QPainterPath()
                        clip.addRoundedRect(dest, 12, 12)
                        p.setClipPath(clip)
                        p.drawImage(dest, frame, source)
                        p.setClipping(False)
                        if number:
                            for marker in range(9):
                                x = 54 + marker*39
                                p.fillRect(x, 650, 32, 4, QColor("#355567"))
                                fill = min(1, max(0, number-1 + t - marker))
                                p.fillRect(x, 650, round(32*fill), 4, QColor("#73e6d4"))
                finally:
                    p.end()
                movie.stdin.write(canvas.constBits())
    if movie.returncode:
        raise subprocess.CalledProcessError(movie.returncode, args)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    app = QGuiApplication([])
    assert sum(shot[0] for shot in SHOTS) == 60
    site = ROOT / "docs/manual-site"
    with TemporaryDirectory(dir=site) as temp:
        for code in ("zh", "en"):
            render(code, args.ffmpeg, Path(temp) / f"voxplane-{code}.mp4")
        for movie in Path(temp).glob("*.mp4"):
            movie.replace(site / movie.name)
