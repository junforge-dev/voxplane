"""Check that the published manual stays complete and self-contained."""

from hashlib import sha256
from html.parser import HTMLParser
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from urllib.parse import urlsplit
import json
import sys
from io import BytesIO

import pytest
from PIL import Image, ImageCms


ROOT = Path(__file__).resolve().parents[1]
SPEC = spec_from_file_location("build_manual_site", ROOT / "scripts/build_manual_site.py")
SITE = module_from_spec(SPEC)
SPEC.loader.exec_module(SITE)


def test_site_index_works_without_desktop_packages(monkeypatch):
    # A developer checkout may already have the desktop application installed.
    for name in ("voxplane", "voxplane.core.manual_index", "isotome_core"):
        monkeypatch.setitem(sys.modules, name, None)
    site = module_from_spec(SPEC)
    SPEC.loader.exec_module(site)
    assert site.section_id({"id": "import"}, 0) == "import"
    assert site.section_id({}, 1) == "step-2"


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.references = []
        self.images = []
        self.videos = []
        self.previews = []
        self.metadata = {}
        self.classes = set()

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        self.classes.update(attributes.get('class', '').split())
        if tag == 'img':
            self.images.append(attributes)
        if tag == 'a' and 'data-scene' in attributes:
            self.previews.append(attributes)
        if tag == 'meta' and 'property' in attributes:
            self.metadata[attributes['property']] = attributes['content']
        if tag == 'video':
            self.videos.append(attributes)
        for name in ("href", "src"):
            if name in attributes:
                self.references.append(attributes[name])
        if 'srcset' in attributes:
            self.references.extend(candidate.strip().split()[0] for candidate in attributes['srcset'].split(','))


def test_new_workflow_media_are_localized_and_have_reduced_motion_stills(tmp_path):
    SITE.build(tmp_path)
    for page, media_prefix in ((tmp_path / 'features.html', ''), (tmp_path / 'en-us/features.html', 'en-')):
        source = page.read_text(encoding='utf-8')
        assert 'id="pacs"' in source and 'href="#pacs"' in source
        assert 'id="controls"' in source and 'href="#controls"' in source
        for name in ('feature-dimse-import', 'feature-toolbar', 'feature-focus'):
            assert f'{media_prefix}{name}-animated-' in source
            assert f'{media_prefix}{name}-640.webp' in source
        for name in ('feature-water-qa', 'feature-workspace-overview'):
            assert f'{media_prefix}{name}-' in source
        assert source.count('media="(prefers-reduced-motion: reduce)"') >= 4
        links = Links()
        links.feed(source)
        release = json.loads((SITE.SITE / 'release.json').read_text())
        assert ('development-note' in links.classes) == (release['version'] in SITE.PRE_RESULTS_RELEASES)
        for ref in links.references:
            if not urlsplit(ref).scheme and not ref.startswith('#'):
                assert (page.parent / urlsplit(ref).path).exists(), ref


def test_generated_manual_has_all_chapters_and_local_assets(tmp_path):
    SITE.build(tmp_path)
    manifest = json.loads((SITE.HELP / "manual.json").read_text(encoding="utf-8"))
    chapter_ids = [chapter["id"] for category in manifest["categories"]
                   for chapter in json.loads((SITE.HELP / category["file"]).read_text(encoding="utf-8"))]
    for language in ("zh", "en"):
        pages = list((tmp_path / language).glob("*.html"))
        assert len(pages) == len(chapter_ids) + 1
        landing = (tmp_path / language / "index.html").read_text(encoding="utf-8")
        assert "site-shell.css" in landing
        assert "manual.css?v=" in landing
        assert 'class="site-header"' in landing
        assert 'class="site-nav"' in landing
        assert 'class="home-visual"' in landing
        assert 'hero-mpr-' in landing
        assert ('入门与导入' if language == 'zh' else 'Getting started &amp; importing') in landing
        assert landing.count('href="quick-start.html"') == 1
        assert landing.count('data-search=') == len(chapter_ids)
        for chapter_id in chapter_ids:
            page = tmp_path / language / f"{chapter_id}.html"
            source = page.read_text(encoding="utf-8")
            assert "<h1>" in source
            assert 'class="step' in source
            assert 'class="site-header"' in source
            links = Links()
            links.feed(source)
            for reference in links.references:
                parsed = urlsplit(reference)
                if parsed.scheme or parsed.netloc or not parsed.path:
                    continue
                target = (page.parent / parsed.path).resolve()
                assert target.is_relative_to(tmp_path.resolve()), reference
                assert target.is_file(), f"{page}: {reference}"
                if parsed.fragment:
                    assert f'id="{parsed.fragment}"' in target.read_text(encoding="utf-8")
    assert "快速开始" in (tmp_path / "zh/quick-start.html").read_text(encoding="utf-8")
    assert "Quick start" in (tmp_path / "en/quick-start.html").read_text(encoding="utf-8")


