"""Collect isotome_ai submodules, bridge scripts, and managed runtime dependency manifests."""
import importlib.util
from pathlib import Path
import sys

spec = importlib.util.find_spec("isotome_ai")
assert spec is not None and spec.origin is not None, "isotome_ai must be installed in the build environment"
root = Path(spec.origin).resolve().parent
datas = []
hiddenimports = []

# Executed by the separately configured Python, and some constants/helpers are imported into the host.
for name in ("totalsegmentator_bridge.py", "nodule_detection_bridge.py", "radiomics_bridge.py", "posix_inference_supervisor.py"):
    helper = root / name
    datas.append((str(helper), "isotome_ai"))

assets = root / "managed_ai_assets"
for source in sorted(assets.rglob("*")):
    if source.is_file() and not source.name.startswith("."):
        datas.append((str(source), str(Path("isotome_ai/managed_ai_assets") / source.relative_to(assets).parent)))

platform_skip = {"windows_inference_job", "windows_slot"} if sys.platform != "win32" else {"posix_inference_supervisor"}
for path in sorted(root.rglob("*.py")):
    rel = path.relative_to(root)
    if "__pycache__" in rel.parts or "managed_ai_assets" in rel.parts:
        continue
    parts = rel.with_suffix("").parts
    if len(parts) == 1 and parts[0] in platform_skip:
        continue
    module = "isotome_ai" if parts == ("__init__",) else ".".join(("isotome_ai", *(parts[:-1] if parts[-1] == "__init__" else parts)))
    if module not in hiddenimports:
        hiddenimports.append(module)
