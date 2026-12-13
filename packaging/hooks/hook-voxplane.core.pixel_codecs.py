"""Apply the same decoder policy when importing the legacy VoxPlane alias."""
from pathlib import Path
import runpy

_hook = runpy.run_path(str(Path(__file__).with_name("hook-isotome_core.pixel_codecs.py")))
hiddenimports = _hook["hiddenimports"]
binaries = _hook["binaries"]
datas = _hook["datas"]