def test_home_previews_use_real_localized_images_and_load_one_initially():
    release = SITE.load_json(SITE.SITE / "release.json")
    for language, prefix in (("zh", ""), ("en", "en-")):
        source = SITE.render_product_home(language, release)
        links = Links()
        links.feed(source)
        assert [view["data-scene"] for view in links.previews] == ["mpr", "volume", "fusion", "segmentation"]
        assert sum("srcset" in image for image in links.images) == 1
        root = "https://junforge-dev.github.io/voxplane/"
        assert links.metadata["og:url"] == root + ("en-us/" if prefix else "")
        assert links.metadata["og:image"] == SITE.product_image_asset(root, prefix + "hero-mpr.png")
        assert links.metadata["og:image:alt"] == links.previews[0]["data-description"]
        for index, name in enumerate(("hero-mpr.png", "hero-volume.png", "feature-fusion.png", "feature-organ-segmentation.png")):
            view = links.previews[index]
            asset = prefix + name
            parent = "../" if prefix else ""
            assert view["href"] == SITE.product_image_asset(parent, asset)
            assert view["data-description"].strip()
            assert view["data-sources"] == ", ".join(
                f"{url} {width}w" for width, url in SITE.product_image_sources(parent, asset)
            )
            # Keep every secondary view out of the initial network requests.
            if index:
                assert all(Path(name).stem not in image.get("src", "") for image in links.images)


def test_feature_index_links_match_both_languages_and_public_manual():
    import re

    chapters = {chapter["id"] for path in (SITE.HELP / "chapters").glob("*.json")
                for chapter in SITE.load_json(path)}
    release = SITE.load_json(SITE.SITE / "release.json")
    for filename, language in (("README.md", "zh"), ("README.en.md", "en")):
        text = (ROOT / filename).read_text(encoding="utf-8")
        # Keep terms searchable on GitHub and in text-only clones, including optional tools.
        for term in ("DICOMweb", "DIMSE", "HTJ2K", "MinIP", "CPR", "SUVbw", "GSPS", "NRRD",
                     "TotalSegmentator", "MONAI", "PyRadiomics", "MTF", "FWHM"):
            assert term in text, (filename, term)
        targets = re.findall(r"https://junforge-dev\.github\.io/voxplane/(zh|en)/([\w-]+)\.html", text)
        assert targets and all(lang == language and key in chapters for lang, key in targets)
        assert {key for _, key in targets} == chapters
        headings = {heading.lower().replace(" ", "-") for heading in re.findall(r"^###? (.+)$", text, re.M)}
        for fragment in re.findall(r"\]\(#([^)]+)\)", text):
            assert fragment in headings, (filename, fragment)
        for path in re.findall(r'\]\(((?:docs|src)/[^)#]+)', text):
            assert (ROOT / path).exists(), (filename, path)
        for path in re.findall(r'<img src="([^"]+)"', text):
            assert (ROOT / path).is_file(), (filename, path)
        for key in ("macos", "windows_installer", "windows_portable"):
            assert f'/releases/download/{release["tag"]}/{release[key]}' in text


