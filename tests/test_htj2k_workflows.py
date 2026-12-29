"""Exercise the application's normal display, quantitative and export paths on HTJ2K."""
from pathlib import Path

import numpy as np
import pytest
from pydicom.encaps import encapsulate, generate_frames
from pydicom.uid import HTJ2K, HTJ2KLossless, HTJ2KLosslessRPCL, generate_uid
from PySide6.QtGui import QImage

from isotome_core.codec_check import htj2k_sample
from voxplane.core.dicom_loader import DicomLoader
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.core.pixel_codecs import PixelDecodeError, decode_pixels
from voxplane.core.series_export import ExportError, ExportRequest, export_series
from voxplane.core.series_thumbnail import read_series_thumbnail
from voxplane.core.volume_manager import VolumeManager
from test_dicom_tags import qt_app, wait_until
from test_enhanced_mr import enhanced_dataset
from test_mr import write_mr_series
from test_pacs_qml import scene


def _ct_stack(folder: Path, syntax):
    folder.mkdir()
    study, series, frame = (generate_uid() for _ in range(3))
    for z in (2, 0, 1):
        ds = htj2k_sample(syntax)
        ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.FrameOfReferenceUID = study, series, frame
        ds.PatientID, ds.SeriesDescription = 'SYNTHETIC', 'HTJ2K CT'
        ds.ImageType = ['ORIGINAL', 'PRIMARY', 'AXIAL']
        ds.InstanceNumber = 3 - z
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.ImagePositionPatient = [0, 0, 2 * z]
        ds.PixelSpacing, ds.SliceThickness = [0.8, 0.8], 2
        ds.RescaleSlope, ds.RescaleIntercept, ds.RescaleType = 0.5, -1024 + z, 'HU'
        ds.WindowCenter = -1024 + z if syntax == HTJ2KLossless else z
        ds.WindowWidth = 2048
        ds.save_as(folder / f'{z}.dcm', enforce_file_format=True)
    return list(DicomFolderScanner().scan(folder))[-1].series[0]


@pytest.mark.parametrize('syntax', [HTJ2KLossless, HTJ2KLosslessRPCL, HTJ2K])
def test_stack_volume_thumbnail_and_export(qt_app, tmp_path, syntax):
    series = _ct_stack(tmp_path / 'ct', syntax)
    paths = tuple(i.path for i in series.instances)
    assert [p.name for p in paths] == ['0.dcm', '1.dcm', '2.dcm']
    before = [p.read_bytes() for p in paths]
    stored = np.arange(4096, dtype=np.float32).reshape(64, 64)
    if syntax == HTJ2KLossless:
        stored -= 2048
    elif syntax == HTJ2K:
        decoded = decode_pixels(paths[0]).astype(np.float32)
        assert 0 < np.abs(decoded - stored).max() <= 4
        stored = decoded
    expected = np.stack([stored * 0.5 - 1024 + z for z in range(3)])
    loader = DicomLoader()
    for z, path in enumerate(paths):
        header, pixels = loader.read_frame(path)
        assert header.file_meta.TransferSyntaxUID == syntax
        assert header.LossyImageCompression == ('01' if syntax == HTJ2K else '00')
        np.testing.assert_array_equal(pixels, expected[z])
        assert not read_series_thumbnail(path).isNull()
    np.testing.assert_array_equal(VolumeManager().get_or_build(series).modality_pixels, expected)
    png = export_series(ExportRequest(paths, tmp_path / 'png', format='png'))
    assert png.file_count == 3
    for dest in png.directory.glob('*.png'):
        image = QImage(str(dest))
        assert (image.width(), image.height()) == (64, 64)
        assert image.pixelColor(0, 0).red() < 2 and image.pixelColor(63, 63).red() > 253
    copied = export_series(ExportRequest(paths, tmp_path / 'copy', format='dicom', anonymous=False))
    assert sorted(p.read_bytes() for p in copied.directory.iterdir()) == sorted(before)
    assert [p.read_bytes() for p in paths] == before


def test_enhanced_mr_rpcl_per_frame_scaling_and_incomplete_export(qt_app, tmp_path):
    ds = enhanced_dataset()
    ref = htj2k_sample(HTJ2KLosslessRPCL)
    ds.file_meta.TransferSyntaxUID = HTJ2KLosslessRPCL
    ds.Rows = ds.Columns = 64
    ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 12, 11, 0
    data = next(generate_frames(ref.PixelData))
    frames = [data] * ds.NumberOfFrames
    ds.PixelData = encapsulate(frames)
    path = tmp_path / 'mr.dcm'
    ds.save_as(path, enforce_file_format=True)
    loader = DicomLoader()
    ramp = np.arange(4096, dtype=np.float32).reshape(64, 64)
    for f in (7, 0, 11):
        _, pixels = loader.read_frame(path, f)
        np.testing.assert_allclose(pixels, ramp * (.001 * (f + 1)) - .1 * f, atol=1e-6)
    ds.PixelData = encapsulate([*frames[:-1], data[:80]])
    broken = tmp_path / 'broken.dcm'
    ds.save_as(broken, enforce_file_format=True)
    with pytest.raises(PixelDecodeError, match='codec.failed'):
        loader.read_frame(broken, 11)
    with pytest.raises(ExportError):
        export_series(ExportRequest((broken,), tmp_path / 'png', format='png'))
    assert not list((tmp_path / 'png').iterdir())


