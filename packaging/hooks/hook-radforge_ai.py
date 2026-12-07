"""Collect radforge_ai bridge scripts and managed runtime dependency manifests."""
import importlib.util
from pathlib import Path

spec = importlib.util.find_spec("radforge_ai")
assert spec is not None and spec.origin is not None, "radforge_ai must be installed in the build environment"
root = Path(spec.origin).resolve().parent
datas = []

# Executed by the separately configured Python, not imported into the bundle.
for name in ("totalsegmentator_bridge.py", "nodule_detection_bridge.py", "radiomics_bridge.py", "posix_inference_supervisor.py"):
    helper = root / name
    datas.append((str(helper), "radforge_ai"))

assets = root / "managed_ai_assets"
for source in sorted(assets.rglob("*")):
    if source.is_file() and not source.name.startswith("."):
        datas.append((str(source), str(Path("radforge_ai/managed_ai_assets") / source.relative_to(assets).parent)))
