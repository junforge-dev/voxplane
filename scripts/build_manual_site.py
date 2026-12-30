"""Build the product website and manual from the desktop app's content."""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import re
import runpy
import shutil
import struct
from collections import defaultdict
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from statistics import median
from urllib.parse import quote
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image, ImageSequence


ROOT = Path(__file__).resolve().parents[1]
# Pages uses the same pure index as the desktop manual. Importing the desktop
# package would also register translations and require the imaging kernel.
_index = runpy.run_path(str(ROOT / "src/voxplane/core/manual_index.py"))
chapter_neighbors = _index["chapter_neighbors"]
section_id = _index["section_id"]
section_records = _index["section_records"]

ASSETS = ROOT / "src/voxplane/qml/assets"
HELP = ASSETS / "help"
SITE = ROOT / "docs/manual-site"
OFFLINE_ARCHIVE = "VoxPlane-manual.zip"
SCREENS = ROOT / "docs/screenshots"
PRODUCT_SCREENSHOTS = {}
# Reuse the manual's original media. Never fall back to the other language.
for language, pack in (("", "zh-CN"), ("en", "en-US")):
    gallery, guide = SCREENS / language, HELP / language
    for asset, source in {
        "feature-4d.gif": guide / "tutorials/4d-playback-voxplane-2.15.0.gif",
        "feature-ai-segmentation.gif": guide / "tutorials/ai-workflow-voxplane-2.6.0.gif",
        "feature-ai-segmentation.png": gallery / "48-ai-complete-voxplane-2.6.0.png",
        "feature-ai-settings.png": SCREENS / f"2.15/ai-settings-{pack}.png",
        "feature-analysis.gif": guide / "tutorials/refinement-voxplane-2.6.0.gif",
        "feature-batch.png": SCREENS / f"2.15/batch-{pack}.png",
        "feature-cpr-reference.png": guide / "cpr-reference-voxplane-2.6.0.png",
        "feature-dimse-import.gif": guide / "tutorials/pacs-dimse-voxplane-2.6.0.gif",
        "feature-dimse-import.png": gallery / "52-dimse-import-voxplane-2.6.0.png",
        "feature-dimse-settings.png": guide / "pacs-dimse-settings-voxplane-2.6.0.png",
        "feature-document-gsps.png": SCREENS / f"2.10/gsps-{pack}.png",
        "feature-document-sr.png": SCREENS / f"2.10/sr-{pack}.png",
        "feature-focus.gif": guide / "tutorials/focus-view-voxplane-2.6.0.gif",
        "feature-focus.png": gallery / "54-focus-view-voxplane-2.6.0.png",
        "feature-fusion.png": gallery / "05-pet-ct-fusion-voxplane-2.6.0.png",
        "feature-lung-nodule.png": guide / "tutorials/lung-nodule-voxplane-2.15.0.png",
        "feature-lung-radiomics.png": guide / "tutorials/lung-radiomics-voxplane-2.15.0.png",
        "feature-measurements.png": guide / "measurement-voxplane-2.6.0.png",
        "feature-mr-reading.png": gallery / "07-mr-reading-voxplane-2.6.0.png",
        "feature-mtf.png": gallery / "67-mtf-analysis-voxplane-2.6.0.png",
        "feature-organ-segmentation.png": guide / "tutorials/organ-segmentation-voxplane-2.8.0.png",
        "feature-pacs.png": gallery / "16-pacs-browser-voxplane-2.6.0.png",
        "feature-results.png": SCREENS / f"2.15/results-{pack}.png",
        "feature-theme-dark.png": SCREENS / f"2.15/reader-dark-{pack}.png",
        "feature-theme-graphite.png": SCREENS / f"2.15/reader-graphite-{pack}.png",
        "feature-theme-light.png": SCREENS / f"2.15/reader-light-{pack}.png",
        "feature-toolbar.gif": guide / "tutorials/toolbar-customization-voxplane-2.6.0.gif",
        "feature-toolbar.png": gallery / "53-toolbar-customization-voxplane-2.6.0.png",
        "feature-water-qa.png": guide / "water-qa-voxplane-2.6.0.png",
        "feature-window-favorites.png": guide / "window-favorites-voxplane-2.6.0.png",
        "feature-workspace-overview.png": gallery / "69-workspace-home-voxplane-2.6.0.png",
        "feature-zip-drag.gif": guide / "tutorials/zip-import-voxplane-2.6.0.gif",
        "feature-zip-drop.png": gallery / "35-zip-drop-voxplane-2.6.0.png",
        "hero-mpr.png": SCREENS / f"2.15/focus-{pack}.png",
        "hero-volume.png": guide / "tutorials/volume-presets-voxplane-2.6.0.png",
    }.items():
        PRODUCT_SCREENSHOTS["en-" + asset if language else asset] = source
PRODUCT_IMAGE_WIDTHS = (320, 480, 640, 960, 1600)
PRODUCT_IMAGE_SIZES = {
    "hero": "(max-width: 940px) calc(100vw - 48px), (max-width: 1536px) 53vw, 810px",
    "half": "(max-width: 620px) calc(100vw - 48px), (max-width: 1536px) 44vw, 700px",
    "third": "(max-width: 620px) calc(100vw - 48px), (max-width: 1536px) 28vw, 450px",
    "wide": "(max-width: 1536px) calc(100vw - 48px), 1400px",
}
LANGUAGES = {
    "zh": {"pack": "zh-CN", "name": "简体中文", "search": "搜索章节与正文", "menu": "目录", "site": "操作手册", "home": "手册首页", "related": "相关章节", "shortcuts": "快捷键", "figure": "示意图", "examples": ("CT 示例", "PET 示例"), "repo": "GitHub 仓库"},
    "en": {"pack": "en-US", "name": "English", "search": "Search chapters and content", "menu": "Contents", "site": "Manual", "home": "Manual home", "related": "Related chapters", "shortcuts": "Shortcuts", "figure": "Diagram", "examples": ("CT example", "PET example"), "repo": "GitHub repository"},
}


def versioned_url(url: str, source: Path) -> str:
    """Keep cached site assets in sync with their content."""
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:12]
    return f"{url}?v={digest}"


def site_asset(prefix: str, name: str) -> str:
    return versioned_url(f"{prefix}assets/{name}", SITE / name)


def product_image_asset(prefix: str, name: str) -> str:
    return versioned_url(f"{prefix}assets/{name}", PRODUCT_SCREENSHOTS[name])


def product_image_size(name: str) -> str:
    """Reserve screenshot space before lazy loading, keeping section anchors stable."""
    return image_size(PRODUCT_SCREENSHOTS[name])


@lru_cache(maxsize=512)
def encode_webp(source: Path, source_digest: str, width: int) -> bytes:
    """Cache by source content, preserving GIF timing and composited frames.

    These are website previews only; full-resolution source files stay unchanged.
    Animated previews minimize redundant keyframes and allow lossless regions
    at the same quality setting; frame durations and loop count stay intact.
    """
    with Image.open(source) as image:
        color_profile = image.info.get("icc_profile")
        target_width = min(width, image.width)
        size = (target_width, max(1, round(image.height * target_width / image.width)))
        frames, durations = [], []
        for frame in ImageSequence.Iterator(image):
            frames.append(frame.convert("RGBA").resize(size, Image.Resampling.LANCZOS))
            durations.append(frame.info.get("duration", 100))
        output = BytesIO()
        animation = dict(save_all=True, append_images=frames[1:], duration=durations,
                         loop=image.info.get("loop", 0), minimize_size=True,
                         allow_mixed=True) if len(frames) > 1 else {}
        color_options = {"icc_profile": color_profile} if color_profile else {}
        frames[0].save(output, format="WEBP", quality=82, method=6, **animation, **color_options)
        return output.getvalue()


def product_image_variants(name: str) -> list[tuple[int, str, bytes]]:
    source = PRODUCT_SCREENSHOTS[name]
    source_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    with Image.open(source) as image:
        widths = sorted({min(width, image.width) for width in PRODUCT_IMAGE_WIDTHS})
    stem = Path(name).stem + ("-animated" if name.endswith(".gif") else "")
    return [(width, f"{stem}-{width}.webp", encode_webp(source, source_digest, width))
            for width in widths]


def product_image_sources(prefix: str, name: str) -> list[tuple[int, str]]:
    return [(width, f"{prefix}assets/{filename}?v={hashlib.sha256(data).hexdigest()[:12]}")
            for width, filename, data in product_image_variants(name)]


def format_srcset(sources: list[tuple[int, str]]) -> str:
    return ", ".join(f"{url} {width}w" for width, url in sources)


def product_image_attributes(prefix: str, name: str, layout: str = "half") -> str:
    sources = product_image_sources(prefix, name)
    srcset = format_srcset(sources)
    return (f'src="{sources[-1][1]}" srcset="{srcset}" '
            f'sizes="{PRODUCT_IMAGE_SIZES[layout]}" decoding="async"')


def image_size(path: Path) -> str:
    with path.open("rb") as source:
        header = source.read(24)
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        width, height = struct.unpack(">II", header[16:24])
    elif header[:6] in (b"GIF87a", b"GIF89a"):
        width, height = struct.unpack("<HH", header[6:10])
    else:
        raise ValueError(f"Unsupported screenshot format: {path}")
    return f'width="{width}" height="{height}"'


def load_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def escape(value: object) -> str:
    return html.escape(str(value), quote=True)


def rich(value: str) -> str:
    """Match the desktop manual's limited emphasis syntax; never trust HTML."""
    parts = re.split(r"(\*\*[^\n*]+\*\*|`[^\n`]+`)", value)
    return "".join(
        "<strong>" + escape(part[2:-2]) + "</strong>" if part.startswith("**") and part.endswith("**")
        else "<strong>" + escape(part[1:-1]) + "</strong>" if part.startswith("`") and part.endswith("`")
        else escape(part).replace("\n", "<br>")
        for part in parts
    )


def paragraphs(value: str) -> str:
    return "".join(f"<p>{rich(part)}</p>" for part in re.split(r"\n\s*\n", value) if part.strip())


def chapter_search(chapter: dict, messages: dict[str, str]) -> str:
    prefix = f'manual.{chapter["id"]}.'
    parts = [messages[prefix + "title"], messages[prefix + "summary"]]
    for index, section in enumerate(chapter["sections"]):
        key = section.get("messageId", prefix + f"section{index}")
        parts.extend(messages[key + suffix] for suffix in (".title", ".body"))
    for item in chapter.get("shortcuts", []):
        parts.extend((item["keys"], item["mac"]))
    return " ".join(parts).lower()


def search_payload(chapters: list[dict], messages: dict[str, str]) -> str:
    localized = []
    for chapter in chapters:
        prefix = f'manual.{chapter["id"]}.'
        sections = []
        for index, section in enumerate(chapter['sections']):
            key = section.get('messageId', prefix + f'section{index}')
            sections.append(dict(section, title=messages[key + '.title'], body=messages[key + '.body']))
        localized.append(dict(chapter, title=messages[prefix + 'title'], sections=sections))
    data = json.dumps(section_records(localized), ensure_ascii=False)
    for char in '<>&':
        data = data.replace(char, f'\\u{ord(char):04x}')
    return '<script id="manual-index" type="application/json">' + data + '</script>'


