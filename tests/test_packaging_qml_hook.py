"""Guard the dependency filter against dropping Controls/native support."""
import runpy
from pathlib import Path

import pytest
qt = pytest.importorskip("PyInstaller.utils.hooks.qt")

ROOT = Path(__file__).resolve().parents[1]


def test_qml_hook_filters_before_binary_analysis(monkeypatch):
    modules = ["QtQml/Models", "QtQml/WorkerScript", "QtQuick/Controls/Basic",
               "QtQuick/Controls/macOS", "QtQuick/Controls/Windows",
               "QtQuick/Layouts", "QtQuick/Shapes", "QtQuick/Window",
               "Qt/labs/platform", "Qt5Compat/GraphicalEffects",
               "QtWebEngine", "QtQuick3D", "Qt3D/Render", "QtMultimedia",
               "QtQuick/Scene2D", "QtQuick/Scene3D", "QtGraphs",
               "QtQuick/Pdf", "QtQuick/VirtualKeyboard/Settings"]
    modules += ["QtQuick/Particles", "QtQuick/Dialogs", "QtQuick/NativeStyle",
                "QtQuick/LocalStorage", "QtQuick/Timeline", "QtQuick/VectorImage",
                "QtQuick/Effects", "QtQml/StateMachine", "QtQml/XmlListModel"]
    entries = [(f"source/{m}/plugin", f"PySide6/Qt/qml/{m}") for m in modules]
    monkeypatch.setattr(qt, "add_qt6_dependencies", lambda _: (["PySide6.QtCore"], [], []))
    monkeypatch.setattr(qt.pyside6_library_info, "collect_qtqml_files", lambda: (entries, entries))
    hook = runpy.run_path(str(ROOT / "packaging/hooks/hook-PySide6.QtQml.py"))
    expected = entries[:3] + entries[5:8]
    assert hook["binaries"] == expected and hook["datas"] == expected
    assert hook["hiddenimports"] == ["PySide6.QtCore"]
    for file in (ROOT / "src/voxplane/qml").rglob("*.qml"):
        for line in file.read_text().splitlines():
            if line.startswith("import Qt"):
                module = line.split()[1].replace(".", "/")
                assert hook["used_qml_module"](f"PySide6/qml/{module}"), (file, module)


def test_qml_runtime_keeps_plugin_and_resources_but_omits_development_files(monkeypatch):
    names = ["qmldir", "Button.qml", "helper.js", "shader.qsb", "icon.png", "plugin.dll",
             "plugins.qmltypes", "plugin.a", "plugin.lib", "plugin.prl", "plugin.pdb"]
    entries = [(name, "PySide6/Qt/qml/QtQuick/Controls/Basic") for name in names]
    monkeypatch.setattr(qt, "add_qt6_dependencies", lambda _: ([], [], []))
    monkeypatch.setattr(qt.pyside6_library_info, "collect_qtqml_files", lambda: ([], entries))
    hook = runpy.run_path(str(ROOT / "packaging/hooks/hook-PySide6.QtQml.py"))
    assert hook["datas"] == entries[:6]


def test_runtime_resources_keep_svg_brand_and_all_qml():
    hook = runpy.run_path(str(ROOT / "packaging/hooks/hook-voxplane.py"))
    ai_hook = runpy.run_path(str(ROOT / "packaging/hooks/hook-isotome_ai.py"))
    entries = {Path(source).relative_to(ROOT / "src/voxplane/qml").as_posix(): destination
               for source, destination in hook["datas"] if Path(source).is_relative_to(ROOT / "src/voxplane/qml")}
    assert any(Path(source).name == 'totalsegmentator_bridge.py' and destination == 'isotome_ai'
               for source, destination in ai_hook['datas'])
    assert (ROOT / "packaging/hooks/hook-isotome_core.pixel_codecs.py").is_file()
    assert "assets/brand/voxplane-mark.png" in entries
    assert not any(name.startswith("assets/icons/") and name.endswith(".png") for name in entries)
    assert "assets/icons/README.md" in entries
    for source in (ROOT / "src/voxplane/qml").rglob("*"):
        if source.suffix in {".qml", ".js", ".svg"} or source.name == "qmldir":
            relative = source.relative_to(ROOT / "src/voxplane/qml")
            assert Path(entries[relative.as_posix()]).as_posix() == (Path("voxplane/qml") / relative.parent).as_posix()


def test_gui_hook_keeps_native_platform_and_image_codecs(monkeypatch):
    names = ["libqpdf.dylib", "qpdf.dll", "libqtvirtualkeyboardplugin.so", "qtvirtualkeyboardplugin.dll",
             "libqcocoa.dylib", "qwindows.dll", "libqoffscreen.so", "qjpeg.dll", "qsvg.dll", "libqgif.dylib", "libqwebp.dylib", "qwebp.dll"]
    entries = [(name, "plugins") for name in names]
    monkeypatch.setattr(qt, "add_qt6_dependencies", lambda _: (["PySide6.QtCore"], entries, []))
    hook = runpy.run_path(str(ROOT / "packaging/hooks/hook-PySide6.QtGui.py"))
    assert hook["binaries"] == entries[4:]


def test_hooks_collect_all_dynamic_import_module_targets():
    import ast
    import sys

    vox_hook = runpy.run_path(str(ROOT / "packaging/hooks/hook-voxplane.py"))
    core_hook = runpy.run_path(str(ROOT / "packaging/hooks/hook-isotome_core.py"))
    pacs_hook = runpy.run_path(str(ROOT / "packaging/hooks/hook-isotome_pacs.py"))
    ai_hook = runpy.run_path(str(ROOT / "packaging/hooks/hook-isotome_ai.py"))

    collected = set(
        vox_hook["hiddenimports"]
        + core_hook["hiddenimports"]
        + pacs_hook["hiddenimports"]
        + ai_hook["hiddenimports"]
    )
    platform_skip = (
        {"isotome_ai.windows_inference_job", "isotome_ai.windows_slot"}
        if sys.platform != "win32"
        else {"isotome_ai.posix_inference_supervisor"}
    )

    for py_file in sorted((ROOT / "src/voxplane").rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "import_module"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                target = node.args[0].value
                if target in platform_skip:
                    continue
                assert target in collected, f"{py_file} dynamically imports uncollected module {target!r}"


@pytest.mark.parametrize('module', ['voxplane.core', 'isotome_core'])
def test_gdcm_keeps_decoder_and_xml_without_command_line_tools_or_sdk(module):
    hook = runpy.run_path(str(ROOT / f'packaging/hooks/hook-{module}.pixel_codecs.py'))
    imports = hook['hiddenimports']
    assert {'gdcm', '_gdcm.gdcmswig', '_gdcm._gdcmswig'} <= set(imports)
    assert not any(name.startswith('_gdcm.scripts') for name in imports)
    files = [Path(path) for path, _ in hook['datas'] + hook['binaries'] if '_gdcm' in Path(path).parts]
    assert any(path.suffix.lower() == '.xml' for path in files)
    assert not any(path.suffix.lower() in ('.exe', '.lib', '.cmake', '') for path in files)