def test_manual_distinguishes_read_only_document_review_from_mask_import():
    for name in ("zh-CN", "en-US", "pt-BR"):
        messages = SITE.load_json(SITE.ASSETS / "languages" / f"{name}.json")["messages"]
        for key in ("manual.management.section2.body", "manual.faq.section3.body"):
            assert "SR" in messages[key] and "GSPS" in messages[key]
            assert "RTSTRUCT" in messages[key]


def test_product_home_is_bilingual_and_keeps_manual_urls(tmp_path):
    SITE.build(tmp_path)
    release = json.loads((SITE.SITE / "release.json").read_text(encoding="utf-8"))
    for page, heading, manual in (
        (tmp_path / "index.html", "轻量 DICOM 阅片器", "zh/index.html"),
        (tmp_path / "en-us/index.html", "Lightweight DICOM viewer", "en/index.html"),
    ):
        source = page.read_text(encoding="utf-8")
        assert heading in source.replace("<br>", "")
        assert "#download" in source
        assert "v" + release["version"] in source
        for key in ("macos", "windows_installer", "windows_portable"):
            assert f'/releases/download/{release["tag"]}/{release[key]}' in source
        assert manual in source
        assert 'class="site-brand"' in source
        assert ('产品主页' if page.parent == tmp_path else 'Product home') not in source
        assert "hero-mpr-" in source
        # The poster is the existing hero. Only a deliberate click loads the movie.
        homepage = Links()
        homepage.feed(source)
        assert len(homepage.videos) == 1
        video = homepage.videos[0]
        assert video['preload'] == 'none'
        assert 'controls' in video and 'playsinline' in video
        assert 'autoplay' not in video and 'src' not in video and '<source src=' not in source
        prefix, language = ('', 'zh') if page.parent == tmp_path else ('../', 'en')
        movie = f'voxplane-{language}.mp4'
        assert SITE.site_asset(prefix, movie) in homepage.references
        assert any(href.endswith('/docs/screenshots/2.15') for href in homepage.references)
        assert SITE.site_asset(prefix, 'product.js') in homepage.references
        assert (tmp_path / 'assets' / movie).read_bytes()[4:8] == b'ftyp'
        assert 'aria-controls="product-demo"' in source
        assert len([img for img in homepage.images if 'srcset' in img]) == 1
        assert all('feature-fusion' not in img['src'] for img in homepage.images)
        assert 'href="features.html"' in source
        assert 'href="#performance"' in source
        assert '0.418' in source.split('</h1>', 1)[0]
        assert source.count('name="input-format"') == 2
        for key in ("macos", "windows_installer", "windows_portable"):
            assert f'{int(release[key + "_bytes"]) / 1e6:.1f} MB' in source
        for source_type, expected in (
            ("folder", ("525.21", "0.308", "0.729", "1.140", "1.592", "1,890.74", "0.418", "1.740", "3.703", "4.522*")),
            ("zip", ("299.78", "0.494", "0.913", "1.335", "1.760", "1,079.23", "1.108", "2.448", "4.215", "5.214*")),
        ):
            table = source.split(f'id="{source_type}-data"')[1].split("</table>")[0]
            assert table.count('<th scope="row">') == 3
            assert all('>' + value + '<' in table for value in expected)
        assert "2,048" in source and "1,024" not in source
        report = page.with_name("performance.html")
        details = report.read_text(encoding="utf-8")
        assert 'href="performance.html"' in source
        for expected in ("0.418", "1.740", "0.942", "4.642", "3.690", "9.924", "16.525", "17.813*"):
            assert f">{expected}<" in details
        assert "2,048" in details and "1,791" in details
        assert "89b45ffb" in details and "7de0a455" in details
        assert (tmp_path / "import.csv").read_bytes() == (SITE.BENCHMARKS / "import.csv").read_bytes()
        check_page_links(report, tmp_path)
        check_page_links(page, tmp_path)
        page = page.with_name("features.html")
        source = page.read_text(encoding="utf-8")
        assert "feature-fusion.png" in source
        assert "feature-pacs.png?v=" in source
        assert "feature-zip-drag-" in source
        assert "feature-zip-drop.png?v=" in source
        assert "feature-workspace-overview.png?v=" in source
        assert "feature-workspace.png" not in source
        assert source.count('class="workflow-card"') == 3
        assert "feature-4d.gif" in source
        assert 'id="ai"' in source and 'href="#ai"' in source
        assert 'id="lesion-ai"' in source
        assert "TotalSegmentator" in source
        assert "feature-ai-segmentation.gif?v=" in source
        assert ("feature-organ-segmentation.png?v=" if page.parent == tmp_path else "en-feature-organ-segmentation.png?v=") in source
        assert ("feature-lung-nodule.png?v=" if page.parent == tmp_path else "en-feature-lung-nodule.png?v=") in source
        assert ("feature-lung-radiomics.png?v=" if page.parent == tmp_path else "en-feature-lung-radiomics.png?v=") in source
        assert ("feature-ai-settings.png?v=" if page.parent == tmp_path else "en-feature-ai-settings.png?v=") in source
        lesion = source.split('id="lesion-ai"', 1)[1].split("</section>", 1)[0]
        assert ("合成 CT" if language == "zh" else "synthetic CT") in lesion
        assert "LIDC-IDRI" not in lesion
        assert f'{language}/segmentation.html#step-14' in lesion
        assert "Jakob Wasserthal" in source
        assert ("一键安装器官分割工具" if page.parent == tmp_path else "install the organ segmentation tool in Settings → AI") in source
        assert "feature-water-qa.png" in source
        assert "feature-mtf.png" in source
        assert 'feature-mtf.png?v=' in source
        assert 'class="product-quality product-container"' in source
        assert source.count('href="#quality"') == 1
        assert ('图像质量分析</a>' if page.parent == tmp_path else 'Image-quality analysis</a>') in source
        assert source.count('class="product-topics product-container"') == 1
        assert source.count('class="feature-media-grid"') >= 3
        assert 'feature-measurements.png?v=' in source
        for theme in ("dark", "graphite", "light"):
            assert f'feature-theme-{theme}.png?v=' in source
        assert 'id="appearance"' in source
        assert ('中性深灰' if page.parent == tmp_path else 'Neutral gray') in source
        assert ("适合你的外观与操作习惯" if page.parent == tmp_path else "Appearance and controls") in source
        assert ("从二维切片到三维重建" if page.parent == tmp_path else "From 2D slices to 3D reconstruction") in source
        assert ("DICOM SR" if page.parent == tmp_path else "DICOM SR") in source
        assert 'id="workflow"' in source
        assert 'class="workflow-grid"' in source
        assert ("PACS 查询" if page.parent == tmp_path else "PACS query") in source
        assert 'class="site-header"' in source
        assert "site-shell.css?v=" in source
        assert "product.css?v=" in source
        check_page_links(page, tmp_path)
    for code in ("zh", "en"):
        landing = (tmp_path / f"{code}/index.html").read_text()
        assert ("影像组学" if code == "zh" else "radiomics") in landing
        ai_setup_page = (tmp_path / f"{code}/ai-setup.html").read_text()
        assert "ai-settings-voxplane-2.13.0.png" in ai_setup_page
        assert f"../assets/tutorials/{code}-organ-segmentation.gif" in ai_setup_page
        assert "TotalSegmentator" in ai_setup_page
        seg_page = (tmp_path / f"{code}/segmentation.html").read_text()
        assert f"../assets/tutorials/{code}-lung-nodule.gif" in seg_page
        assert f"../assets/tutorials/{code}-lung-radiomics.gif" in seg_page
        for page in (ai_setup_page, seg_page):
            assert "LIDC-IDRI" not in page
            assert "https://huggingface.co/MONAI/lung_nodule_ct_detection" in page
            assert "https://pyradiomics.readthedocs.io/" in page
        cpr_page = (tmp_path / f"{code}/cpr.html").read_text()
        assert "当前 CPR 导出格式为 PNG" not in cpr_page
        assert "CSV / PDF" in cpr_page
    assert (tmp_path / "zh/index.html").is_file()
    assert (tmp_path / "en/index.html").is_file()


