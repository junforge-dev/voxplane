"""Closed viewers should release image buffers even when Qt still owns their wrappers."""
from dataclasses import replace
from types import SimpleNamespace
from weakref import ref

import numpy as np

from test_dicom_tags import qt_app, wait_until
from test_pet_fusion import paired_series
from test_volume_texture import new_backend
from test_volume_view import volume
from voxplane.core.volume_manager import VolumeManager
from voxplane.core.workspace_state import loads
from voxplane.ui.controller.workspace_controller import WorkspaceController
from voxplane.ui.dicom_image_provider import DicomImageProvider
from voxplane.ui.workers.dicom_render_worker import DicomRenderWorker


def test_disposed_backend_releases_native_input_and_crop_mask(volume):
    backend = new_backend()
    backend._texture_limit = 3
    try:
        backend.set_volume(volume)
        crop = np.ones_like(volume.modality_pixels, dtype=bool)
        crop[:, 2, 2] = False
        backend.apply_mask(crop)
        pixels, mask = ref(backend._pixels), ref(backend._mask_pixels)
        mapper = ref(backend.mapper)
    finally:
        backend.dispose()
    # No new VTK objects or cycle collection between closing and these checks.
    assert pixels() is None and mask() is None
    assert mapper() is None
    assert volume.modality_pixels.shape == (3, 4, 5)


def test_disposed_fusion_releases_both_textures(volume):
    pet = replace(volume, modality_pixels=volume.modality_pixels.copy())
    scene = SimpleNamespace(ct_volume=volume, pet_volume=pet)
    backend = new_backend(SimpleNamespace(scene=scene))
    backend._texture_limit = 3
    try:
        prepare, args = backend.preparation_request(volume)
        backend.set_volume(volume, prepare(*args))
        ct_pixels, pet_pixels = [ref(pixels) for _, pixels in backend._buffers]
        assert ct_pixels() is not pet_pixels()
    finally:
        backend.dispose()
    assert ct_pixels() is None and pet_pixels() is None
    assert np.array_equal(volume.modality_pixels, pet.modality_pixels)


def test_closing_mpr_drops_private_references_but_keeps_shared_volume(qt_app, paired_series):
    catalog, series, _ = paired_series
    manager = VolumeManager()
    workspace = WorkspaceController(catalog, DicomImageProvider())
    worker = DicomRenderWorker(catalog, manager)
    worker.render_finished.connect(workspace.handleRenderResult)
    workspace.renderRequested.connect(worker.handleRenderRequest)
    uid = series.series_instance_uid
    try:
        workspace.createTab(uid, "MPR", "mpr")
        key, tab = next(iter(workspace._tab_dict.items()))
        editor = tab.voiController
        planes = [v for v in tab.viewports_by_id.values() if hasattr(v, "_voi_volume")]
        assert len(planes) == 3
        wait_until(lambda: all(v._voi_volume is not None for v in planes))
        source = manager.get_volume(uid)
        assert source is not None and editor.sources[uid] is source
        tab.toolController.activateTool("segmentation")
        editor.setEditMode("paint")
        editor.begin(tab.activeViewport, 2, 2, .1)
        editor.finish(tab.activeViewport, 2, 2)
        mask = editor.records[0]["mask"].copy()
        assert mask.any()
        history = tab._edit_history
        assert workspace.closeTab(key)
        saved = loads(workspace._closed_tab_snapshots[key])
        np.testing.assert_array_equal(saved["edits"]["voi"][0]["mask"], mask)
        np.testing.assert_array_equal(editor.records[0]["mask"], mask)
        assert not editor.evaluations
        assert history.tab is None and history._current is None
        assert all(v._voi_volume is None for v in planes)
        assert not editor.sources
        assert manager.get_volume(uid) is source
    finally:
        workspace.shutdown()