def search_results(messages: dict[str, str]) -> str:
    return (f'<div id="search-results" hidden><p class="search-status" role="status" aria-live="polite" '
            f'data-empty="{escape(messages["manual.reader.noResults"])}" '
            f'data-more="{escape(messages["manual.reader.moreResults"])}"></p>'
            '<div class="search-matches"></div><a class="search-help" href="faq.html" hidden>'
            + escape(messages['manual.faq.title']) + '</a></div>')


def tutorial(item: dict, code: str) -> str:
    # The site keeps stable names even when a new recording replaces its source.
    stem = f'../assets/tutorials/{code}-{item["name"]}'
    still = versioned_url(f"{stem}.png", HELP / item["posters"][code])
    animation = versioned_url(f"{stem}.gif", HELP / item["sources"][code])
    caption = item["captions"][code]
    if code == "en" and item.get("chinese_ui"):
        caption += " Recorded with the Chinese interface; follow the steps above in English."
    if item.get("chinese_ui"):
        caption += (" 录屏中的工具位置可能与当前版本不同，请以本页文字步骤为准。" if code == "zh"
                    else " Tool positions may differ from the current version; follow the written steps on this page.")
    play, stop = (("播放演示", "停止并返回静态图") if code == "zh" else ("Play demo", "Stop and show still image"))
    full = "查看完整动图" if code == "zh" else "Open full animation"
    # The GIF is not requested until the reader explicitly starts it.
    return (f'<figure class="tutorial"><img src="{still}" '
            f'data-still="{still}" data-animation="{animation}" '
            f'{image_size(HELP / item["posters"][code])} alt="{escape(caption)}" loading="lazy">'
            f'<figcaption>{escape(caption)}</figcaption><div class="tutorial-controls">'
            f'<button type="button" hidden aria-pressed="false" data-play="{play}" data-stop="{stop}">{play}</button>'
            f'<a href="{animation}" target="_blank" rel="noopener">{full}</a>'
            '</div></figure>')


def icon(name: str) -> str:
    return f'<img src="../assets/icons/{escape(name)}.svg" alt="" aria-hidden="true">'


def site_header(code: str, section: str, chapter_id: str | None = None, *, offline=False) -> str:
    """Keep navigation identical across the product site and both manual views."""
    prefix = "../" if section == "manual" or code == "en" else ""
    home = prefix + ("index.html" if code == "zh" else "en-us/index.html")
    manual = prefix + ("zh/index.html" if code == "zh" else "en/index.html")
    if section == "manual":
        other = "en" if code == "zh" else "zh"
        alternate = f"../{other}/{escape(chapter_id or 'index')}.html"
    else:
        alternate = prefix + ("en-us/index.html" if code == "zh" else "index.html")
    gallery = home.replace("index.html", "features.html")
    if section == "gallery":
        alternate = alternate.replace("index.html", "features.html")
    labels = {
        "zh": ("功能", "操作手册", "English", "主导航", "目录"),
        "en": ("Features", "Manual", "简体中文", "Main navigation", "Contents"),
    }[code]
    menu = (f'<button type="button" class="menu-toggle" aria-label="{labels[4]}" '
            'aria-expanded="false" aria-controls="sidebar"><span></span><span></span><span></span></button>'
            if chapter_id else "")
    active = ' aria-current="page"' if section == "gallery" else ""
    features = f'<a class="site-nav-features" href="{gallery}"{active}>{labels[0]}</a>'
    if section == "timings":
        alternate = alternate.replace("index.html", "performance.html")
    if section in ("product", "gallery", "timings"):
        target = "#performance" if section == "product" else f"{home}#performance"
        features = f'<a class="site-nav-bench" href="{target}">{"性能" if code == "zh" else "Speed"}</a>' + features
    if offline:
        home = manual
        features = ""
    active_manual = ' class="is-active" aria-current="location"' if section == "manual" else ""
    current_brand = ' aria-current="page"' if section == "product" else ""
    return (f'<header class="site-header"><div class="site-header-inner">{menu}'
            f'<a class="site-brand" href="{home}" aria-label="VoxPlane"{current_brand}><img src="{prefix}assets/voxplane-mark.svg" alt=""><span>VoxPlane</span></a>'
            f'<nav class="site-nav" aria-label="{labels[3]}">'
            f'{features}'
            f'<a{active_manual} href="{manual}">{labels[1]}</a>'
            '<a class="site-nav-github" href="https://github.com/junforge-dev/voxplane">GitHub</a>'
            f'<a class="site-nav-language" href="{alternate}" lang="{"en-US" if code == "zh" else "zh-CN"}">{labels[2]}</a>'
            '</nav></div></header>')


def figure(kind: str, messages: dict[str, str], language: dict[str, str]) -> str:
    """Portable manual diagrams matching the offline illustrations."""
    if kind == "segmentation":
        labels = [messages[f"text.{n}"] for n in ("0928", "0929", "0930", "0931", "0932", "0933", "0934")]
        drawing = '<path d="M80 86h180v100H80zM130 40h180v100H130zM80 86l50-46m130 46 50-46m-50 146 50-46" fill="none" stroke="#ef77e3" stroke-width="2"/>'
        coordinates = [(130, 208), (10, 135), (270, 30), (400, 67), (400, 102), (400, 137), (400, 172)]
    elif kind == "voi":
        labels = [messages[f"text.{n}"] for n in ("0935", "0936", "0937", "0938", "0939")]
        drawing = '<circle cx="130" cy="110" r="65" fill="none" stroke="#ef77e3" stroke-width="2"/><path d="M130 110h65" stroke="#61d7eb" stroke-width="2"/><ellipse cx="385" cy="110" rx="70" ry="40" fill="none" stroke="#61d7eb" stroke-width="2"/><circle cx="625" cy="95" r="62" fill="none" stroke="#ef77e3" stroke-width="2"/><circle cx="625" cy="95" r="32" fill="none" stroke="#61d7eb" stroke-width="2"/>'
        coordinates = [(75, 25), (140, 102), (50, 203), (310, 203), (520, 203)]
    elif kind == "point-mtf":
        labels = [messages[f'manual.point-mtf.diagram{i}'] for i in range(5)]
        drawing = '<rect x="46" y="30" width="225" height="160" fill="none" stroke="#c4d2de" stroke-dasharray="6 4"/><rect x="68" y="45" width="180" height="130" fill="#53677a"/><rect x="98" y="67" width="120" height="86" fill="#111c26"/><rect x="92" y="63" width="132" height="94" fill="#61d7eb" fill-opacity=".15" stroke="#61d7eb"/><rect x="114" y="79" width="88" height="62" fill="#61d7eb" fill-opacity=".3"/><path d="M150 110h16m-8-8v16" stroke="#fff" stroke-width="2"/>'
        legend = ''.join(f'<li>{escape(label)}</li>' for label in labels)
        return (f'<div class="figure mtf-figure" role="img" aria-label="{escape(language["figure"])}">'
                f'<svg viewBox="0 0 300 220" aria-hidden="true" xmlns="http://www.w3.org/2000/svg">{drawing}</svg>'
                f'<ul>{legend}</ul></div>')
    else:
        raise ValueError(f"Unknown manual diagram: {kind}")
    text = "".join(f'<text x="{x}" y="{y}">{escape(label)}</text>' for label, (x, y) in zip(labels, coordinates))
    return f'<div class="figure" role="img" aria-label="{escape(language["figure"])}"><svg viewBox="0 0 760 220" xmlns="http://www.w3.org/2000/svg">{drawing}<g fill="#d8e4ed" font-size="13" font-family="system-ui,sans-serif">{text}</g></svg></div>'


def render_chapter(chapter: dict, messages: dict[str, str], language: dict[str, str], titles: dict[str, str], aliases: dict) -> str:
    chapter_id = chapter["id"]
    prefix = f"manual.{chapter_id}."
    title = messages[prefix + "title"]
    summary = messages[prefix + "summary"]
    category_title = messages["manual.category." + chapter["category"]]
    breadcrumb_middle = (f'<span aria-hidden="true">/</span><span>{escape(category_title)}</span>'
                         if category_title != title else "")
    content = [f'<nav class="breadcrumbs" aria-label="Breadcrumb"><a href="index.html">{escape(language["home"])}</a>{breadcrumb_middle}<span aria-hidden="true">/</span><span>{escape(title)}</span></nav>',
               f'<h1>{escape(title)}</h1>',
               f'<p class="summary">{escape(summary)}</p>']
    context = []
    for field in ('prerequisites', 'outcome'):
        if chapter.get(field):
            context.append(f'<div><h2>{escape(messages["manual.reader." + field])}</h2>{paragraphs(messages[prefix + field])}</div>')
    if context:
        content.append('<div class="chapter-context">' + ''.join(context) + '</div>')
    if chapter.get("shortcuts"):
        chips = []
        for index, item in enumerate(chapter["shortcuts"]):
            label = messages[item.get("messageId", prefix + f"shortcut{index}")]
            chips.append(f'<span class="shortcut"><span>{escape(label)}</span><span>Windows <kbd>{escape(item["keys"])}</kbd></span><span>macOS <kbd>{escape(item["mac"])}</kbd></span></span>')
        content.append(f'<div class="shortcuts" aria-label="{escape(language["shortcuts"])}">{"".join(chips)}</div>')
    images = [chapter["example"]] if "example" in chapter else chapter.get("examples", [])
    images = [name for name in images if not name.endswith(".gif")]
    if images:
        cards = []
        for index, image in enumerate(images):
            # The English screenshots are maintained separately in the same help bundle.
            folder = "en/" if language["pack"] == "en-US" else ""
            label = language["examples"][index] if len(images) > 1 else messages.get(prefix + "caption", title)
            cards.append(f'<figure><a href="../assets/help/{folder}{escape(image)}" target="_blank" rel="noopener"><img src="../assets/help/{folder}{escape(image)}" {image_size(HELP / folder / image)} alt="{escape(label)}" loading="lazy"></a><figcaption>{escape(label)}</figcaption></figure>')
        content.append(f'<div class="examples">{"".join(cards)}</div>')
    if chapter.get("figure"):
        content.append(figure(chapter["figure"], messages, language))
    chapter_tutorials = [item for item in load_json(HELP / "tutorials.json") if item["chapter"] == chapter_id]
    for index, section in enumerate(chapter["sections"]):
        key = section.get("messageId", prefix + f"section{index}")
        css = "step important" if section.get("important") else "step"
        code = "zh" if language["pack"] == "zh-CN" else "en"
        notice = ('<p class="notice-label">' + ("重要提示" if code == "zh" else "Important") + '</p>'
                  if section.get("important") else "")
        demos = "".join(tutorial(item, code) for item in chapter_tutorials if item["section"] == key)
        content.append(f'<section class="{css}" id="{escape(section_id(section, index))}">{notice}<h2>{escape(messages[key + ".title"])}</h2>{paragraphs(messages[key + ".body"])}{demos}</section>')
    if chapter.get('references'):
        links = ''.join(f'<li><a href="{escape(item["url"])}" target="_blank" rel="noopener">{escape(item["title"])}</a></li>' for item in chapter['references'])
        content.append(f'<nav class="references"><h2>{escape(messages["manual.reader.references"])}</h2><ul>{links}</ul></nav>')
    if chapter.get("related"):
        links = []
        for related in chapter["related"]:
            alias = aliases.get(related)
            target = (f'{alias["chapter"]}.html#step-{alias["section"] + 1}' if alias
                      else f"{related}.html")
            label = messages.get(f"manual.{related}.title", titles.get(related, related))
            links.append(f'<a href="{escape(target)}">{escape(label)} <span aria-hidden="true">↗</span></a>')
        content.append(f'<nav class="related" aria-label="{escape(language["related"])}"><h2>{escape(language["related"])}</h2><div>{"".join(links)}</div></nav>')
    return "\n".join(content)


