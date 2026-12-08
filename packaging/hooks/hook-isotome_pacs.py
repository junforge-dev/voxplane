"""Collect all isotome_pacs submodules loaded dynamically by VoxPlane aliases."""
import importlib.util
from pathlib import Path

spec = importlib.util.find_spec("isotome_pacs")
assert spec is not None and spec.origin is not None, "isotome_pacs must be installed in the build environment"
root = Path(spec.origin).resolve().parent

hiddenimports = []
for path in sorted(root.rglob("*.py")):
    rel = path.relative_to(root)
    if "__pycache__" in rel.parts:
        continue
    parts = rel.with_suffix("").parts
    module = "isotome_pacs" if parts == ("__init__",) else ".".join(("isotome_pacs", *(parts[:-1] if parts[-1] == "__init__" else parts)))
    if module not in hiddenimports:
        hiddenimports.append(module)
