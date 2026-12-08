"""Collect live UI assets and dynamically aliased isotome / qt_export modules."""
from pathlib import Path

pkg_root = Path(__file__).resolve().parents[2] / "src/voxplane"
qml_root = pkg_root / "qml"
datas = []
for source in sorted(qml_root.rglob("*")):
    if not source.is_file():
        continue
    relative = source.relative_to(qml_root)
    if relative.parts[:2] == ("assets", "icons") and source.suffix.lower() == ".png":
        continue
    if "__pycache__" in relative.parts or source.name.startswith("."):
        continue
    datas.append((str(source), str(Path("voxplane/qml") / relative.parent)))

qt_export_root = pkg_root / "qt_export"
hiddenimports = [
    "isotome_core",
    "isotome_pacs",
    "isotome_ai",
    "voxplane.qt_export",
    *(
        f"voxplane.qt_export.{path.stem}"
        for path in sorted(qt_export_root.glob("*.py"))
        if path.name != "__init__.py"
    ),
]