def render_page(chapter: dict, categories: list[dict], chapters: list[dict], messages: dict[str, str], code: str, aliases: dict, *, offline=False) -> str:
    language = LANGUAGES[code]
    titles = {item["id"]: messages[f'manual.{item["id"]}.title'] for item in chapters}
    groups = []
    for category in categories:
        links = []
        for item in chapters:
            if item["category"] != category["id"]:
                continue
            selected = ' aria-current="page" class="selected"' if item["id"] == chapter["id"] else ""
            searchable = chapter_search(item, messages)
            links.append(f'<a href="{escape(item["id"])}.html"{selected} data-search="{escape(searchable.lower())}">{escape(titles[item["id"]])}</a>')
        groups.append(f'<section class="nav-group"><h2>{escape(messages["manual.category." + category["id"]])}</h2>{"".join(links)}</section>')
    title = titles[chapter["id"]]
    nav = "\n".join(groups)
    article = render_chapter(chapter, messages, language, titles, aliases)
    neighbors = chapter_neighbors(chapters, chapter['id'])
    links = ''.join(f'<a href="{target}.html" rel="{rel}"><span>{escape(messages["manual.reader." + label])}</span><strong>{escape(titles[target])}</strong></a>'
                    for target, rel, label in zip(neighbors, ('prev','next'), ('previous','next')) if target)
    article += '<nav class="chapter-pagination">' + links + '</nav>'
    header = site_header(code, "manual", chapter["id"], offline=offline)
    outline_links = []
    for index, section in enumerate(chapter["sections"]):
        key = section.get("messageId", f'manual.{chapter["id"]}.section{index}')
        outline_links.append(f'<a href="#{escape(section_id(section, index))}">{escape(messages[key + ".title"])}</a>')
    outline = "".join(outline_links)
    compact_outline = f'<details class="compact-outline"><summary>{"本页内容 · 点击展开" if code == "zh" else "On this page"}</summary><nav>{outline}</nav></details>'
    summary_html = '<p class="summary">' + escape(messages[f'manual.{chapter["id"]}.summary']) + '</p>'
    article = article.replace(summary_html, summary_html + compact_outline, 1)
    return f'''<!doctype html>
<html lang="{language["pack"]}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="description" content="{escape(messages[f'manual.{chapter["id"]}.summary'])}">
<title>{escape(title)} · VoxPlane {escape(language["site"])}</title>
<link rel="icon" href="../assets/voxplane-mark.svg" type="image/svg+xml"><link rel="stylesheet" href="{site_asset('../', 'site-shell.css')}"><link rel="stylesheet" href="{site_asset('../', 'manual.css')}">
<link rel="alternate" hreflang="zh-CN" href="../zh/{escape(chapter["id"])}.html"><link rel="alternate" hreflang="en-US" href="../en/{escape(chapter["id"])}.html">
</head><body>{header}
<div class="layout"><aside id="sidebar" class="sidebar"><div class="search"><label class="sr-only" for="manual-search">{escape(language["search"])}</label><input id="manual-search" type="search" placeholder="{escape(language["search"])}" autocomplete="off"></div><a class="sidebar-home" href="index.html">{escape(language["home"])}</a>{search_results(messages)}<nav aria-label="{escape(language["menu"])}">{nav}</nav><p class="no-results" hidden>{'没有匹配的章节' if code == 'zh' else 'No matching chapters'}</p></aside>
<main id="content"><div class="reading-layout"><article>{article}</article><aside class="page-outline"><h2>{'本页内容' if code == 'zh' else 'On this page'}</h2><nav>{outline}</nav></aside></div><footer>VoxPlane · <a href="https://github.com/junforge-dev/voxplane">GitHub</a></footer></main></div>
{search_payload(chapters, messages)}<script src="{site_asset('../', 'manual.js')}" defer></script></body></html>'''


def render_landing(categories: list[dict], chapters: list[dict], messages: dict[str, str], code: str, *, offline=False) -> str:
    language = LANGUAGES[code]
    heading = "操作手册" if code == "zh" else "Manual"
    description = ("从导入影像到测量、分割、本地 AI 病灶与影像组学分析及导出，按任务查找操作步骤。" if code == "zh"
                   else "Find practical steps for importing, viewing, measuring, segmenting, running local AI lesion analysis and radiomics, and exporting medical images.")
    header = site_header(code, "manual", offline=offline)
    download = ""
    if not offline:
        label, hint = (("下载完整离线手册（ZIP）", "包含中英文操作动画。解压后打开 index.html。")
                       if code == "zh" else
                       ("Download offline manual (ZIP)", "Includes demos in English and Chinese. Extract and open index.html."))
        download = (f'<div id="offline"><a href="../{OFFLINE_ARCHIVE}" download>{label}</a>'
                    f'<span>{hint}</span></div>')
    routes = load_json(HELP / 'manual.json')['routes']
    cards = []
    for route in routes:
        key = 'manual.route.' + route['id']
        links = ''.join(f'<li><a href="{chapter}.html#step-1">{escape(messages["manual." + chapter + ".title"])}<span aria-hidden="true"> →</span></a></li>' for chapter in route['chapters'])
        cards.append(f'<article class="task-route"><h2>{escape(messages[key + ".title"])}</h2><p>{escape(messages[key + ".summary"])}</p><ol>{links}</ol></article>')
    start = f'<nav class="start-routes" aria-label="{escape(messages["manual.reader.tasks"])}">{"".join(cards)}</nav>'
    groups = []
    for category in categories:
        links = []
        for chapter in chapters:
            if chapter["category"] != category["id"]:
                continue
            title = messages[f'manual.{chapter["id"]}.title']
            searchable = chapter_search(chapter, messages)
            links.append(f'<a href="{escape(chapter["id"])}.html" data-search="{escape(searchable.lower())}">{escape(title)}</a>')
        groups.append(f'<section class="home-group">{icon(category["icon"])}<div><h2>{escape(messages["manual.category." + category["id"]])}</h2>{"".join(links)}</div></section>')
    return f'''<!doctype html><html lang="{language["pack"]}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="description" content="{escape(description)}"><title>VoxPlane · {escape(heading)}</title>
<link rel="icon" href="../assets/voxplane-mark.svg" type="image/svg+xml"><link rel="stylesheet" href="{site_asset('../', 'site-shell.css')}"><link rel="stylesheet" href="{site_asset('../', 'manual.css')}">
<link rel="alternate" hreflang="zh-CN" href="../zh/index.html"><link rel="alternate" hreflang="en-US" href="../en/index.html"></head>
<body class="home">{header}
<main class="home-main"><div class="home-hero"><div class="home-copy"><span class="home-eyebrow">{'使用指南' if code == 'zh' else 'Documentation'}</span><h1>{escape(heading)}</h1><p>{escape(description)}</p><div class="home-search"><label class="sr-only" for="landing-search">{escape(language["search"])}</label><input id="landing-search" type="search" placeholder="{escape(language["search"])}" autocomplete="off"></div>{download}</div><figure class="home-visual"><img {product_image_attributes('../', ('en-' if code == 'en' else '') + 'hero-mpr.png', 'hero')} {product_image_size('hero-mpr.png')} fetchpriority="high" alt="{'VoxPlane 多平面重建与三维视图' if code == 'zh' else 'VoxPlane multiplanar and 3D views'}" loading="eager"></figure></div>
{search_results(messages)}{start}<div class="home-directory" aria-label="{escape(language["menu"])}">{"".join(groups)}</div><p class="no-results" hidden>{'没有匹配的章节' if code == 'zh' else 'No matching chapters'}</p>
<footer>VoxPlane · <a href="https://github.com/junforge-dev/voxplane">GitHub</a></footer></main>{search_payload(chapters, messages)}<script src="{site_asset('../', 'manual.js')}" defer></script></body></html>'''


