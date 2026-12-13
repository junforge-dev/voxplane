"""Collect dynamically discovered decoder entry points and their native wheels."""
from PyInstaller.utils.hooks import collect_all, collect_data_files, copy_metadata

hiddenimports, binaries, datas = [], [], []
for package in ("pylibjpeg", "openjpeg", "jpeg_ls"):
    # Codec test modules import optional plotting/test frameworks. They are
    # not decoder entry points and must not pull those stacks into the app.
    package_data, package_binaries, package_imports = collect_all(
        package, filter_submodules=lambda name: not any(
            part in {"tests", "test"} for part in name.split(".")),
        exclude_datas=["**/tests/**", "**/test/**"],
    )
    datas += package_data
    binaries += package_binaries
    hiddenimports += package_imports
# Native extensions are top-level modules in the codec wheels.
hiddenimports += ["_openjpeg", "_CharLS"]
# Follow the SWIG extension's native dependencies instead of shipping GDCM's
# CLI programs, static libraries and every versioned alias of each dylib.
hiddenimports += ["gdcm", "_gdcm.gdcmswig", "_gdcm._gdcmswig"]
datas += collect_data_files("_gdcm", includes=["XML/*.xml"])
for distribution in ("pylibjpeg", "python-gdcm", "pylibjpeg-openjpeg", "pyjpegls"):
    datas += copy_metadata(distribution)