def check_page_links(page, tmp_path):
    links = Links()
    links.feed(page.read_text(encoding="utf-8"))
    for reference in links.references:
        parsed = urlsplit(reference)
        if parsed.scheme or parsed.netloc:
            continue
        target = (page.parent / parsed.path).resolve() if parsed.path else page
        assert target.is_relative_to(tmp_path.resolve()), reference
        assert target.is_file(), f"{page}: {reference}"
        if parsed.fragment:
            assert f'id="{parsed.fragment}"' in target.read_text(encoding="utf-8")


@pytest.mark.parametrize("host", ["mac", "win"])
def test_home_rejects_missing_benchmark_trials_and_wrong_preview_metadata(tmp_path, host):
    rows = (SITE.BENCHMARKS / "import.csv").read_text().splitlines()
    path = tmp_path / "sample.csv"
    rows = [rows[0], *(row for row in rows if row.startswith(host + ","))]
    earlier = rows[1].rsplit(",", 1)[0] + ",0"
    wrong_build = rows[1].replace(SITE.BENCHMARK_BUILDS[host], "other")
    for bad in (rows[2:], [rows[1], *rows[1:]], [rows[1].replace(",False,", ",True,"), *rows[2:]],
                [earlier, *rows[2:]], [wrong_build, *rows[2:]]):
        path.write_text("\n".join([rows[0], *bad]))
        with pytest.raises(ValueError, match="Unexpected CT sample"):
            SITE.ct_timings(path, host)