PRE_RESULTS_RELEASES = ("2.1.3", "2.9.0", "2.10.0")
PRODUCT_COPY = {
    "zh": {
        'demo_play': '60 秒演示',
        'demo_title': 'VoxPlane 操作演示',
        "demo_note": "2.15 无声演示。部分画面经放大与剪辑。片尾为 Apple M5 合成 CT 的独立实测。",
        'demo_credits': '示例数据与许可',
        'demo_close': '关闭演示',
        'demo_fallback': '无法播放？下载 MP4',
        'development_note': '本页包含当前开发版新增功能：DIMSE、工具栏自定义、窗模板收藏与视图区最大化。下方下载仍为正式版 v{version}，这些新增功能将在后续版本提供。',
        'pacs_title': '连接 DICOMweb 或传统 DICOM PACS',
        "pacs_body": "选择服务器，查找检查，再勾选需要的序列。使用 DIMSE 时请先登记本机的接收信息，并实际导入一个序列，确认影像能回传。",
        'pacs_captions': ('DIMSE 连接配置 · 合成数据演示', '本机 DIMSE 实际查询、选择与导入'),
        'pacs_link': '查看 PACS 配置与故障排查',
        'controls_title': '让常用工具更顺手',
        "controls_body": "把最常用的工具拖到前面，收藏常用窗模板。按 F12 可收起两侧面板，再按一次恢复。按 F1 打开手册，用 ⌘, 或 Ctrl+, 打开设置。",
        'controls_captions': ('可视化拖拽工具栏 · 选择、拖动与保存', '最大化视图区 · 隐藏两侧并恢复原布局'),
        'controls_link': '查看工具栏设置教程',
        'favorites_link': '查看窗模板收藏示例',
        "lang": "zh-CN", "title": "VoxPlane · 轻量高性能 DICOM 阅片器",
        "description": "轻量 DICOM 阅片器，支持 macOS 和 Windows。可直接打开大体积 CT 文件夹和 ZIP，在本机完成 MPR、3D 体绘制、PET/CT 融合与测量。",
        "features": "功能", "manual": "操作手册", "language": "English",
        "intro": "轻量 DICOM 阅片器。拖入文件夹或 ZIP，边导入边看图，在本机完成重建与测量。",
        "download": "下载 VoxPlane",
        "research_title": "从工作区结果到 CT 批量统计",
        "research_body": "关闭页签后，也能从“结果”找到已完成的测量。点“定位”回到原图。可以为一位患者预览 PDF，或汇总多位患者的科研 CSV。只选已复核的 CT 分割和 VOI，核对预检样表后再运行统计。",
        "research_link": "学习筛选结果、预检与导出",
        "research_captions": ("工作区结果 · 筛选和定位已保存的区域", "CT 批量统计 · 先核对数量与样表，再选择输出目录"),
        "offline": "离线手册（ZIP）",
        "ai_caption": "合成模体流程演示：失败重试与成功导入；模拟推理输出，不表示模型精度或耗时。",
        "organ_caption": "CT 多器官分割实景（TotalSegmentator 示例 CT · Jakob Wasserthal et al.）",
        "ai_settings_link": "查看设置 → AI 环境与模型管理",
        "ai_scope": "模型单独下载，安装后可离线运行。器官和肾囊肿分割共用 TotalSegmentator，要求规则正交且 HU 标定有效的 CT。自动结果须人工复核。",
        "lesion_title": "CT 病灶分析与 14 项影像组学",
        "lesion_body": "在规则正交、HU 标定的 CT MPR / 4D 中运行 MONAI 肺结节检测（输出三维候选框与置信度评分；可定位、标记复核状态并点击「编辑病灶」手绘三维掩膜）与 TotalSegmentator 肾囊肿分割（直接输出可精修三维掩膜）。病灶组学以固定预设 CT-native-25HU-v1（25 HU 分箱、GLCM 距离 1 个体素、要求三维掩膜每轴至少 2 个体素）提取 4 项形状、8 项灰度与 2 项纹理共 14 项 PyRadiomics 指标并导出 CSV；关闭 AI 时也支持手绘、导入或 2D→MPR 掩膜，修改掩膜自动标记旧报告过期。",
        "lesion_nodule_caption": "定位肺结节候选框，在三个切面核对位置与范围。",
        "lesion_radiomics_caption": "从三维掩膜提取 14 项指标，直接导出 CSV。",
        "lesion_link": "查看病灶分析与组学教程",
        "lesion_attribution": "演示使用合成 CT。MONAI 在本机检出候选，PyRadiomics 使用独立预设的三维掩膜。结果仅供研究，需人工复核。",
        "topics": (("导入与工作区", "workflow"), ("PACS 连接", "pacs"), ("AI 分割与组学", "ai"), ("阅片与重建", "viewing"), ("PET/CT 融合", "fusion"), ("测量与导出", "analysis"), ("工作区结果与批量统计", "research"), ("图像质量分析", "quality")),
        "workflow_title": "导入与工作区",
        "workflow_intro": "拖入文件、文件夹或压缩包，也可以连接 PACS。保存工作区后，请同时保留原始影像。",
        "workflow_cards": (
            ("本地导入", "文件、文件夹和压缩包可混合选择，也可拖入窗口。"),
            ("PACS 查询", "支持 DICOMweb 与传统 DICOM（DIMSE），查询检查并选择序列导入。"),
            ("工作区", "保存页签、测量与分析状态，打开工作区继续编辑；误关页签可在页签栏撤销。请同时保留原始影像。"),
        ),
        "workflow_images": (("拖拽 ZIP 压缩包导入", "feature-zip-drag.gif"), ("PACS 检索与序列选择", "feature-pacs.png"), ("保存与恢复工作区", "feature-workspace-overview.png")),
        "cpr_title": "沿路径查看曲面与横截面",
        "cpr_body": "在 CT 或 MR 参考影像中逐点绘制路径，按毫米定位横截面。完成路径后按 V 在参考图和结果间切换。可标记沿线距离区间，查看采样范围，或返回已有测量的历史切面，并导出 CPR CSV / PDF 测量报告。路径支持编辑、撤销与工作区保存；物理测量在参考图和横截面完成。",
        "cpr_caption": "手动 CPR：参考平面、曲面图和横截面联动",
        "alt_cpr": "CPR 曲面重建与路径编辑界面",
        "viewing_title": "从二维切片到三维重建",
        "viewing_body": "查看原始切片并联动比较多组序列；通过 MPR、手动 CPR 曲面重建和 3D 体绘制查看空间结构，或同步播放 CT 多时相影像。常见彩色 DICOM 支持二维浏览与多帧播放。",
        "fusion_title": "PET/CT 联动融合",
        "fusion_body": "并排查看 CT、PET、融合与 MIP 视图，调整融合比例，并在需要时进行手动刚性配准。",
        "documents_title": "在原图上核对外部标注",
        "documents_body": "在 2D 中打开匹配的 DICOM SR 或 GSPS，选择测量或标注即可跳到引用的原始切片。青色叠加只供核对，关闭文档后自动移除，不写入工作区或导出文件。目前支持单帧原图。",
        "sr_caption": "对照 SR 中的测量值和原图上的测量端点。",
        "gsps_caption": "查看 GSPS 图形与对应的文字标签。",
        "documents_action": "核对 SR / GSPS",
        "version_notes": "版本说明",
        "analysis_title": "测量、分割与结果交换",
        "ai_title": "本地 AI 自动分割 · TotalSegmentator",
        "ai_body": "在设置的 AI 页一键安装器官分割工具。在符合条件的 CT 上选择器官，运行本地分割，再逐层核查和修改轮廓。结果可以随工作区保存。",
        "ai_link": "配置与使用教程",
        "analysis_body": "复制测量与标注，导出带参考图的 PDF。将 2D 分割送到 MPR，用阈值、画笔和橡皮修整，查看 VOI 统计。通过 DICOM SEG 或 NRRD 与 3D Slicer 交换分割，另可导出 DICOM SR。2.15 的匿名 DICOM 导出会替换 StackID，未识别的 ConvolutionKernel 等自定义字段改用代号。分享前请核对保留字段，逐帧检查画面中的姓名与人脸。",
        "viewing_caption": "MR 原始切片阅片", "viewing_4d_caption": "CT 多时相 4D 播放",
        "fusion_caption": "PET/CT 联动融合", "analysis_caption": "画笔、橡皮与撤销重做",
        "quality_title": "CT 图像质量分析",
        "quality_body": "水模 QA 分组查看 CT 值、均匀性、水中噪声与模体外空气。圆形区域可移动、缩放及撤销重做，编辑后自动计算，失败可重试；PDF 报告含影像与统计表，可自定义署名。点源 MTF 和斜坡线 FWHM 随工作区保存。从 2.10.0 起，CSV 和 PDF 报告按原始 X、Y 方向列出 MTF50 和 MTF10，使用 lp/mm。导出前会核对原图，缺少像素指纹的旧结果需重新计算。",
        "quality_captions": ("水模 QA · CT 值与均匀性", "点源 MTF · 曲线与指标"),
        "mac_download": "DMG", "win_setup": "安装版", "win_portable": "便携版",
        "mac_help": "临时签名，未经 Apple 公证，首次打开可能被拦截。需要 macOS 15 或更高版本。",
        "win_help": "两个版本均未签名。使用 2.14.0 便携版时，请先退出，再手动下载到独立文件夹。",
        "first_run": "快速开始",
        "releases": "发布记录", "github": "GitHub 仓库", "alt_hero": "VoxPlane 中联动的 MR 轴位、冠状位和矢状位",
        "alt_viewing": "VoxPlane 中的 MR 原始切片视图", "alt_fusion": "VoxPlane 中的 CT、PET 与融合视图",
        "alt_analysis": "VoxPlane 中的 MPR 分割与统计面板",
        "measurement_caption": "ROI 统计与测量结果列表",
        "appearance_title": "适合你的外观与操作习惯",
        "appearance_body": "选择深色、中性深灰、浅色或跟随系统。可调整界面大小、四角信息、鼠标操作和快捷键。界面支持简体中文、英语和巴西葡萄牙语。",
        "appearance_captions": ("深色", "中性深灰", "浅色"),
    },
    "en": {
        'demo_play': '60-second demo',
        'demo_title': 'VoxPlane demo',
        "demo_note": "Silent 2.15 tour with close-ups and edited timing. The final benchmark used synthetic CT on Apple M5.",
        'demo_credits': 'Sample data and licenses',
        'demo_close': 'Close demo',
        'demo_fallback': 'Having trouble playing? Download MP4',
        'development_note': 'This page includes current development features: DIMSE, customizable toolbars, favorite window presets and image-area maximization. Downloads below are still the stable v{version}; these additions will arrive in a later release.',
        'pacs_title': 'Connect to DICOMweb or traditional DICOM PACS',
        "pacs_body": "Choose a server, find a study and import the series you need. For DIMSE, register the receiving workstation and import a series to check the return path.",
        'pacs_captions': ('DIMSE connection settings · synthetic-data demonstration', 'Real query, selection and import with a local DIMSE peer'),
        'pacs_link': 'PACS setup and troubleshooting',
        'controls_title': 'Keep your reading tools within reach',
        "controls_body": "Drag tools into place and save favorite window presets. Press F12 to hide or restore the side panels, F1 for the manual, and ⌘, or Ctrl+, for settings.",
        'controls_captions': ('Visual toolbar editing · choose, drag and save', 'Maximize the image area and restore the previous layout'),
        'controls_link': 'Toolbar settings guide',
        'favorites_link': 'View favorite window presets',
        "lang": "en-US", "title": "VoxPlane · Fast, lightweight DICOM viewer",
        "description": "VoxPlane is a fast, lightweight DICOM viewer for macOS and Windows. Open large CT series from a folder or ZIP and explore MPR and 3D locally.",
        "features": "Features", "manual": "Manual", "language": "简体中文",
        "intro": "Lightweight DICOM viewer. Drop in a folder or ZIP and start reading while it loads. Reconstruct and measure locally.",
        "download": "Download VoxPlane",
        "research_title": "From workspace results to CT batch statistics",
        "research_body": "Find measurements even after closing a tab. Jump back to the source image, preview a PDF for one patient or export research CSV across patients. For batch statistics, select reviewed CT masks and VOIs, then check the sample table before running.",
        "research_link": "Learn how to select results, check inputs and export",
        "research_captions": ("Workspace results · Filter saved regions and locate them on the image", "CT batch · Check the counts and sample table before choosing an output folder"),
        "offline": "Offline manual (ZIP)",
        "ai_caption": "Synthetic phantom workflow demo: failure, retry and successful import. Simulated inference output; not model accuracy or runtime.",
        "organ_caption": "Live CT multi-organ segmentation (TotalSegmentator reference CT · Jakob Wasserthal et al.)",
        "ai_settings_link": "View Settings → AI environment and model manager",
        "ai_scope": "Download models separately for offline use. Organ and kidney cyst segmentation share TotalSegmentator and require a regular, orthogonal CT volume with calibrated HU values. Review every automated result.",
        "lesion_title": "CT lesion analysis and 14-feature radiomics",
        "lesion_body": "On regular orthogonal HU-calibrated CT MPR / 4D views, run MONAI lung nodule detection (outputs 3D boxes and confidence scores; locate, record review status, and click Edit lesion to outline a 3D mask before radiomics) and TotalSegmentator renal cyst segmentation (outputs editable 3D masks). Using fixed preset CT-native-25HU-v1 (native voxels, 25 HU bins, 1-voxel GLCM distance; requires >= 2 voxels on every axis), PyRadiomics extracts 14 features (4 shape, 8 intensity, 2 GLCM) with CSV export—also supporting manual or 2D→MPR masks with AI off, flagging stale reports after edits.",
        "lesion_nodule_caption": "Locate a lung nodule candidate and review its extent in all three planes.",
        "lesion_radiomics_caption": "Extract 14 features from a 3D mask and export them as CSV.",
        "lesion_link": "CT lesion & radiomics tutorial",
        "lesion_attribution": "The demo uses a synthetic CT. MONAI detects the candidate locally. PyRadiomics uses a separate, predefined 3D mask. Results are for research only and require human review.",
        "topics": (("Import & workspace", "workflow"), ("PACS connections", "pacs"), ("AI & radiomics", "ai"), ("Viewing & reconstruction", "viewing"), ("PET/CT fusion", "fusion"), ("Measurement & export", "analysis"), ("Results & CT batch", "research"), ("Image-quality analysis", "quality")),
        "workflow_title": "Import and workspace",
        "workflow_intro": "Drop files, folders or archives into VoxPlane, or connect to PACS. Keep the source images alongside your workspace.",
        "workflow_cards": (
            ("Local import", "Select files, folders, and archives together, or drag them into the window."),
            ("PACS query", "Use DICOMweb or traditional DICOM (DIMSE) to find studies and import selected series."),
            ("Workspace", "Save tabs, measurements and analysis, then open the workspace to continue. Undo an accidental tab closure from the tab bar. Keep the original image files."),
        ),
        "workflow_images": (("Drag a ZIP archive to import", "feature-zip-drag.gif"), ("PACS search and series selection", "feature-pacs.png"), ("Save and restore a workspace", "feature-workspace-overview.png")),
        "cpr_title": "Follow a path through curved and cross-sectional views",
        "cpr_body": "Trace a path on CT or MR images and enter a distance in mm to locate a cross-section. Press V to switch between references and results, mark a centerline interval, or inspect sampling guides. Select a saved measurement to return to its original plane, and export CPR CSV/PDF measurement reports. Edit or undo path changes and save them in a workspace. Physical measurements use reference planes and cross-sections.",
        "cpr_caption": "Manual CPR with linked reference planes, curved image, and cross-section",
        "alt_cpr": "CPR reconstruction and path editing interface",
        "viewing_title": "From 2D slices to 3D reconstruction",
        "viewing_body": "Read original slices and compare linked series. Explore spatial structures with MPR, manual CPR paths, and volume rendering, or play multi-phase CT in sync. Common color DICOM also supports 2D viewing and multi-frame playback.",
        "fusion_title": "Linked PET/CT fusion",
        "fusion_body": "See linked CT, PET, fused, and MIP views, adjust blending, and perform manual rigid registration when needed.",
        "documents_title": "Review external annotations on the original slice",
        "documents_body": "Open a matching DICOM SR or GSPS file in the 2D viewer. Select a measurement or annotation to jump to its source slice. The cyan overlay is read-only. It disappears when you close the document and stays out of your workspace and exports. This feature supports single-frame source images.",
        "sr_caption": "Compare the reported measurement with its endpoints.",
        "gsps_caption": "Check the annotation and its label on the source image.",
        "documents_action": "Review SR / GSPS",
        "version_notes": "Release notes",
        "analysis_title": "Measurement, segmentation, and DICOM results",
        "ai_title": "Local AI segmentation · TotalSegmentator",
        "ai_body": "To get started, install the organ segmentation tool in Settings → AI. Choose organs on a compatible CT, run local segmentation and check the contours slice by slice. Save your edits in the workspace.",
        "ai_link": "Setup and workflow guide",
        "analysis_body": "Copy measurements and annotations, or export a PDF with reference images. Bring 2D segments into MPR, refine them with thresholds and a brush, and inspect VOI statistics. Exchange segments with 3D Slicer via DICOM SEG or NRRD, or export DICOM SR. In 2.15, anonymized DICOM export replaces StackID and assigns codes to unrecognized values such as custom ConvolutionKernel names. Check retained tags and review every frame for names and faces before sharing.",
        "viewing_caption": "MR original-slice viewing", "viewing_4d_caption": "Multi-phase CT 4D playback",
        "fusion_caption": "Linked PET/CT fusion", "analysis_caption": "Paint, erase, undo and redo",
        "quality_title": "CT image-quality analysis",
        "quality_body": "Separate water CT number, uniformity, noise, and external-air groups. Move or resize circles, undo edits, calculate automatically, and retry failures. Export images and tables as PDF with optional branding. Save point-source MTF, ramp FWHM, and analysis records in workspaces. Starting with 2.10.0, export verifies the original images. Recalculate older results that lack a pixel fingerprint. CSV and PDF reports show MTF50 and MTF10 along the original X and Y axes in lp/mm.",
        "quality_captions": ("Water-phantom QA · CT values and uniformity", "Point-source MTF · curve and metrics"),
        "mac_download": "DMG", "win_setup": "Installer", "win_portable": "Portable",
        "mac_help": "Ad hoc signed and not notarized by Apple. macOS may block the first launch. Requires macOS 15 or later.",
        "win_help": "Both builds are unsigned. For 2.14.0 portable, quit the app and download the new build to a separate folder.",
        "first_run": "Quick start",
        "releases": "Releases", "github": "GitHub repository", "alt_hero": "Linked axial, coronal and sagittal MR views in VoxPlane",
        "alt_viewing": "MR original-slice view in VoxPlane", "alt_fusion": "CT, PET, and fused views in VoxPlane",
        "alt_analysis": "MPR segmentation and statistics panel in VoxPlane",
        "measurement_caption": "ROI statistics and measurement list",
        "appearance_title": "Appearance and controls",
        "appearance_body": "Follow the system or choose dark, neutral gray or light. Adjust interface size, overlays, mouse controls and shortcuts. The app supports Simplified Chinese, English and Brazilian Portuguese.",
        "appearance_captions": ("Dark", "Neutral gray", "Light"),
    },
}


