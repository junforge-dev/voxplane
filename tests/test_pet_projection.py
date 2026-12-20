"""Long PET MPR, linked CT and projection peak positions in the desktop worker."""
from dataclasses import replace

import numpy as np
import pytest
from PySide6.QtTest import QTest

from test_dicom_tags import qt_app, wait_until
from test_pacs_qml import scene
from test_pet_fusion import paired_series
from test_tag_qml import descendants, find
from voxplane.model import DicomFolderScanSnapshot


def open_pair(app, paired_series, monkeypatch, ct_depth, pet_depth, fusion=True):
    _, ct, pet = paired_series
    scan = DicomFolderScanSnapshot(ct.first_file.parent, 6, 6, 0, [ct, pet])
    app._series_catalog.update(scan)
    app.panelController._update_series_record(scan)
    volumes = {}
    for record, depth, value in ((ct, ct_depth, 1536.), (pet, pet_depth, 11.)):
        base = app._volume_manager.get_or_build(record)
        data = np.zeros((depth, 9, 13), dtype=np.float32)
        data[depth//2, 4, 6] = value
        g = replace(base.geometry, slice_count=depth, rows=9, columns=13, origin_patient=(21., -50., -2300.),
                    row_spacing=.625, column_spacing=.875, slice_spacing=.75*(ct_depth-1)/(depth-1))
        volumes[record.series_instance_uid] = replace(base, modality_pixels=data, geometry=g,
            source_pixels=None, suv_pixels=None, fingerprint=base.fingerprint+'-long')
    monkeypatch.setattr(app._volume_manager, "get_or_build", lambda record: volumes[record.series_instance_uid])
    ws = app.workspaceController
    if fusion:
        ws.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
    else:
        ws.createTab(pet.series_instance_uid, "PET MPR", "mpr")
    tab = ws.activeTab
    wait_until(lambda: tab.ready)
    if fusion:
        tab.setPlane("coronal")
        wait_until(lambda: tab.ready and tab._last_result.request.plane.value == "coronal")
    return tab, {v.viewportRole: v for v in tab.viewports_by_id.values()}


def banner(window, view):
    canvas = find(window, "imageViewport-" + view.viewportId)
    text, = [i for i in descendants(canvas) if i.objectName() == "viewportQuantificationNotice"]
    return text


@pytest.mark.parametrize("fusion", [True, False])
def test_pet_mip_keeps_a_single_hot_slice_and_locates_it(scene, paired_series, monkeypatch, fusion):
    window, app, warnings = scene
    tab, views = open_pair(app, paired_series, monkeypatch, 3600, 3600, fusion)
    for role in (("ct", "pet", "fusion", "mip") if fusion else ("coronal", "sagittal")):
        view = views[role]
        width = 9 if role == "sagittal" else 13
        assert view._modality_pixel.shape == (3600, width)
        assert view._modality_pixel[1799, width//2] == (1536. if role == "ct" else 11.)
        assert np.count_nonzero(view._modality_pixel) == 1
        assert not view.samplingReduced and not banner(window, view).isVisible()
    if fusion:
        mip = views["mip"]
        expected = (26.25, -47.5, -950.)
        np.testing.assert_allclose(mip._mip_result.peak_positions[1799, 6], expected)
        mip.selectMeasurementAt(True, 6., 1799., 0., 0., 1., 1.)
        wait_until(lambda: np.allclose(tab._last_result.state.frame.center_patient, expected, atol=1e-5, rtol=0))
    assert not warnings


@pytest.mark.parametrize("pet_depth", [4097, 257])
def test_reduced_pet_mip_and_ct_layer_are_identified_even_with_corners_hidden(
        scene, paired_series, monkeypatch, pet_depth):
    window, app, warnings = scene
    tab, views = open_pair(app, paired_series, monkeypatch, 4097, pet_depth)
    mip, fused = views["mip"], views["fusion"]
    assert mip._modality_pixel.shape == (min(4096, pet_depth), 13)
    assert views["ct"].samplingReduced and fused.samplingReduced
    assert mip.samplingReduced is (pet_depth > 4096)
    for role in ("ct", "pet", "mip", "fusion"):
        views[role].setViewportSetting("window-annotations", False)
    info = banner(window, mip)
    for lang, phrase in [("zh-CN", "降采样"), ("en-US", "Downsampled"), ("pt-BR", "resolução reduzida")]:
        app.languageController.selectLanguage(lang)
        wait_until(lambda: phrase in banner(window, fused).property("text"))
        assert "MPR" in banner(window, fused).property("text")
        if pet_depth > 4096:
            wait_until(lambda: info.isVisible() and phrase in info.property("text"))
            assert "MIP" in info.property("text")
        else:
            assert not info.isVisible()
        QTest.qWait(10)
    tab.setPlane("axial")
    wait_until(lambda: tab.ready and not fused.samplingReduced and not views["ct"].samplingReduced)
    assert not banner(window, fused).isVisible()
    assert not warnings
