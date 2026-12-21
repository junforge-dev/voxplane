"""Missing CT/MR slices must not erase edits on a closed 3D tab in the same workspace."""
import numpy as np
import pytest

from test_dicom_tags import qt_app, wait_until
from test_series_sidebar import phantom_series
from test_volume_edit import wait_edit
from test_workspace_import_gaps import _incomplete_row, _scan
from voxplane.core import volume_edit_storage, workspace_state
from voxplane.core.series_import import merge_import_snapshot
from voxplane.core.volume_manager import VolumeBuildError, VolumeManager
from voxplane.core.workspace_document import read_document
from voxplane.ui.app_controller import AppController
from voxplane.ui.dicom_image_provider import DicomImageProvider


@pytest.mark.parametrize("modality", ["CT", "MR"])
@pytest.mark.parametrize("packed", [False, True], ids=["plain", "packed"])
def test_skip_missing_preserves_closed_volume_edits_and_repair_evidence(
        qt_app, tmp_path, monkeypatch, modality, packed):
    files, originals, partial_series = _incomplete_row(tmp_path, modality)
    other = phantom_series(tmp_path, 1, "DEMO-3D-1", "2.25.51", "20260601")
    uid = partial_series.series_instance_uid
    app = AppController(DicomImageProvider(), settings_path=False)
    workspace = app.workspaceController
    document = app.workspaceDocumentController

    def done():
        wait_until(lambda: not document.busy, timeout=20000)

    def save(path):
        assert document.save_to(path)
        done()
        assert not document.isError, document.message
        content = path.read_bytes()
        assert (b'"$volumeMask":' in content) == packed
        return content

    try:
        scan = _scan(files + [image.path for image in other.instances], tmp_path)
        app.panelController._handle_scan_process(scan, final=True)
        workspace.createTab(other.series_instance_uid, "3D", "3d")
        view = workspace.activeViewport
        wait_until(lambda: view.loadState == "ready", timeout=15000)
        grid = np.indices(view.volume.modality_pixels.shape)
        crop = grid.sum(axis=0) % 3 != 1
        bed = (grid[0] + grid[1] * 2 + grid[2]) % 5 != 2
        if packed:
            # Exercise the large-volume format on a small, deterministic phantom.
            monkeypatch.setattr(volume_edit_storage, "_PACK_THRESHOLD", 1)
            monkeypatch.setattr(workspace_state, "MAX_MASK_VOXELS", 2 * ((crop.size + 7) // 8))
        for kind, mask in (("crop", crop), ("bed", bed)):
            view._start_edit(kind, lambda mask=mask: mask)
            wait_edit(qt_app, view)
        assert view.hasCrop and view.bedRemovalEnabled
        np.testing.assert_array_equal(view.visible_mask, crop & bed)
        assert workspace.closeTab(workspace.activeTabId) and document.closedTabCount == 1
        original = tmp_path / "original.voxworkspace"
        unchanged = save(original)

        moved = tmp_path / "moved"
        moved.mkdir()
        for path in files[::2]:
            path.rename(moved / path.name)
        assert document.restore_from(original)
        done()
        assert document.hasMissingSources
        document.skipMissing()
        done()
        index = app._series_catalog.snapshot()
        assert document.closedTabCount == 1 and len(index.pending_sources) == 2
        assert index.pending_evidence == {
            ("2.25.25", "2.25.30", *item) for item in partial_series.unreadable_evidence
        }
        saved_copy = tmp_path / "partial.voxworkspace"
        save(saved_copy)
        payload = read_document(saved_copy)
        assert len(payload["pendingEvidence"]) == len(payload["pendingSources"]) == 2
        assert document.restore_from(saved_copy)
        done()
        assert not document.isError and document.closedTabCount == 1
        assert document.reopenLastClosed()
        done()
        assert not document.isError, document.message
        restored = workspace.activeViewport
        assert restored is not view and restored.hasCrop and restored.bedRemovalEnabled
        np.testing.assert_array_equal(restored.visible_mask, crop & bed)

        # Moving back the regular subset alone cannot make the other series complete.
        catalog = app._series_catalog.snapshot()
        assert catalog.pending_evidence == index.pending_evidence
        catalog.accept(merge_import_snapshot(_scan(sorted(moved.iterdir()), tmp_path), catalog))
        assert catalog[uid].unreadable_instances == partial_series.unreadable_instances
        with pytest.raises(VolumeBuildError):
            VolumeManager.plan_reconstruction(catalog[uid])
        for path, data in zip(files[1::2], originals, strict=True):
            path.write_bytes(data)
        catalog.accept(merge_import_snapshot(_scan(files[1::2], tmp_path), catalog))
        assert not catalog[uid].unreadable_instances
        VolumeManager.plan_reconstruction(catalog[uid])
        assert original.read_bytes() == unchanged
    finally:
        app.shutdown()