REPO = "https://github.com/junforge-dev/voxplane"
PAGES = "https://junforge-dev.github.io/voxplane/"
BENCHMARKS = ROOT / "docs/validation/performance-215"
BENCHMARK_SLICES = (3600, 1000, 100)
BENCHMARK_BUILDS = {"mac": "89b45ffb", "win": "7de0a455"}


def ct_timings(path: Path, host: str = "mac") -> dict[tuple[str, int], tuple[str, ...]]:
    """Check individual trials before showing a median. Early and verified share a run."""
    groups = defaultdict(list)
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            if (row["host"] not in BENCHMARK_BUILDS or row["build"] != BENCHMARK_BUILDS[row["host"]]
                    or row["source"] not in ("folder", "zip") or int(row["slices"]) not in BENCHMARK_SLICES
                    or row["view"] not in ("live", "2d", "mpr", "3d")):
                raise ValueError("Unexpected CT sample metadata")
            if row["host"] == host:
                groups[row["source"], int(row["slices"]), row["view"]].append(row)
    results = {}
    for source in ("folder", "zip"):
        for count in BENCHMARK_SLICES:
            sizes, times = set(), []
            for view in ("live", "2d", "mpr", "3d"):
                group = groups[source, count, view]
                trials = 6 if host == "mac" or view == "live" else 4
                preview = count == 3600 and view == "3d"
                if (sorted(int(r["trial"]) for r in group) != list(range(1, trials + 1))
                        or any(r["preview"] != str(preview) or int(r["input_bytes"]) <= 0
                               or not 0 < float(r["confirmed_ms"]) < float("inf")
                               for r in group)):
                    raise ValueError(f"Unexpected CT sample: {source}, {count}, {view}")
                sizes.update(int(r["input_bytes"]) for r in group)
                times.append(f'{median(float(r["confirmed_ms"]) for r in group) / 1000:.3f}')
                if view == "live":
                    if not all(float(r["confirmed_ms"]) <= float(r["full_ms"]) < float("inf") for r in group):
                        raise ValueError("Unexpected CT sample completion time")
                    times.append(f'{median(float(r["full_ms"]) for r in group) / 1000:.3f}')
            size, = sizes
            results[source, count] = (f"{size / 1e6:,.2f}", *times)
    return results


PRODUCT_ICON_PATHS = {
    "mpr": "m12 2 10 5-10 5L2 7z M2 12l10 5 10-5 M2 17l10 5 10-5",
    "volume": "m12 2 9 5v10l-9 5-9-5V7Z M3 7l9 5 9-5 M12 12v10",
    "fusion": "M18 8a6 6 0 1 1-12 0 6 6 0 1 1 12 0Z M14 15a6 6 0 1 1-12 0 6 6 0 1 1 12 0Z "
              "M22 15a6 6 0 1 1-12 0 6 6 0 1 1 12 0Z",
    "segmentation": "m12 1 4.5 2.5v5L12 11 7.5 8.5v-5Z M7.5 3.5 12 6l4.5-2.5M12 6v5 "
                    "m-5 0 4.5 2.5v5L7 21l-4.5-2.5v-5Z M2.5 13.5 7 16l4.5-2.5M7 16v5 "
                    "m10-10 4.5 2.5v5L17 21l-4.5-2.5v-5Z M12.5 13.5 17 16l4.5-2.5M17 16v5",
    "download": "M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4",
    "next": "M3 12h17m-7-7 7 7-7 7",
}


def product_icon(name: str) -> str:
    return (f'<svg aria-hidden="true" width="24" height="24" viewBox="0 0 24 24" fill="none" '
            f'stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">'
            f'<path d="{PRODUCT_ICON_PATHS[name]}"/></svg>')


def product_preview(code: str) -> str:
    """Use original captures as links. Only the first preview loads on page open."""
    zh = code == "zh"
    copy = PRODUCT_COPY[code]
    prefix = "" if zh else "../"
    group = "切换阅片画面" if zh else "Viewer screenshots"
    views = (
        ("mpr", "hero-mpr.png", "MR 三平面" if zh else "MR planes", copy["alt_hero"]),
        ("volume", "hero-volume.png", "3D 体绘制" if zh else "3D volume",
         "胸部 CT 三维体绘制和预设" if zh else "Chest CT volume rendering and presets"),
        ("fusion", "feature-fusion.png", "PET/CT 融合" if zh else "PET/CT", copy["alt_fusion"]),
        ("segmentation", "feature-organ-segmentation.png", "器官分割" if zh else "Segmentation",
         "在三个 CT 切面核对器官分割" if zh else "Review organ contours in three CT planes"),
    )
    stem = "" if zh else "en-"
    _, first_file, _, first_alt = views[0]
    first = stem + first_file
    initial = (f'<a class="preview-image" aria-live="polite" href="{product_image_asset(prefix, first)}" '
               f'target="_blank" rel="noopener"><img {product_image_attributes(prefix, first, "hero")} '
               f'{product_image_size(first)} alt="{escape(first_alt)}" fetchpriority="high"></a>')
    links = []
    for key, filename, label, description in views:
        name = stem + filename
        link = product_image_asset(prefix, name)
        sources = format_srcset(product_image_sources(prefix, name))
        links.append(f'<a href="{link}" target="_blank" rel="noopener" data-scene="{key}" '
                     f'data-sources="{sources}" data-description="{escape(description)}">'
                     f'{product_icon(key)}{escape(label)}</a>')
    return (f'<figure class="hero-visual">{initial}<figcaption class="preview-choices" '
            f'role="group" aria-label="{group}">{"".join(links)}</figcaption></figure>')


