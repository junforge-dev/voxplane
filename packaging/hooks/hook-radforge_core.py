"""Collect radforge_core bundled standalone message catalogs."""
from pathlib import Path

root = Path(__file__).resolve().parents[2] / "packages/radforge-core/src/radforge_core/data"
datas = []
for source in sorted(root.rglob("*")):
    if source.is_file() and "__pycache__" not in source.parts and not source.name.startswith("."):
        relative = source.relative_to(root)
        datas.append((str(source), str(Path("radforge_core/data") / relative.parent)))
