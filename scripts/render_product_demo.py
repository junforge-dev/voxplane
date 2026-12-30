"""Render two 60-second silent tours from real VoxPlane application captures.

Use tests/manual/capture_reader_film.py for the MR frame directory and
tests/manual/capture_results.py for the bilingual application screenshots.
Copy reviewed screenshots into docs/screenshots/2.15, then run
.venv/bin/python scripts/render_product_demo.py --frames build/reader-captures/frames
Pass --ffmpeg /path/to/ffmpeg if needed. Pages uses only the reviewed MP4s.
See docs/screenshots/2.15/README.md for credits and license details.
"""
from __future__ import annotations

import argparse
from functools import lru_cache
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor, QFont, QGuiApplication, QImage, QImageReader, QLinearGradient, QPainter,
    QPainterPath, QPen, QRadialGradient,
)
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]
MEDIA = ROOT / "docs/screenshots"
HELP = ROOT / "src/voxplane/qml/assets/help"
FPS = 24
WIDTH, HEIGHT = 1280, 720
# Only a single headline per cut. The full workflow and data credits are next
# to the player so the video stays legible when embedded on a phone.
SHOTS = (
    (4, "volume", "VoxPlane", "VoxPlane"),
    (6, "mr", "逐层阅片", "Read MR\nslices"),
    (7, "mpr", "多平面\n联动", "Linked\nplanes"),
    (4, "phases", "动态 CT", "4D CT"),
    (5, "fusion", "PET/CT\n融合", "PET/CT\nfusion"),
    (5, "edit", "精修轮廓", "Refine\nmasks"),
    (5, "organs", "本地 AI\n分割", "Local AI\nmasks"),
    (5, "review", "复核候选", "Review\ncandidates"),
    (7, "results", "筛选工作区结果", "Select results"),
    (8, "batch", "CT 批量统计", "CT batch statistics"),
    (4, "end", "VoxPlane", "VoxPlane"),
)


def smooth(t):
    t = max(0., min(1., t))
    return t*t*(3 - 2*t)


@lru_cache(maxsize=10)
def photo(path: Path):
    image = QImage(str(path))
    if image.isNull():
        raise ValueError(path)
    return image


def movie(path: Path):
    decoder = QImageReader(str(path))
    frames = []
    for i in range(decoder.imageCount()):
        frame = decoder.read()
        if frame.isNull():
            raise ValueError(f"{path}, frame {i}: {decoder.errorString()}")
        frames.append(frame)
    if not frames:
        raise ValueError(path)
    return frames