def performance_section(code: str, readings: dict, preview: bool, *, host: str = "mac", detail=False) -> str:
    zh = code == "zh"
    mac = host == "mac"
    key = host if detail else "performance"
    title = "大序列加载实测" if zh else "Large CT series"
    if detail:
        title = "Mac · Apple M5" if mac else "Windows Server 2022 · x64"
    sources = (("folder", "文件夹" if zh else "Folder"), ("zip", "ZIP"))
    labels = (("层数", "大小", "首图", "扫完", "MPR", "3D") if zh
              else ("Slices", "Size", "First", "Ready", "MPR", "3D"))
    if mac:
        note = ("Apple M5 · 32 GiB · Metal。合成 CT，应用已打开，保留文件缓存。每项从导入开始计时，取 6 次中位数。"
                if zh else "Apple M5 · 32 GiB · Metal. Synthetic CT, app open, file cache retained. Medians of six runs from import.")
    else:
        note = ("约 16 GiB · Qt 软件渲染。首图与扫完取 6 次中位数，MPR 和 3D 各测 4 次。"
                if zh else "16 GiB · Qt software rendering. Six runs for first image and ready, four each for MPR and 3D.")
    if not detail:
        note += ("首图可在扫描中打开，扫完后再做 MPR 和 3D，ZIP 含解压时间。"
                 if zh else " First images can appear during import. MPR and 3D open after a complete scan. ZIP times include extraction.")
    if preview:
        note = ("2.15.0 开发版实测。" if zh else "Measured on a 2.15.0 development build. ") + note
    depth = "2,048" if mac else "1,791"
    limit = (f"* 3,600 层时，MPR 保留全部切片，3D 显示 {depth} 层预览。"
             if zh else f"* At 3,600 slices, MPR keeps all slices. The 3D preview uses {depth} slices.")
    unit = "秒" if zh else "s"
    heads = f'<th scope="col">{labels[0]}</th>'
    for label, suffix in zip(labels[1:], ("MB", unit, unit, unit, unit), strict=True):
        heads += f'<th scope="col">{label} <span>({suffix})</span></th>'
    options, tables = [], []
    for source, label in sources:
        table_id = f"{key}-{source}-data" if detail else f"{source}-data"
        name = f"{key}-input" if detail else "input-format"
        selected = ' checked' if source == "folder" else ''
        options.append(f'<label><input type="radio" name="{name}" value="{source}" '
                       f'aria-controls="{table_id}"{selected}><span>{label}</span></label>')
        rows = []
        for count in BENCHMARK_SLICES:
            size, first, ready, _, mpr, volume = readings[source, count]
            style = ' class="featured"' if count == 3600 else ''
            if count == 3600:
                volume += '*'
            cells = ''.join(f'<td>{time}</td>' for time in (size, first, ready, mpr, volume))
            rows.append(f'<tr{style}><th scope="row">{count:,}</th>{cells}</tr>')
        tables.append(f'<table id="{table_id}" class="{source}-data"><caption>{label} · MB · {unit}</caption>'
                      f'<thead><tr>{heads}</tr></thead><tbody>{"".join(rows)}</tbody></table>')
    full = "Mac 与 Windows 完整实测" if zh else "Mac and Windows results"
    link = "" if detail else f'<a href="performance.html">{full} {product_icon("next")}</a>'
    return f'''<section class="benchmarks" id="{key}" aria-labelledby="{key}-title">
<div class="section-heading"><h2 id="{key}-title">{title}</h2>
<div class="formats" role="radiogroup" aria-label="{'输入类型' if zh else 'Input format'}">{"".join(options)}</div></div>
<p class="conditions">{note}</p>
{"".join(tables)}
<div class="bench-note"><p>{limit}</p>{link}</div>
</section>'''


def render_performance(code: str, release: dict[str, str]) -> str:
    zh = code == "zh"
    prefix = "" if zh else "../"
    title = "从导入到看见影像" if zh else "From import to first image"
    intro = ("512 × 512 合成 CT。文件夹和 ZIP 内的原片相同。首图出现后仍在扫描，扫完一栏包含核对首图来源的时间。"
             "MPR 和 3D 分别从空工作区开始，等扫描完成再打开。各列都从导入计时，包含解压时间。"
             if zh else "The folder and ZIP contain identical synthetic 512 × 512 CT images. First marks the first visible image. "
             "Ready includes completing the scan and matching that image to its source. MPR and 3D each start in a fresh workspace "
             "and open after scanning. All times start at import and include ZIP extraction.")
    context = ("两台机器的硬件和渲染方式不同。Mac 使用 2.15 阅片代码 89b45ffb，Windows 使用发布提交 7de0a455。"
               "应用已启动，磁盘缓存未清空。结果仅代表所列环境。"
               if zh else "Hardware and renderers differ. Mac ran the 2.15 viewer code at 89b45ffb. Windows ran release commit 7de0a455. "
               "The app was open and disk caches were retained. Results apply to the systems shown.")
    sections = ''.join(performance_section(code, ct_timings(BENCHMARKS / "import.csv", host),
                                           False, host=host, detail=True) for host in BENCHMARK_BUILDS)
    report = "performance.md" if zh else "performance.en.md"
    body = f'''<main class="product-container" id="main">
<div class="gallery-title"><h1>{title}</h1><a href="{prefix}import.csv" download>{"逐次记录" if zh else "All runs"} · CSV</a></div>
<p>{intro}</p>{sections}<p>{context}</p>
<div class="feature-link"><a href="{REPO}/blob/main/docs/{report}">{"测试方法与波动范围" if zh else "Methods and ranges"} {product_icon("next")}</a>
<a href="index.html#download">{"下载 VoxPlane" if zh else "Download VoxPlane"} {product_icon("download")}</a></div></main>
{product_footer(code, release)}'''
    return product_document(code, "timings", title + " · VoxPlane", body)


def download_section(code: str, release: dict[str, str]) -> str:
    copy = PRODUCT_COPY[code]
    zh = code == "zh"
    prefix = "" if zh else "../"
    version = escape(release["tag"])

    def link(key, label):
        size = int(release[f"{key}_bytes"]) / 1e6
        target = f'{REPO}/releases/download/{version}/{quote(release[key], safe="")}'
        return f'<a href="{target}">{product_icon("download")}{escape(copy[label])} · {size:.1f} MB</a>'

    return f'''<section class="product-closing" id="download" aria-labelledby="download-title">
<h2 id="download-title">{escape(copy["download"])} <small>{version}</small></h2>
<div class="download-platforms">
<div class="download-platform">
<h3><img src="{prefix}assets/macos.svg" alt="">macOS <span>· Apple {'芯片' if zh else 'silicon'}</span></h3>
<div class="download-links">{link("macos", "mac_download")}</div><p>{escape(copy["mac_help"])}</p>
</div>
<div class="download-platform">
<h3><img src="{prefix}assets/windows.svg" alt="">Windows <span>· x64</span></h3>
<div class="download-links">{link("windows_installer", "win_setup")}{link("windows_portable", "win_portable")}</div><p>{escape(copy["win_help"])}</p>
</div></div>
</section>'''


def product_footer(code: str, release: dict[str, str]) -> str:
    copy = PRODUCT_COPY[code]
    prefix = "" if code == "zh" else "../"
    return f'''<footer class="product-footer product-container"><nav aria-label="{'页脚' if code == 'zh' else 'Footer'}">
<a href="{REPO}/releases/tag/{escape(release['tag'])}">{escape(copy["version_notes"])}</a>
<a href="{prefix}{code}/quick-start.html">{escape(copy["first_run"])}</a>
<a href="{prefix}{code}/index.html">{escape(copy["manual"])}</a>
<a href="{prefix}{OFFLINE_ARCHIVE}" download>{escape(copy["offline"])}</a>
<a href="{REPO}">GitHub</a></nav></footer>'''


def product_document(code: str, section: str, title: str, body: str) -> str:
    copy = PRODUCT_COPY[code]
    prefix = "" if code == "zh" else "../"
    page = {"product": "index.html", "gallery": "features.html", "timings": "performance.html"}[section]
    address = PAGES + ("" if code == "zh" else "en-us/") + ("" if section == "product" else page)
    share_image = product_image_asset(PAGES, "hero-mpr.png" if code == "zh" else "en-hero-mpr.png")
    script = (f'<script defer src="{site_asset(prefix, "product.js")}"></script>'
              if section == "product" else "")
    return f'''<!doctype html><html lang="{copy["lang"]}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="description" content="{escape(copy["description"])}"><title>{escape(title)}</title>
<meta property="og:type" content="website"><meta property="og:url" content="{address}">
<meta property="og:title" content="{escape(title)}"><meta property="og:description" content="{escape(copy["description"])}">
<meta property="og:image" content="{share_image}"><meta property="og:image:alt" content="{escape(copy["alt_hero"])}">
<meta name="twitter:card" content="summary_large_image">
<link rel="icon" href="{prefix}assets/voxplane-mark.svg" type="image/svg+xml">
<link rel="stylesheet" href="{site_asset(prefix, 'site-shell.css')}"><link rel="stylesheet" href="{site_asset(prefix, 'product.css')}">
<link rel="alternate" hreflang="zh-CN" href="{prefix}{page}"><link rel="alternate" hreflang="en-US" href="{prefix}en-us/{page}">
{script}</head><body class="{section}"><a class="skip-link" href="#main">{'跳转到正文' if code == 'zh' else 'Skip to content'}</a>
{site_header(code, section)}{body}</body></html>'''


def render_product_home(code: str, release: dict[str, str]) -> str:
    zh = code == "zh"
    copy = PRODUCT_COPY[code]
    prefix = "" if zh else "../"
    demo_url = site_asset(prefix, f"voxplane-{code}.mp4")
    readings = ct_timings(BENCHMARKS / "import.csv")
    mb, first, *_ = readings["folder", 3600]
    gb = float(mb.replace(",", "")) / 1000
    preview = tuple(map(int, release["version"].split("."))) < (2, 15, 0)
    badge = ("2.15.0 开发版 · " if zh else "2.15.0 preview · ") if preview else "v2.15.0 · "
    if zh:
        heading = f'3,600 层 CT<br>首图 <em>{first} 秒</em>'
        context = f'Apple M5 · {gb:.2f} GB 合成 CT 实测'
        work = "从阅片到定量分析"
        tools = "PACS · MPR 与 CPR · PET/CT · 分割 · 影像组学"
    else:
        heading = f'3,600 CT slices<br>First image in <em>{first} s</em>'
        context = f'Apple M5 · {gb:.2f} GB synthetic CT'
        work = "From image review to quantitative analysis"
        tools = "PACS · MPR and CPR · PET/CT · Segmentation · Radiomics"
    mac = int(release["macos_bytes"]) / 1e6
    win = int(release["windows_installer_bytes"]) / 1e6
    body = f'''<main id="main"><div class="hero-background">
<section class="product-hero product-container"><div class="hero-copy">
<h1>{heading}</h1><p>{escape(copy["intro"])}</p>
<div class="product-actions">
<a class="primary-action" href="#download">{product_icon("download")}{"免费下载" if zh else "Free download"}</a>
<a class="play-demo" href="{demo_url}" aria-haspopup="dialog" aria-controls="product-demo">
<svg aria-hidden="true" width="29" height="29" viewBox="0 0 28 28"><circle cx="14" cy="14" r="12.5" fill="none" stroke="currentColor" stroke-width="2"/><path d="M11 8.5v11l9-5.5z" fill="currentColor"/></svg>
{escape(copy['demo_play'])}</a></div>
<p class="package-size">macOS {mac:.1f} MB <span>·</span> Windows {win:.1f} MB</p>
<a class="test-link" href="#performance">{badge}{context} {product_icon("next")}</a>
</div>{product_preview(code)}</section></div>
<dialog id="product-demo" aria-labelledby="demo-title">
<header><h2 id="demo-title">{escape(copy["demo_title"])}</h2><form method="dialog"><button aria-label="{escape(copy["demo_close"])}" autofocus>×</button></form></header>
<video controls playsinline preload="none" aria-labelledby="demo-title"></video>
<footer><span>{escape(copy['demo_note'])}</span><a href="{REPO}/tree/main/docs/screenshots/2.15" target="_blank" rel="noopener">{escape(copy['demo_credits'])}</a>
<a href="{demo_url}" download hidden>{escape(copy['demo_fallback'])}</a></footer></dialog>
<div class="product-container">{performance_section(code, readings, preview)}
<section class="feature-link" id="features"><div><h2>{work}</h2><p>{tools}</p></div>
<a href="features.html">{'查看全部功能' if zh else 'Explore all features'} {product_icon("next")}</a></section>
</div><div class="product-end"><div class="product-container">{download_section(code, release)}</div></div></main>
{product_footer(code, release)}'''
    return product_document(code, "product", copy["title"], body)


