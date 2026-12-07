"""Collect radforge_ai bridge scripts and managed runtime dependency manifests."""
from pathlib import Path

root = Path(__file__).resolve().parents[2] / "packages/radforge-ai/src/radforge_ai"
datas = []

# Executed by the separately configured Python, not imported into the bundle.
for name in ("totalsegmentator_bridge.py", "nodule_detection_bridge.py", "radiomics_bridge.py", "posix_inference_supervisor.py"):
    helper = root / name
    datas.append((str(helper), "radforge_ai"))

assets = root / "managed_ai_assets"
for source in sorted(assets.rglob("*")):
    if source.is_file() and not source.name.startswith("."):
        datas.append((str(source), str(Path("radforge_ai/managed_ai_assets") / source.relative_to(assets).parent)))