def images(key, locale, motion, count):
    """Yield source images and clip rectangles, always in source pixels."""
    language = "en" if locale == "en-US" else ""
    tutorials = HELP / language / "tutorials"
    if key in ("mr", "mpr"):
        length = 96 if key == "mr" else 120
        for i in range(count):
            index = round((length - 1) * min(1., max(0., (i - 10) / (count - 21))))
            source = photo(motion / f"{key}-{index:03d}.png")
            if key == "mr":
                yield source, QRectF(50, 67, 758, 725)
            else:
                yield source, QRectF(source.rect())
    elif key in ("organs", "review"):
        # The review cuts use the historical LIDC-IDRI frame, independent of the live manual.
        frame = photo(tutorials / "organ-segmentation-voxplane-2.8.0.png" if key == "organs"
                      else MEDIA / "2.14" / f"lung-candidate-{language or 'zh'}.png")
        # Show the verified overlay from two planes. Do not imply inference time.
        assert (frame.width(), frame.height()) == (1440, 900)
        cuts = ([(335, 150, 327, 275), (690, 328, 338, 307)] if key == "organs"
                else [(355, 157, 290, 257), (693, 362, 335, 246)])
        for i in range(count):
            yield frame, QRectF(*cuts[int(i >= count * .56)])
    else:
        name, region = {
            "volume": ("volume-presets", (285, 143, 452, 452)),
            "phases": ("4d-playback", (738, 292, 380, 406)),
            "fusion": ("05-pet-ct-fusion", (239, 429, 193, 196)),
            "edit": ("refinement", (266, 225, 249, 319)),
        }[key]
        folder = MEDIA / language if key == "fusion" else tutorials
        version = "2.15.0" if key == "phases" else "2.6.0"
        frames = movie(folder / f"{name}-voxplane-{version}.gif")
        expected = 1456 if key == "phases" else 1100
        if any(frame.width() != expected for frame in frames):
            raise ValueError(f"Review crop of {name}")
        if key == "volume":
            frames = frames[4:]  # The rotation after applying the bone preset.
        elif key == "phases":
            frames *= 2
        elif key == "fusion":
            frames = [frames[i] for i in (0, 1, 2, 5)]  # Same coronal plane.
        for i in range(count):
            yield frames[i * len(frames) // count], QRectF(*region)


def headline(p, text, x, y, size, *, centered=False, limit=1130, color="#f6fbff"):
    font = QFont("Avenir Next" if text.isascii() else "PingFang SC")
    font.setWeight(QFont.Bold if text.isascii() else QFont.DemiBold)
    p.setPen(QColor(color))
    lines = text.splitlines()
    while size >= 60:
        font.setPixelSize(size)
        p.setFont(font)
        metrics = p.fontMetrics()
        if max(metrics.horizontalAdvance(line) for line in lines) <= limit:
            break
        size -= 1
    else:
        raise ValueError(f"Headline no longer fits: {text!r}")
    baseline = y - .5 * ((len(lines)-1)*size*1.17) + (metrics.ascent()-metrics.descent())/2
    for line in lines:
        width = metrics.horizontalAdvance(line)
        p.drawText(QPointF(x - width / 2 if centered else x, baseline), line)
        baseline += 1.17*size


def frame_box(p, image, crop, box, *, radius=0):
    if not QRectF(image.rect()).contains(crop):
        raise ValueError((image.size(), crop))
    scale = min(box.width()/crop.width(), box.height()/crop.height())
    dest = QRectF(0, 0, scale*crop.width(), scale*crop.height())
    dest.moveCenter(box.center())
    p.save()
    if radius:
        path = QPainterPath()
        path.addRoundedRect(dest, radius, radius)
        p.setClipPath(path)
    p.drawImage(dest, image, crop)
    p.restore()
    return dest, scale


def indicator(p, point, elapsed):
    if 0 <= elapsed <= .6:
        p.save()
        radius = 8 + 43*smooth(elapsed/.6)
        p.setOpacity(p.opacity() * (1 - elapsed/.6))
        p.setPen(QPen(QColor("#83ffee"), 5))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(point, radius, radius)
        p.restore()


def result_scene(p, locale, key, text, seconds):
    """Enlarge real controls and measurements instead of shrinking a whole dialog."""
    source = MEDIA / "2.15"
    zh = locale == "zh-CN"
    headline(p, text, 640, 124, 84, centered=True)
    if key == "results":
        step = "review" if seconds < 1.1 else "pick" if seconds < 3.55 else "results"
        screen = photo(source / f"{step}-{locale}.png")
        assert (screen.width(), screen.height()) == (1940, 1500)
        # Logical bounds of a result row, the selection toolbar and the export
        # actions. Keep each separate so a phone never has to show a whole list.
        stages = [
            ((12, 155, 363, 86 if zh else 79), (1.1, 37, 198 if zh else 195)),
            ((8, 111, 262 if zh else 369, 45), (3.55, 145 if zh else 199, 134)),
            ((670 if zh else 632, 695, 292 if zh else 329, 48), (6.15, 723 if zh else 682, 718)),
        ]
        index = 0 if seconds < 2.35 else 1 if seconds < 4.7 else 2
        bounds, (sec, x, y) = stages[index]
        crop = QRectF(*(v*2 for v in bounds))
        box, scale = frame_box(p, screen, crop, QRectF(58, 237, 1164, 315), radius=22)
        indicator(p, box.topLeft() + QPointF(2*x - crop.x(), 2*y - crop.y())*scale, seconds - sec)
        for slot in range(3):
            p.fillRect(QRectF(531 + slot*76, 588, 66, 7), QColor("#78ebd9" if slot == index else "#304a59"))
    else:
        screen = photo(source / f"batch-{locale}.png")
        assert (screen.width(), screen.height()) == (1540, 1280)
        # Switch whole pairs so values never scroll through a cropped number.
        x = 41 if seconds < 4 else 757
        crop = QRectF(x, 768, 703, 111)
        p.save()
        p.setOpacity(.18 + .82*smooth(abs(seconds-4)/.18))
        frame_box(p, screen, crop, QRectF(58, 305, 1164, 202), radius=22)
        p.restore()
        p.fillRect(QRectF(500, 580, 280, 7), QColor("#304a59"))
        p.fillRect(QRectF(500 + 140*smooth((seconds-3.8)/.4), 580, 140, 7), QColor("#78ebd9"))


def draw_clip(p, frame, crop, key, title, logo, t, sec, language):
    # Black picture surround and a soft edge leave the native image colors alone.
    region = QRectF(508, 0, 772, 720)
    if key in ("organs", "review"):
        local = t/.56 if t < .56 else (t-.56)/.44
        inset = smooth(local) * .026
        crop = crop.adjusted(inset*crop.width(), inset*crop.height(), -inset*crop.width(), -inset*crop.height())
    elif key == "volume":
        inset = smooth(t) * 25
        crop = crop.adjusted(inset, inset, -inset, -inset)
    frame_box(p, frame, crop, region)
    fade = QLinearGradient(425, 0, 593, 0)
    fade.setColorAt(0, QColor("#02060a"))
    fade.setColorAt(1, QColor("#00000000"))
    p.fillRect(QRectF(425, 0, 168, HEIGHT), fade)
    offset = 20 * (1-smooth(sec/.45))
    if key == "volume":
        logo.render(p, QRectF(61, 143 + offset, 140, 140))
        headline(p, title, 65, 363 + offset, 100, limit=477)
        headline(p, "轻量 DICOM\n阅片器" if language == "zh" else "Lightweight\nDICOM viewer",
                 68, 514 + offset, 68, limit=449, color="#7be6d9")
    else:
        line_y = 224 if "\n" in title else 263
        p.fillRect(QRectF(71, line_y + offset, 54 + 51*smooth(sec/.6), 8), QColor("#6ce8da"))
        headline(p, title, 65, 367 + offset, 89, limit=432)


def render(language, ffmpeg, output, motion):
    locale = "zh-CN" if language == "zh" else "en-US"
    logo = QSvgRenderer(str(ROOT / "src/voxplane/qml/assets/brand/voxplane-mark.svg"))
    bg = QRadialGradient(30, 390, 530)
    bg.setColorAt(0, QColor("#0a2934"))
    bg.setColorAt(1, QColor("#02060a"))
    end = QRadialGradient(640, 126, 820)
    end.setColorAt(0, QColor("#103644"))
    end.setColorAt(1, QColor("#040e18"))
    canvas = QImage(WIDTH, HEIGHT, QImage.Format_RGB32)
    args = [ffmpeg, "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgra",
            "-s", f"{WIDTH}x{HEIGHT}", "-r", str(FPS), "-i", "-", "-an", "-c:v", "libx264",
            "-threads", "4", "-preset", "slow", "-crf", "22", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            "-metadata", "title=VoxPlane", "-metadata", "comment=Image credits: https://github.com/junforge-dev/voxplane/tree/main/docs/screenshots/2.15",
            str(output)]
    with subprocess.Popen(args, stdin=subprocess.PIPE) as movie:
        for seconds, key, cn, en in SHOTS:
            count = seconds * FPS
            title = cn if language == "zh" else en
            print(output.name, key, flush=True)
            source = None if key in ("end", "results", "batch") else iter(images(key, locale, motion, count))
            for i in range(count):
                t = i / (count - 1)
                p = QPainter(canvas)
                try:
                    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
                    p.fillRect(canvas.rect(), bg if source else end)
                    p.setOpacity(min(1., (i+1)/6 if key != "volume" else 1., (count-i)/6 if key != "end" else 1.))
                    if key == "end":
                        zh = language == "zh"
                        headline(p, "3,600 层 CT" if zh else "3,600 CT slices",
                                 640, 157, 79, centered=True)
                        headline(p, "首图 0.418 秒" if zh else "First image in 0.418 s",
                                 640, 321, 116, centered=True, color="#7be6d9")
                        headline(p, "1.89 GB 文件夹  ·  Apple M5" if zh else "1.89 GB folder  ·  Apple M5",
                                 640, 477, 65, centered=True)
                        headline(p, "合成 CT · 应用已打开 · 6 次中位数" if zh else "Synthetic CT · App open · Median of 6",
                                 640, 571, 60, centered=True)
                    elif source is None:
                        result_scene(p, locale, key, title, i/FPS)
                    else:
                        frame, crop = next(source)
                        draw_clip(p, frame, crop, key, title, logo, t, i/FPS, language)
                finally:
                    p.end()
                movie.stdin.write(canvas.constBits())
    if movie.returncode:
        raise subprocess.CalledProcessError(movie.returncode, args)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--frames", type=Path, default=ROOT / "build/reader-captures/frames")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/manual-site")
    args = parser.parse_args()
    app = QGuiApplication([])
    assert sum(shot[0] for shot in SHOTS) == 60
    args.output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.output) as temp:
        for code in ("zh", "en"):
            render(code, args.ffmpeg, Path(temp) / f"voxplane-{code}.mp4", args.frames)
        for movie in Path(temp).glob("*.mp4"):
            movie.replace(args.output / movie.name)