def render_features(code: str, release: dict[str, str]) -> str:
    def localized(name):
        return 'en-' + name if code == 'en' and 'en-' + name in PRODUCT_SCREENSHOTS else name

    def localized_image_asset(prefix, name):
        return product_image_asset(prefix, localized(name))

    def localized_image_size(name):
        return product_image_size(localized(name))

    def localized_image_sources(prefix, name):
        return product_image_sources(prefix, localized(name))

    def localized_image_attributes(prefix, name, layout='half'):
        return product_image_attributes(prefix, localized(name), layout)

    copy = PRODUCT_COPY[code]
    expanded_viewing = tuple(map(int, release["version"].split("."))) >= (2, 15, 0)
    if expanded_viewing:
        copy = dict(copy, viewing_body=(
            "导入时先看 2D。浏览 CR、供显示的 DX、内镜静态图 ES 和照片 XC。回放超声 US、二次采集 SC、经典造影 XA 和透视 RF 片段。"
            "用 MPR、手动 CPR 和 3D 查看空间结构，或同步播放多时相 CT。"
            if code == "zh" else
            "Open 2D during import. Read CR, DX for presentation, ES endoscopy stills and XC photos. "
            "Play US, SC, classic XA and RF clips. Explore volumes with MPR, manual CPR and 3D, or play multi-phase CT in sync."
        ))
    if release["version"] == "2.9.0":
        # A Page can deploy before the next release has all platform assets.
        preview = "2.10.0 预览" if code == "zh" else "2.10.0 preview"
        copy = dict(copy,
                    documents_title=f'{preview} · {copy["documents_title"]}',
                    documents_action=f"{preview} · SR / GSPS",
                    development_note=(
                        "2.10.0 预览中的 SR / GSPS 核对和 MTF 报告功能尚未包含在下方的 v{version} 下载中。"
                        if code == "zh" else
                        "The 2.10.0 preview shows SR / GSPS review and MTF reports. Downloads below are for v{version}, which does not include these features."
                    ))
    if release["version"] in PRE_RESULTS_RELEASES:
        preview = "2.13.0 预览" if code == "zh" else "2.13.0 preview"
        warning = (
            "演示中的工作区结果和 CT 批量统计属于 2.13.0 预览，不包含在下方的 v{version} 下载中。"
            if code == "zh" else
            "Workspace results and CT batch statistics are a 2.13.0 preview. Downloads below are for v{version} and do not include these features."
        )
        copy = dict(copy, research_title=f'{preview} · {copy["research_title"]}',
                    development_note=warning if release["version"] == "2.10.0" else copy["development_note"] + " " + warning)
    prefix = "" if code == "zh" else "../"
    development_notice = (f'<p class="development-note product-container">{escape(copy["development_note"].format(version=release["version"]))}</p>'
                          if release["version"] in PRE_RESULTS_RELEASES else "")
    ai_image = localized_image_asset(prefix, "feature-ai-segmentation.gif")
    ai_still = ", ".join(f"{url} {width}w" for width, url in localized_image_sources(prefix, "feature-ai-segmentation.png"))
    organ_image = localized_image_asset(prefix, "feature-organ-segmentation.png")
    ai_settings_url = localized_image_asset(prefix, "feature-ai-settings.png")
    nodule_image = localized_image_asset(prefix, "feature-lung-nodule.png")
    radiomics_image = localized_image_asset(prefix, "feature-lung-radiomics.png")
    ts_ref_label = "示例 CT · Jakob Wasserthal et al., TotalSegmentator" if code == "zh" else "Reference CT · Jakob Wasserthal et al., TotalSegmentator"
    ts_license_label = "许可说明" if code == "zh" else "License"
    feature_rows = [
        f'''<section class="product-feature product-feature-wide" id="ai">
<div class="product-feature-copy"><h2>{escape(copy["ai_title"])}</h2><p>{escape(copy["ai_body"])}</p></div>
<div class="feature-media-grid"><figure><a href="{ai_image}" target="_blank" rel="noopener"><picture><source media="(prefers-reduced-motion: reduce)" srcset="{ai_still}" sizes="{PRODUCT_IMAGE_SIZES["half"]}"><img {localized_image_attributes(prefix, "feature-ai-segmentation.gif")} {localized_image_size("feature-ai-segmentation.gif")} alt="{escape(copy["ai_caption"])}" loading="lazy"></picture></a><figcaption>{escape(copy["ai_caption"])}</figcaption></figure><figure><a href="{organ_image}" target="_blank" rel="noopener"><img {localized_image_attributes(prefix, "feature-organ-segmentation.png")} {localized_image_size("feature-organ-segmentation.png")} alt="{escape(copy["organ_caption"])}" loading="lazy"></a><figcaption>{escape(copy["organ_caption"])}</figcaption></figure></div>
<div class="ai-details"><p>{escape(copy["ai_scope"])}</p><a href="{ai_settings_url}" target="_blank" rel="noopener">{escape(copy["ai_settings_link"])}</a> · <a href="{prefix}{code}/ai-setup.html">{escape(copy["ai_link"])}</a> · <a href="https://github.com/wasserth/TotalSegmentator/blob/master/tests/reference_files/example_ct.nii.gz" target="_blank" rel="noopener">{ts_ref_label}</a> (<a href="https://github.com/wasserth/TotalSegmentator#license" target="_blank" rel="noopener">{ts_license_label}</a>)</div></section>''',
        f'''<section class="product-feature product-feature-wide" id="lesion-ai">
<div class="product-feature-copy"><h2>{escape(copy["lesion_title"])}</h2><p>{escape(copy["lesion_body"])}</p></div>
<div class="feature-media-grid"><figure><a href="{nodule_image}" target="_blank" rel="noopener"><img {localized_image_attributes(prefix, "feature-lung-nodule.png")} {localized_image_size("feature-lung-nodule.png")} alt="{escape(copy["lesion_nodule_caption"])}" loading="lazy"></a><figcaption>{escape(copy["lesion_nodule_caption"])}</figcaption></figure><figure><a href="{radiomics_image}" target="_blank" rel="noopener"><img {localized_image_attributes(prefix, "feature-lung-radiomics.png")} {localized_image_size("feature-lung-radiomics.png")} alt="{escape(copy["lesion_radiomics_caption"])}" loading="lazy"></a><figcaption>{escape(copy["lesion_radiomics_caption"])}</figcaption></figure></div>
<div class="ai-details"><p>{escape(copy["lesion_attribution"])}</p><a href="{prefix}{code}/segmentation.html#step-14">{escape(copy["lesion_link"])}</a></div></section>''',
    ]
    # New workflow captures have real, separately recorded English interfaces.
    media_prefix = 'en-' if code == 'en' else ''
    workflow_features = {}
    for key, media, guide in (
        ('research', ('feature-results.png', 'feature-batch.png'), 'workspace.html#step-10'),
        ('pacs', ('feature-dimse-settings.png', 'feature-dimse-import.gif'), 'pacs.html'),
        ('controls', ('feature-toolbar.gif', 'feature-focus.gif'), 'settings.html'),
    ):
        figures = []
        for name, caption in zip(media, copy[key + '_captions'], strict=True):
            name = media_prefix + name
            still = ''
            if name.endswith('.gif'):
                poster = ', '.join(f'{url} {width}w' for width, url in localized_image_sources(prefix, name[:-4] + '.png'))
                still = f'<source media="(prefers-reduced-motion: reduce)" srcset="{poster}" sizes="{PRODUCT_IMAGE_SIZES["half"]}">'
            figures.append(f'<figure><a href="{localized_image_asset(prefix, name)}" target="_blank" rel="noopener">'
                           f'<picture>{still}<img {localized_image_attributes(prefix, name)} {localized_image_size(name)} '
                           f'alt="{escape(caption)}" loading="lazy"></picture></a><figcaption>{escape(caption)}</figcaption></figure>')
        extra = (f'<a href="{localized_image_asset(prefix, media_prefix + "feature-window-favorites.png")}" target="_blank" rel="noopener">'
                 f'{escape(copy["favorites_link"])}</a> · ' if key == 'controls' else '')
        if key == 'research':
            extra = f'<a href="#documents">{escape(copy["documents_action"])}</a> · '
        workflow_features[key] = (f'<section class="product-feature product-feature-wide" id="{key}">'
                            f'<div class="product-feature-copy"><h2>{escape(copy[key + "_title"])}</h2><p>{escape(copy[key + "_body"])}</p></div>'
                            f'<div class="feature-media-grid">{"".join(figures)}</div><div class="ai-details">{extra}'
                                 f'<a href="{prefix}{code}/{guide}">{escape(copy[key + "_link"])}</a></div></section>')
    for key, image in (("viewing", "feature-mr-reading.png"), ("cpr", media_prefix + "feature-cpr-reference.png"), ("fusion", "feature-fusion.png"), ("analysis", "feature-analysis.gif"), ("documents", "feature-document-sr.png")):
        title = escape(copy[key + "_title"])
        image_url = localized_image_asset(prefix, image)
        if key in ("viewing", "analysis", "documents"):
            media = {
                "viewing": ((image, copy["viewing_caption"]), ("feature-4d.gif", copy["viewing_4d_caption"])),
                "analysis": (("feature-measurements.png", copy["measurement_caption"]), (image, copy["analysis_caption"])),
                "documents": ((image, copy["sr_caption"]), ("feature-document-gsps.png", copy["gsps_caption"])),
            }[key]
            figures = []
            for asset, caption in media:
                url = localized_image_asset(prefix, asset)
                figures.append(f'<figure><a href="{url}" target="_blank" rel="noopener"><img {localized_image_attributes(prefix, asset)} {localized_image_size(asset)} alt="{escape(caption)}" loading="lazy"></a><figcaption>{escape(caption)}</figcaption></figure>')
            feature_rows.append(f'''<section class="product-feature product-feature-wide" id="{key}">
<div class="product-feature-copy"><h2>{title}</h2><p>{escape(copy[key + "_body"])}</p></div>
<div class="feature-media-grid">{"".join(figures)}</div></section>''')
            continue
        feature_rows.append(f'''<section class="product-feature" id="{key}">
<div class="product-feature-copy"><h2>{title}</h2><p>{escape(copy[key + "_body"])}</p></div>
<figure><a href="{image_url}" target="_blank" rel="noopener"><img {localized_image_attributes(prefix, image, "hero")} {localized_image_size(image)} alt="{escape(copy["alt_" + key])}" loading="lazy"></a><figcaption>{escape(copy[key + "_caption"])}</figcaption></figure></section>''')
    feature_rows.insert(0, workflow_features['research'])
    feature_rows.insert(1, workflow_features['pacs'])
    feature_rows.append(workflow_features['controls'])
    topics = "".join(f'<a href="#{anchor}">{escape(label)}</a>' for label, anchor in copy["topics"])
    workflow_cards = []
    for (title, body), (caption, image) in zip(copy["workflow_cards"], copy["workflow_images"], strict=True):
        if code == "en" and "en-" + image in PRODUCT_SCREENSHOTS:
            image = "en-" + image
        image_url = localized_image_asset(prefix, image)
        full_image_url = localized_image_asset(prefix, "feature-zip-drop.png") if image.endswith("feature-zip-drag.gif") else image_url
        full_image_label = ("查看大图：" if code == "zh" else "View full image: ") + caption
        workflow_cards.append(
            f'<article class="workflow-card"><h3>{escape(title)}</h3><p>{escape(body)}</p>'
            f'<figure class="workflow-image"><a href="{full_image_url}" target="_blank" rel="noopener" '
            f'aria-label="{escape(full_image_label)}"><span class="workflow-image-frame">'
            f'<img {localized_image_attributes(prefix, image, "third")} {localized_image_size(image)} alt="{escape(caption)}" loading="lazy"></span></a>'
            f'<figcaption>{escape(caption)}</figcaption></figure></article>'
        )
    guide_names = {'qa-water': ('水模 CT 值与均匀性', 'Water CT number & uniformity'),
                   'qa-noise': ('水中噪声', 'Water noise'), 'qa-air': ('模体外空气', 'External air'),
                   'point-mtf': ('点源 MTF', 'Point-source MTF'), 'ramp-fwhm': ('斜坡线 FWHM', 'Ramp FWHM'),
                   'mpr': ('MPR 重建', 'MPR reconstruction'), 'measurement': ('完成一次测量', 'Make a measurement'),
                   'voi': ('VOI 统计', 'VOI statistics'), 'export': ('导出结果', 'Export results')}
    def guide_links(ids, extra=""):
        return '<nav class="tutorial-links">' + ''.join(f'<a href="{prefix}{code}/{key}.html">{escape(guide_names[key][code == "en"])} →</a>' for key in ids) + extra + '</nav>'
    for i, row in enumerate(feature_rows):
        for key, ids in [('viewing', ['mpr']), ('analysis', ['measurement','voi','export'])]:
            if f'id="{key}"' in row:
                extra = ""
                if key == "viewing" and expanded_viewing:
                    label = "支持的影像与限制" if code == "zh" else "Supported images and limits (Chinese)"
                    extra = f'<a href="{REPO}/blob/{escape(release["tag"])}/docs/image-support.md">{label} →</a>'
                feature_rows[i] = row.replace('</section>', guide_links(ids, extra) + '</section>')
    quality_links = guide_links(['qa-water','qa-noise','qa-air','point-mtf','ramp-fwhm'])
    quality_images = []
    for caption, image in zip(copy["quality_captions"], ("feature-water-qa.png", "feature-mtf.png"), strict=True):
        if code == "en" and "en-" + image in PRODUCT_SCREENSHOTS:
            image = "en-" + image
        image_url = localized_image_asset(prefix, image)
        full_image_label = ("查看大图：" if code == "zh" else "View full image: ") + caption
        quality_images.append(
            f'<figure class="quality-image"><a href="{image_url}" target="_blank" rel="noopener" '
            f'aria-label="{escape(full_image_label)}"><span class="quality-image-frame">'
            f'<img {localized_image_attributes(prefix, image)} {localized_image_size(image)} alt="{escape(caption)}" loading="lazy"></span></a>'
            f'<figcaption>{escape(caption)}</figcaption></figure>'
        )
    theme_images = []
    for caption, image in zip(copy["appearance_captions"], (
        "feature-theme-dark.png", "feature-theme-graphite.png", "feature-theme-light.png",
    ), strict=True):
        image_url = localized_image_asset(prefix, image)
        theme_images.append(
            f'<figure><a href="{image_url}" target="_blank" rel="noopener">'
            f'<img {localized_image_attributes(prefix, image, "third")} {localized_image_size(image)} alt="{escape(caption)}" loading="lazy"></a>'
            f'<figcaption>{escape(caption)}</figcaption></figure>'
        )
    title = "功能图集" if code == "zh" else "Feature gallery"
    body = f'''<main id="main"><div class="gallery-title product-container">
<h1>{title}</h1><a href="index.html#download">{escape(copy["download"])} →</a></div>
<nav class="product-topics product-container" aria-label="{escape(copy["features"])}">{topics}</nav>
{development_notice}
<div id="features"><section class="product-workflow product-container" id="workflow"><div class="workflow-heading"><h2>{escape(copy["workflow_title"])}</h2><p>{escape(copy["workflow_intro"])}</p></div><div class="workflow-grid">{"".join(workflow_cards)}</div></section>
<div class="product-features product-container">{"".join(feature_rows)}</div>
<section class="product-quality product-container" id="quality"><div class="product-feature-copy"><h2>{escape(copy["quality_title"])}</h2><p>{escape(copy["quality_body"])}</p></div><div class="feature-media-grid">{"".join(quality_images)}</div>{quality_links}</section>
<section class="product-appearance product-container" id="appearance"><div class="product-feature-copy"><h2>{escape(copy["appearance_title"])}</h2><p>{escape(copy["appearance_body"])}</p><a class="research-link" href="#controls">{escape(copy["controls_title"])} ↑</a></div>
<div class="theme-media-grid">{"".join(theme_images)}</div></section></div>
<div class="product-container">{download_section(code, release)}</div></main>
{product_footer(code, release)}'''
    return product_document(code, "gallery", f"VoxPlane · {title}", body)