def test_qml_rpcl_stack_and_mpr(scene, tmp_path):
    from voxplane.model import DicomFolderScanSnapshot

    def encode(ds, index):
        sample = htj2k_sample(HTJ2KLosslessRPCL)
        ds.file_meta.TransferSyntaxUID = HTJ2KLosslessRPCL
        ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 12, 11, 0
        ds.PixelData = sample.PixelData
        ds.RescaleIntercept = index * 10
        ds.SeriesDescription = 'HTJ2K RPCL MR'

    _, app, warnings = scene
    series = write_mr_series(tmp_path / 'mr', change=encode)
    app.panelController.acceptPacsImport(DicomFolderScanSnapshot(tmp_path, 4, 4, 0, [series]))
    workspace = app.workspaceController
    wait_until(lambda: workspace.activeViewport is not None and workspace.activeViewport.loadState == 'ready')
    view = workspace.activeViewport
    for index in (3, 0, 2):
        view.setSliceIndex(index)
        wait_until(lambda: view.loadState == 'ready' and view.sliceIndex == index and view._modality_pixel[0, 0] == index * 10)
        assert view._modality_pixel[-1, -1] == 4095 + index * 10
    workspace.createTab(series.series_instance_uid, 'HTJ2K RPCL MR', 'mpr')
    wait_until(lambda: workspace.activeLoadState.status == 'ready')
    assert all(v.imageSource for v in workspace.activeTab.viewports_by_id.values())
    assert not warnings, warnings


@pytest.mark.parametrize('syntax, label', [
    (HTJ2KLossless, 'HTJ2K · 无损'),
    (HTJ2KLosslessRPCL, 'HTJ2K RPCL · 无损'),
    (HTJ2K, 'HTJ2K · 可能有损'),
])
def test_tag_search_keeps_raw_transfer_syntax_and_identifies_htj2k(qt_app, tmp_path, syntax, label):
    from voxplane.core.dicom_tag_reader import read_dicom_tags
    from voxplane.ui.controller.tab.tag_tree_model import TagTreeModel

    ds = htj2k_sample(syntax)
    path = tmp_path / 'tags.dcm'
    ds.save_as(path, enforce_file_format=True)
    model = TagTreeModel()
    model.set_nodes(read_dicom_tags(path))
    model.set_query('HTJ2K')
    assert model.matchCount == 1
    roles = {name.decode(): role for role, name in model.roleNames().items()}
    index = model.index(0)
    assert model.data(index, roles['valueText']) == syntax
    assert model.data(index, roles['compressionLabel']) == label


def test_tag_search_finds_lossy_history_after_pacs_decompression(qt_app, tmp_path):
    from voxplane.core.dicom_tag_reader import read_dicom_tags
    from voxplane.ui.controller.tab.tag_tree_model import TagTreeModel

    ds = htj2k_sample(HTJ2K)
    ds.LossyImageCompressionMethod = ['ISO_10918_1', 'ISO_15444_15']
    ds.decompress(generate_instance_uid=False)
    path = tmp_path / 'decompressed.dcm'
    ds.save_as(path, enforce_file_format=True)
    model = TagTreeModel()
    model.set_nodes(read_dicom_tags(path))
    roles = {name.decode(): role for role, name in model.roleNames().items()}
    model.set_query('HTJ2K')
    assert model.matchCount == 1
    assert model.data(model.index(0), roles['valueText']) == r'ISO_10918_1\ISO_15444_15'
    model.set_query('已记录有损压缩')
    assert model.matchCount == 1
    assert model.data(model.index(0), roles['valueText']) == '01'