def test_manual_rich_text_escapes_untrusted_markup():
    assert SITE.rich("<script>x</script> **重点** `Ctrl+O`") == (
        "&lt;script&gt;x&lt;/script&gt; <strong>重点</strong> <strong>Ctrl+O</strong>"
    )


def test_manual_paragraphs_keep_emphasis_and_escape_html():
    assert SITE.paragraphs('**Save** first.\n\nA < B\nNext line') == (
        '<p><strong>Save</strong> first.</p><p>A &lt; B<br>Next line</p>'
    )


@pytest.mark.parametrize("locale", ["zh-CN", "en-US", "pt-BR"])
def test_ai_instructions_use_current_controls_and_preserve_demo_guidance(locale):
    messages = SITE.load_json(SITE.ASSETS / "languages" / f"{locale}.json")["messages"]
    setup = messages["manual.ai-setup.section0.body"]
    for key in ("ai.models", "ai.enable", "ai.purpose.totalseg", "ai.purpose.nodules"):
        assert messages[key] in setup
    for section in ("manual.ai-setup.section3", "manual.segmentation.ctTasks"):
        for key in ("ctAi.workspace", "ctAi.radiomics"):
            assert messages[key] in messages[f"{section}.body"]
    for section in ("manual.ai-setup.section5", "manual.segmentation.ctTasks", "manual.segmentation.auto2"):
        assert messages["autoSeg.cancel"] in messages[f"{section}.body"]

    synthetic = {"zh-CN": "合成 CT", "en-US": "synthetic CT", "pt-BR": "TC sintética"}[locale]
    for name, action in (("lung-nodule", "ctAi.locate"), ("lung-radiomics", "ctAi.export")):
        text = messages[f"manual.tutorial.{name}.caption"]
        assert synthetic in text and messages[action] in text
        assert "LIDC-IDRI" not in text

    # Keep the in-app and web descriptions aligned, including older recordings.
    for item in SITE.load_json(SITE.HELP / "tutorials.json"):
        if item["name"] in {"lung-radiomics", "lung-nodule", "toolbar-customization", "language-pack"}:
            caption = messages[f"manual.tutorial.{item['name']}.caption"]
            if locale[:2] in item["captions"]:
                assert item["captions"][locale[:2]] == caption


def test_ct_analysis_fallback_matches_the_localized_instructions():
    chapters = SITE.load_json(SITE.HELP / "chapters/mpr-segmentation.json")
    fallback = {s["messageId"]: s for chapter in chapters for s in chapter["sections"]}
    messages = SITE.load_json(SITE.ASSETS / "languages/zh-CN.json")["messages"]
    for key in ("manual.ai-setup.section3", "manual.ai-setup.section5",
                "manual.segmentation.auto2", "manual.segmentation.ctTasks"):
        for field in ("title", "body"):
            assert fallback[key][field] == messages[f"{key}.{field}"]


