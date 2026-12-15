"""安装包元数据、资源格式转换；不读取或打包用户影像。"""

from __future__ import annotations

import hashlib
from importlib.util import find_spec
import json
import re
import shutil
import tomllib
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "VoxPlane"
# Match the runtime process identity and installed shortcuts.
BUNDLE_ID = "com.junliu.voxplane"


def app_version(root: Path = PROJECT_ROOT) -> str:
    with (root / "pyproject.toml").open("rb") as stream:
        version = tomllib.load(stream)["project"]["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("安装包版本必须使用 major.minor.patch 数字格式。")
    return version


def prepare_manual(source: Path, output: Path) -> None:
    """Generate only the referenced stills. Crops use the original pixel grid."""
    from PIL import Image

    def read(name):
        return json.loads((source / name).read_text(encoding="utf-8"))

    names = set()
    for category in read("manual.json")["categories"]:
        for chapter in read(category["file"]):
            names.update(chapter.get("examples", []))
            if chapter.get("example", "").endswith(".png"):
                names.add(chapter["example"])
    stills = {prefix + name for name in names for prefix in ("", "en/")}
    for tutorial in read("tutorials.json"):
        stills.update(tutorial["posters"].values())

    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)
    index = {}
    for name in sorted(stills):
        path = source / name
        filename = hashlib.sha256(path.read_bytes()).hexdigest()[:24] + ".webp"
        index[name] = filename
        if not (output / filename).exists():
            with Image.open(path) as image:
                image.save(output / filename, quality=82, method=4, icc_profile=image.info.get("icc_profile", b""))
    (output / "index.json").write_text(json.dumps(index, sort_keys=True), encoding="utf-8")


def prepare_dicom_data(output: Path) -> None:
    """Stage highdicom dictionaries and profiles without JSON indentation."""
    spec = find_spec("highdicom")
    if spec is None or not spec.origin:
        raise FileNotFoundError("Cannot find the highdicom package.")
    source = Path(spec.origin).parent
    if output.exists():
        shutil.rmtree(output)
    for path in source.rglob("*"):
        if (not path.is_file() or "__pycache__" in path.parts
                or path.suffix in {".py", ".pyc", ".pyo", ".pyd", ".so"}):
            continue
        destination = output / path.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == ".json":
            data = json.loads(path.read_bytes())
            destination.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        else:
            shutil.copyfile(path, destination)


def prepare_assets(root: Path = PROJECT_ROOT) -> Path:
    """生成安装图标和离线手册配图，保留官网与源码使用的原始素材。"""
    from PIL import Image

    output = root / "build" / "installer-assets"
    output.mkdir(parents=True, exist_ok=True)
    prepare_dicom_data(output / "highdicom")
    prepare_manual(root / "src/voxplane/qml/assets/help", output / "compact")
    with Image.open(root / "src/voxplane/qml/assets/brand/voxplane-mark.png") as source:
        icon = source.convert("RGBA")
        if icon.width != icon.height:
            raise ValueError("应用品牌图标必须是正方形。")
        icon.save(output / "app.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
        # Include Retina representations explicitly; keep the shared brand and alpha.
        icon.resize((1024, 1024), Image.Resampling.LANCZOS).save(output / "app.icns")
        icon.resize((256, 256), Image.Resampling.LANCZOS).save(output / "wizard-logo.png")
    return output