def build(output: Path) -> None:
    manifest = load_json(HELP / "manual.json")
    categories = manifest["categories"]
    chapters = [chapter for category in categories for chapter in load_json(HELP / category["file"])]
    if len({item["id"] for item in chapters}) != len(chapters):
        raise ValueError("Duplicate manual chapter IDs")
    known_ids = {item["id"] for item in chapters}
    aliases = manifest["aliases"]
    for chapter in chapters:
        if any(related not in known_ids and related not in aliases for related in chapter.get("related", [])):
            raise ValueError(f'Unknown related chapter in {chapter["id"]}')
    release = load_json(SITE / "release.json")
    if release["tag"] != "v" + release["version"] or any(
        not re.fullmatch(r"[A-Za-z0-9._-]+", release[key])
        or not re.fullmatch(r"[1-9][0-9]*", release.get(f"{key}_bytes", ""))
        for key in ("macos", "windows_installer", "windows_portable")
    ):
        raise ValueError("Invalid product release metadata")
    output.mkdir(parents=True, exist_ok=True)
    asset_output = output / "assets"
    asset_output.mkdir(exist_ok=True)
    shutil.copy2(ASSETS / "brand/voxplane-mark.svg", asset_output / "voxplane-mark.svg")
    for target, source in PRODUCT_SCREENSHOTS.items():
        shutil.copy2(source, asset_output / target)
        for _, filename, data in product_image_variants(target):
            (asset_output / filename).write_bytes(data)
    for name in ("site-shell.css", "manual.css", "manual.js", "macos.svg", "windows.svg",
                 "product.css", "product.js", "voxplane-zh.mp4", "voxplane-en.mp4"):
        shutil.copy2(SITE / name, asset_output / name)
    # Only explicitly referenced manual assets enter the portable guide. The
    # output directory may also contain product videos or files from older builds.
    manual_assets = {"site-shell.css", "manual.css", "manual.js", "voxplane-mark.svg"}
    license_name = "dcm_qa_mprage-LICENSE.txt"
    shutil.copy2(SCREENS / "2.14" / license_name, asset_output / license_name)
    manual_assets.add(license_name)
    for hero in ("hero-mpr.png", "en-hero-mpr.png"):
        manual_assets.update(name for _, name, _ in product_image_variants(hero))
    used_icons = {item["icon"] for item in categories}
    (asset_output / "icons").mkdir(exist_ok=True)
    for name in used_icons:
        manual_assets.add(f"icons/{name}.svg")
        shutil.copy2(ASSETS / "icons" / f"{name}.svg", asset_output / "icons" / f"{name}.svg")
    used_images = {name for chapter in chapters for name in ([chapter["example"]] if "example" in chapter else chapter.get("examples", []))}
    for name in used_images:
        if name.endswith(".gif"):
            continue  # Animated examples are already included by the tutorial catalog.
        for prefix in ("", "en/"):
            destination = asset_output / "help" / prefix / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            manual_assets.add(destination.relative_to(asset_output).as_posix())
            shutil.copy2(HELP / prefix / name, destination)
    tutorial_output = asset_output / "tutorials"
    tutorial_output.mkdir(exist_ok=True)
    for item in load_json(HELP / "tutorials.json"):
        chapter = next(ch for ch in chapters if ch["id"] == item["chapter"])
        if not any(s.get("messageId", f'manual.{chapter["id"]}.section{i}') == item["section"]
                   for i, s in enumerate(chapter["sections"])):
            raise ValueError(f'Unknown tutorial section: {item["section"]}')
        for code in LANGUAGES:
            for ext in ("gif", "png"):
                manual_assets.add(f'tutorials/{code}-{item["name"]}.{ext}')
            shutil.copy2(HELP / item["sources"][code], tutorial_output / f'{code}-{item["name"]}.gif')
            shutil.copy2(HELP / item["posters"][code], tutorial_output / f'{code}-{item["name"]}.png')
    (output / ".nojekyll").touch()
    shutil.copy2(BENCHMARKS / "import.csv", output / "import.csv")
    for code, directory in (("zh", output), ("en", output / "en-us")):
        directory.mkdir(exist_ok=True)
        (directory / "performance.html").write_text(render_performance(code, release), encoding="utf-8")
        (directory / "index.html").write_text(render_product_home(code, release), encoding="utf-8")
        (directory / "features.html").write_text(render_features(code, release), encoding="utf-8")
    with ZipFile(output / OFFLINE_ARCHIVE, "w", ZIP_DEFLATED, compresslevel=3) as guide:
        for name in sorted(manual_assets):
            guide.write(asset_output / name, "assets/" + name)
        guide.writestr("index.html", """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>VoxPlane · 操作手册 · Manual</title><link rel="stylesheet" href="assets/site-shell.css">
<link rel="stylesheet" href="assets/manual.css"></head><body><main class="home-main home-copy">
<img src="assets/voxplane-mark.svg" width="64" height="64" alt=""><h1>VoxPlane</h1>
<p><a href="zh/index.html">简体中文 · 操作手册</a></p>
<p><a href="en/index.html" lang="en">English · Manual</a></p></main></body></html>""")
        for code, language in LANGUAGES.items():
            messages = load_json(ASSETS / "languages" / f'{language["pack"]}.json')["messages"]
            directory = output / code
            directory.mkdir(exist_ok=True)
            for chapter in chapters:
                filename = f'{chapter["id"]}.html'
                args = chapter, categories, chapters, messages, code, aliases
                (directory / filename).write_text(render_page(*args), encoding="utf-8")
                guide.writestr(f"{code}/{filename}", render_page(*args, offline=True))
            args = categories, chapters, messages, code
            (directory / "index.html").write_text(render_landing(*args), encoding="utf-8")
            guide.writestr(f"{code}/index.html", render_landing(*args, offline=True))
    print(f"Built {len(chapters)} chapters in {len(LANGUAGES)} languages at {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Output directory for static pages")
    build(parser.parse_args().output)