def test_ct_examples_use_the_same_current_captures_for_product_and_tutorials():
    demos = {d["name"]: d for d in SITE.load_json(SITE.HELP / "tutorials.json")}
    for code, prefix in (("zh", ""), ("en", "en-")):
        for name in ("lung-nodule", "lung-radiomics"):
            item = demos[name]
            section = SITE.tutorial(item, code)
            poster = SITE.HELP / item["posters"][code]
            assert SITE.PRODUCT_SCREENSHOTS[f"{prefix}feature-{name}.png"] == poster
            for key, ext in (("sources", "gif"), ("posters", "png")):
                asset = SITE.HELP / item[key][code]
                assert asset.name == f"{name}-voxplane-2.15.0.{ext}"
                version = sha256(asset.read_bytes()).hexdigest()[:12]
                assert f"../assets/tutorials/{code}-{name}.{ext}?v={version}" in section


def test_tutorials_are_opt_in_and_all_assets_and_section_targets_exist(tmp_path):
    SITE.build(tmp_path)
    for code in ('zh', 'en'):
        for chapter in ('local-import', 'measurement', 'mpr', '4d', 'volume', 'segmentation', 'pacs', 'settings', '2d'):
            page = tmp_path / code / f'{chapter}.html'
            source = page.read_text(encoding='utf-8')
            assert 'class="tutorial"' in source
            assert 'data-animation=' in source
            assert 'aria-pressed="false"' in source
            assert '<img src="../assets/tutorials/' in source
            links = Links()
            links.feed(source)
            for reference in links.references:
                parsed = urlsplit(reference)
                if parsed.scheme or parsed.netloc or not parsed.path:
                    continue
                assert (page.parent / parsed.path).is_file(), reference
        segmentation = (tmp_path / code / 'segmentation.html').read_text(encoding='utf-8')
        assert f'../assets/tutorials/{code}-ai-workflow' in segmentation


def test_chapter_search_includes_shortcuts_and_section_titles(tmp_path):
    SITE.build(tmp_path)
    for code in ('zh', 'en'):
        for page in ('index', 'workspace'):
            source = (tmp_path / code / f'{page}.html').read_text(encoding='utf-8')
            assert 'ctrl+shift+o' in source
            assert '⇧⌘o' in source


def test_home_loads_responsive_compressed_images_and_preserves_full_size_links(tmp_path):
    SITE.build(tmp_path)
    for page in (tmp_path / 'index.html', tmp_path / 'en-us/index.html'):
        parsed = Links()
        parsed.feed(page.read_text())
        parsed.feed(page.with_name("features.html").read_text())
        screenshots = [img for img in parsed.images if 'hero-mpr' in img['src'] or 'feature-' in img['src']]
        assert len(screenshots) >= 14
        for img in screenshots:
            assert urlsplit(img['src']).path.endswith('.webp')
            assert img['decoding'] == 'async'
            if page.parent.name == 'en-us':
                assert Path(urlsplit(img['src']).path).name.startswith('en-')
            assert int(img['width']) > 0 and int(img['height']) > 0
            candidates = [part.strip().split() for part in img['srcset'].split(',')]
            assert len(candidates) >= 2
            assert img['sizes']
            for url, width in candidates:
                with Image.open(page.parent / urlsplit(url).path) as decoded:
                    assert decoded.width == int(width.removesuffix('w'))
                    assert decoded.width <= 1600
                    if 'feature-ai-segmentation' in img['src']:
                        assert decoded.n_frames == 4, 'Animation and its still poster must not overwrite each other'
            if 'hero-mpr' in img['src']:
                assert img['fetchpriority'] == 'high' and img.get('loading') != 'lazy'
                assert (page.parent / urlsplit(img['src']).path).stat().st_size < 400_000
            else:
                assert img['loading'] == 'lazy'
        # Full-size image links remain available, but are not requested as inline images.
        assert any(urlsplit(link).path.endswith('feature-mtf.png') for link in parsed.references)