@pytest.mark.parametrize("locale,notice", [
    ("zh-CN", "有损压缩记录"), ("en-US", "Lossy compression"), ("pt-BR", "Compressão com perdas"),
])
def test_lossy_history_follows_committed_stack_and_reconstruction(scene, tmp_path, locale, notice):
    import pydicom
    from test_tag_qml import descendants, find

    window, app, warnings = scene
    app.languageController.selectLanguage(locale)
    window.setProperty("availableWindowWidth", 1000.)
    window.setProperty("availableWindowHeight", 600.)
    window.resize(1000, 600)
    wait_until(lambda: (window.width(), window.height()) == (1000, 600))
    app.settingsController.setValue("corners", "fontSize", 20)
    folder = tmp_path / "history"
    _ct_stack(folder, HTJ2KLosslessRPCL)
    # Previously compressed pixels stored in a lossless syntax, in the last
    # instance only. A volume cannot rely on its representative window source.
    path = folder / "2.dcm"
    ds = pydicom.dcmread(path)
    ds.LossyImageCompression = "01"
    ds.save_as(path, enforce_file_format=True)
    snapshot = list(DicomFolderScanner().scan(folder))[-1]
    app.panelController.acceptPacsImport(snapshot)
    ws = app.workspaceController
    wait_until(lambda: ws.activeViewport is not None and ws.activeViewport.loadState == "ready")
    view = ws.activeViewport
    corner = find(window, "overlay-topRight")
    for z in (0, 2, 1, 2):
        displayed = view._frame_meta
        view.setSliceIndex(z)
        if view._frame_meta is displayed:
            assert (notice in corner.property("text")) == (displayed.slice_index == 2)
        wait_until(lambda: view._frame_meta.slice_index == z and view.loadState == "ready")
        assert view.overlayInfo["lossyHistory"] == (z == 2)
        assert (notice in corner.property("text")) == (z == 2)
    app.settingsController.setValue("corners", "enabled", False)
    wait_until(lambda: not view.showWindowAnnotations)
    assert corner.isVisible() and corner.property("text") == notice
    ws.createTab(snapshot.series[0].series_instance_uid, "HTJ2K", "mpr")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    views = ws.activeTab.viewports_by_id
    assert len(views) == 3 and all(v.overlayInfo["lossyHistory"] for v in views.values())

    def visible_notices():
        return [i for i in descendants(window.contentItem()) if i.isVisible()
                and i.objectName() == "overlay-topRight" and notice in i.property("text")]

    wait_until(lambda: len(visible_notices()) == 3)
    app.settingsController.setValue("corners", "enabled", True)

    def complete_geometry_and_notices():
        # A narrow MPR pane can split the plane and its physical location
        # across two rows. Require both in the right pane and in display order.
        canvases = {i.objectName(): i for i in descendants(window.contentItem())
                    if i.isVisible() and i.objectName().startswith("imageViewport-")}
        for view in views.values():
            canvas = canvases.get("imageViewport-" + view.viewportId)
            if canvas is None:
                return False
            lines = [i for i in descendants(canvas) if i.isVisible()
                     and i.objectName() == "cornerInformationLine"]
            shown = [line.property("text") for line in lines]
            position = view.overlayInfo["viewPosition"]
            parts = [position] if position in shown else position.split(", ")
            if (shown.count(notice) != 1 or not any(
                    shown[j:j+len(parts)] == parts for j in range(len(shown)))):
                return False
            if any(line.property("truncated") or line.property("paintedWidth") <= 0
                   for line, text in zip(lines, shown) if text in parts or text == notice):
                return False
        return True

    wait_until(complete_geometry_and_notices)
    ws.createTab(snapshot.series[0].series_instance_uid, "HTJ2K", "montage")
    wait_until(lambda: ws.activeTabType == "montage" and ws.activeLoadState.status == "ready")
    grid = ws.activeViewport
    wait_until(lambda: len(grid._display_frames) == 3 and grid._active_request is None)
    badges = [t for t in descendants(window.contentItem())
              if t.objectName().startswith("montageProjectionNotice-") and t.isVisible()]
    assert [(t.objectName(), t.property("text")) for t in badges] == [
        ("montageProjectionNotice-2", notice)
    ]
    assert not badges[0].property("truncated")
    assert len([t for t in descendants(window.contentItem())
                if t.objectName() == "montageSliceLabel" and t.isVisible()]) == 3
    assert not warnings


def test_rpcl_label_visible_in_tag_panel_without_changing_uid(scene, tmp_path):
    from test_tag_qml import find, type_text
    from voxplane.model import DicomFolderScanSnapshot

    window, app, warnings = scene
    series = _ct_stack(tmp_path / 'tag-view', HTJ2KLosslessRPCL)
    app.panelController.acceptPacsImport(DicomFolderScanSnapshot(tmp_path, 3, 3, 0, [series]))
    workspace = app.workspaceController
    wait_until(lambda: workspace.activeViewport is not None and workspace.activeViewport.loadState == 'ready')
    workspace.createTab(series.series_instance_uid, 'HTJ2K', 'tag')
    wait_until(lambda: workspace.activeTabType == 'tag' and not workspace.activeTab.tagController.loading)
    type_text(window, find(window, 'tagSearch'), 'htj2k')
    # The series description also contains HTJ2K. Only the transfer syntax names RPCL.
    wait_until(lambda: workspace.activeTab.tagController.tagModel.matchCount == 2)
    type_text(window, find(window, 'tagSearch'), 'rpcl')
    wait_until(lambda: workspace.activeTab.tagController.tagModel.matchCount == 1)
    text = find(window, 'tagValue-meta/00020010')
    assert text.isVisible() and text.property('text') == str(HTJ2KLosslessRPCL) + '\nHTJ2K RPCL · 无损'
    assert not text.property('truncated')
    assert not warnings, warnings