def test_webp_animation_preserves_frames_timing_and_loop(tmp_path):
    source = tmp_path / 'demo.gif'
    frames = [Image.new('RGB', (120, 80), color) for color in ('red', 'green', 'blue')]
    frames[0].save(source, save_all=True, append_images=frames[1:], duration=[100, 240, 380], loop=2)
    assert hasattr(SITE, 'encode_webp'), 'Site images need a frame-preserving encoder'
    encoded = SITE.encode_webp(source, 'fixture-v1', 60)
    with Image.open(BytesIO(encoded)) as result:
        assert result.size == (60, 40)
        assert result.n_frames == 3 and result.info['loop'] == 2
        durations = []
        for index in range(result.n_frames):
            result.seek(index)
            result.load()
            durations.append(result.info['duration'])
        assert durations == [100, 240, 380]


def test_webp_keeps_screenshot_color_profile_and_transparency(tmp_path):
    source = tmp_path / 'profile.png'
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()
    Image.new('RGBA', (80, 40), (20, 120, 200, 120)).save(source, icc_profile=profile)
    with Image.open(BytesIO(SITE.encode_webp(source, 'profile-v1', 40))) as decoded:
        assert decoded.info.get('icc_profile') == profile
        assert decoded.getpixel((20, 10))[3] == 120


def test_external_results_section_uses_localized_source_screenshots_and_release_details():
    release = json.loads((SITE.SITE / "release.json").read_text())
    for code, prefix, label in (("zh", "", "核对外部标注"), ("en", "en-", "Review external annotations")):
        page = SITE.render_features(code, release)
        assert label in page and 'id="documents"' in page
        assert 'href="#documents"' in page
        for kind in ("sr", "gsps"):
            assert f"{prefix}feature-document-{kind}.png?v=" in page
        assert "MTF50" in page and "MTF10" in page
        assert f'/releases/tag/{release["tag"]}' in page

def test_analysis_page_explains_dicom_tag_replacement_and_image_review(monkeypatch):
    monkeypatch.setattr(SITE, "encode_webp", lambda *_: b"preview")
    release = json.loads((SITE.SITE / "release.json").read_text())
    for lang, rule, review in (
        ("zh", "替换 StackID", "逐帧检查"),
        ("en", "replaces StackID", "review every frame"),
    ):
        page = SITE.render_features(lang, release)
        assert rule in page and "ConvolutionKernel" in page
        assert review in page


def test_home_connects_workspace_results_to_the_guide_and_current_downloads():
    release = json.loads((SITE.SITE / "release.json").read_text())
    for lang, prefix, label in (("zh", "", "CT 批量统计"), ("en", "../", "CT batch")):
        for version in ("2.10.0", "2.13.0", "2.14.0", "2.15.0"):
            page = SITE.render_features(lang, {k: v.replace(release["version"], version)
                                                    for k, v in release.items()})
            home = SITE.render_product_home(lang, {k: v.replace(release["version"], version)
                                                   for k, v in release.items()})
            notice = "2.15.0 开发版" if lang == "zh" else "2.15.0 preview"
            assert (notice in home) == (version != "2.15.0")
            if version == "2.15.0":
                assert "v2.15.0 · Apple M5" in home
                assert ("首图可在扫描中打开" if lang == "zh" else "during import") in home
            assert 'href="#research"' in page and 'id="research"' in page
            assert ('class="development-note' in page) == (version == "2.10.0")
            viewing = page.split('id="viewing"')[1].split("</section>")[0]
            if version == "2.15.0":
                for item in ("XA", "RF", "ES", "XC", "CR", "DX", "US", "SC"):
                    assert item in viewing
            assert (f'/blob/v{version}/docs/image-support.md' in viewing) == (version == "2.15.0")
            assert label in page.split('id="research"')[1].split("</section>")[0]
            assert f'href="{prefix}{lang}/workspace.html#step-10"' in page
            assert f'href="{prefix}{SITE.OFFLINE_ARCHIVE}" download' in page
            assert f'/releases/download/v{version}/VoxPlane-{version}-macos-arm64.dmg' in page
            for image in ("feature-results.png", "feature-batch.png", "hero-mpr.png"):
                name = ("en-" if lang == "en" else "") + image
                assert SITE.PRODUCT_SCREENSHOTS[name].parent == SITE.SCREENS / "2.15"
                assert SITE.PRODUCT_SCREENSHOTS[name].name.endswith(f"{SITE.LANGUAGES[lang]['pack']}.png")
            assert ("未经 Apple 公证" if lang == "zh" else "not notarized") in page


def test_product_preview_distinguishes_candidate_from_downloadable_release():
    release = json.loads((SITE.SITE / "release.json").read_text())
    for code, label in (("zh", "2.10.0 预览"), ("en", "2.10.0 preview")):
        for version in ("2.9.0", "2.10.0"):
            page = SITE.render_features(code, {key: value.replace(release["version"], version)
                                                   for key, value in release.items()})
            assert (label in page) == (version == "2.9.0")
            assert f'/releases/download/v{version}/VoxPlane-{version}-macos-arm64.dmg' in page
            if version == "2.9.0":
                assert "/releases/download/v2.10.0/" not in page
                assert label in page.split('id="documents"')[1].split("</section>")[0]


def test_downloadable_manual_is_self_contained_without_the_product_site(tmp_path):
    from zipfile import ZipFile
    SITE.build(tmp_path)
    archive = 'VoxPlane-manual.zip'
    for language in ('zh', 'en'):
        landing = (tmp_path / language / 'index.html').read_text(encoding='utf-8')
        assert f'href="../{archive}"' in landing and 'id="offline"' in landing
    offline = tmp_path / 'offline'
    with ZipFile(tmp_path / archive) as bundle:
        assert bundle.testzip() is None
        assert b"Chris Rorden" in bundle.read("assets/dcm_qa_mprage-LICENSE.txt")
        assert not any(name.endswith(('.mp4', '.zip')) for name in bundle.namelist())
        for item in SITE.load_json(SITE.HELP / "tutorials.json"):
            if item["name"] in ("lung-nodule", "lung-radiomics"):
                for lang in ("zh", "en"):
                    for key, ext in (("sources", "gif"), ("posters", "png")):
                        dest = f'assets/tutorials/{lang}-{item["name"]}.{ext}'
                        assert bundle.read(dest) == (SITE.HELP / item[key][lang]).read_bytes()
        bundle.extractall(offline)
    assert (offline / 'index.html').is_file()
    assert len(list(offline.rglob('*.gif'))) == 2 * len(SITE.load_json(SITE.HELP / 'tutorials.json'))
    assert len(list(offline.rglob('*.html'))) == 1 + sum(len(list((tmp_path / code).glob('*.html'))) for code in ('zh', 'en'))
    for page in offline.rglob('*.html'):
        parser = Links()
        parser.feed(page.read_text(encoding='utf-8'))
        for ref in parser.references:
            url = urlsplit(ref)
            if not url.scheme and url.path:
                dest = (page.parent / url.path).resolve()
                assert dest.is_relative_to(offline.resolve()) and dest.is_file(), (page, ref)


@pytest.mark.parametrize("version", ["2.14", "2.15"])
def test_public_ct_in_the_films_keeps_its_own_credits_and_frames(version):
    credits = (SITE.SCREENS / version / "README.md").read_text(encoding="utf-8")
    assert "Armato SG III" in credits and "https://doi.org/10.7937/K9/TCIA.2015.LO9QL9SX" in credits
    assert "Fedorov A" in credits and "https://doi.org/10.7937/TCIA.2018.H7UMFURQ" in credits
    assert "https://creativecommons.org/licenses/by/3.0/" in credits
    for code in ("zh", "en"):
        with Image.open(SITE.SCREENS / f"2.14/lung-candidate-{code}.png") as frame:
            assert frame.size == (1440, 900)  # render_product_demo uses fixed pixel crops.
