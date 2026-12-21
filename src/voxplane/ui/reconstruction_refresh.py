"""Re-index reconstructed planes when a compatible import extends a volume."""
from dataclasses import replace

import numpy as np

from voxplane.core.mpr_rotation import move_mpr_state_center
from voxplane.core.mpr_sampling import desktop_reslicer
from voxplane.core.volume_manager import VolumeManager
from voxplane.model import MprPlane, TabType
from voxplane.model.dicom_core import MprFrame, MprGridSpec, MprState, MprViewAnchors, MprViewGrids


def _annotation_plane(pose, plane):
    """Recover just the navigation axis for text without a sampling request."""
    column, row = np.asarray(pose[5:8]), np.asarray(pose[8:11])
    normal = np.cross(column, row)
    # For the sagittal grid increasing navigation opposes the IOP normal.
    directions = {
        MprPlane.AXIAL: (column, row, normal),
        MprPlane.CORONAL: (column, normal, -row),
        MprPlane.SAGITTAL: (-normal, column, -row),
    }[plane]
    return MprFrame(tuple(pose[2:5]), *(tuple(v) for v in directions))


class ReconstructionRefresh:
    def __init__(self, previous, current, positions):
        self.uid = current.series_instance_uid
        self.modality = current.modality
        self.original = VolumeManager.plan_reconstruction(previous)
        self.extended = VolumeManager.plan_reconstruction(current)
        self.reslicer = desktop_reslicer()
        self._positions = {}
        # The import merger can replace an old path with a verified copy.
        # Reuse the stack's identity map, including Enhanced frame numbers,
        # then check the physical order actually used by the reslicer.
        matches = {id(previous.instances[i]): current.instances[j] for i, j in positions.items()}
        self.offset = self._voxel_offset(matches)

    @property
    def grew(self):
        return self.extended.geometry.slice_count > self.original.geometry.slice_count

    def expanded_state(self, state, pinned=()):
        """Cover the extended lattice, keeping the crosshair at its patient position."""
        if state is None or not self.grew:
            return state
        frame = replace(state.frame, center_patient=self.extended.geometry.center_patient)
        specs = {}
        for plane in MprPlane:
            geometry, _, _ = self.reslicer.prepare_plane(
                self.extended, plane, frame, state.view_rolls.for_plane(plane))
            specs[plane.value] = MprGridSpec(geometry.rows, geometry.columns,
                                             geometry.row_spacing, geometry.column_spacing)
        grids = MprViewGrids(**specs)
        centered = replace(state, frame=frame, view_grids=grids, view_anchors=MprViewAnchors.centered(grids))
        expanded = move_mpr_state_center(centered, state.frame.center_patient)
        if not pinned or state.view_grids is None:
            return expanded
        # Pixel-based marks are local to a plane. Preserve both the spacing
        # and the original image origin there, without clipping its peers.
        anchors = state.view_anchors or MprViewAnchors.centered(state.view_grids)
        return replace(expanded,
            view_grids=replace(expanded.view_grids, **{p: state.view_grids.for_plane(p) for p in pinned}),
            view_anchors=replace(expanded.view_anchors, **{p: anchors.for_plane(p) for p in pinned}))

    def initial_state(self):
        frame = MprFrame.standard_lps(self.extended.geometry.center_patient)
        grids = self.reslicer.create_view_grids(self.extended, frame)
        return MprState(frame=frame, view_grids=grids, view_anchors=MprViewAnchors.centered(grids))

    def _marked_planes(self, edits, referenced=()):
        return {MprPlane(key.split("|", 2)[1]) for key, view in edits["views"].items()
                if key.startswith(self.uid + "|") and key.split("|", 2)[1] in MprPlane
                and (key in referenced or view.get("measurements") or view.get("annotations"))}

    def _voxel_offset(self, matches):
        # Only translate a mask when the original lattice is an exact
        # contiguous subset of the new one. No interpolation of mask labels.
        old, new = self.original, self.extended
        transform = new.geometry.patient_to_voxel @ old.geometry.voxel_to_patient
        offset = round(float(transform[0, 3]))
        translation = np.eye(4)
        translation[0, 3] = offset
        if offset < 0 or not np.allclose(transform, translation, rtol=0, atol=1e-6):
            return None
        if new.instances[offset:offset + len(old.instances)] != tuple(matches.get(id(i)) for i in old.instances):
            return None
        return offset

    def _regions(self, records):
        for item in records:
            if (self.offset and item["series"] == self.uid and "mask" in item
                    and np.allclose(item["mask_affine"], self.original.geometry.voxel_to_patient,
                                    atol=1e-6, rtol=0)):
                k, row, column = item["mask_offset"]
                item["mask_offset"] = (k + self.offset, row, column)
                item["mask_affine"] = self.extended.geometry.voxel_to_patient

    def _position(self, frame, plane, parameters):
        """Preserve the physical sample. Only the displayed ordinal changes."""
        if not frame or len(frame) < 6 or len(frame[5]) < 11 or frame[0] != self.uid:
            return frame
        if (frame, plane) not in self._positions:
            pose = frame[5]
            origin = parameters.get("mpr_frame") or _annotation_plane(pose, plane)
            grid = parameters.get("mpr_grid") or MprGridSpec(frame[3], frame[4], *pose[:2])
            args = (plane, origin, parameters.get("view_roll_radians", 0.), grid, parameters.get("mpr_grid_anchor"))
            _, before, _ = self.reslicer.prepare_plane(self.original, *args)
            _, after, _ = self.reslicer.prepare_plane(self.extended, *args)
            self._positions[frame, plane] = after if frame[2] == before else frame[2]
        return (*frame[:2], self._positions[frame, plane], *frame[3:])

    @staticmethod
    def _pin_plane(source, plane):
        # If the initial request let the renderer choose the sampling
        # grid, pin that choice before drawing from the extended volume.
        parameters, state = source["parameters"], source.get("navigation")
        if parameters.get("mpr_grid") is None and state and state.view_grids:
            parameters = dict(parameters, mpr_grid=state.view_grids.for_plane(plane))
        return dict(source, parameters=parameters, checkPlane=True)

    def _view(self, record, plane):
        for mid, item in record.get("measurements", {}).items():
            frame = record.get("frames", {}).get(mid)
            source = record.get("sources", {}).get(mid, {})
            if source.get("kind") != "mpr" or source.get("cpr") or not frame:
                continue
            parameters = source["parameters"]
            updated = self._position(frame, plane, parameters)
            record["frames"][mid] = updated
            record["measurements"][mid] = replace(item, slice_index=updated[2])
            record["sources"][mid] = self._pin_plane(source, plane)
        for aid, note in record.get("annotations", {}).items():
            source = record.get("annotationPlanes", {}).get(aid, {})
            frame = self._position(note.frame_key, plane, source.get("parameters", {}))
            if source:
                record["annotationPlanes"][aid] = self._pin_plane(source, plane)
            if frame:
                record["annotations"][aid] = replace(note, slice_index=frame[2], frame_key=frame)

    def edits(self, state):
        self._regions(state.get("voi", ()))
        for key, record in state.get("views", {}).items():
            uid, kind, _ = key.split("|", 2)
            if uid == self.uid and kind in MprPlane:
                self._view(record, MprPlane(kind))

    def _cell_grid(self, frame, plane, edited, referenced=False):
        # Unedited cells can take the whole new field of view. A referenced
        # plane needs its original rows/columns for pixel-based coordinates.
        if frame is not None and (referenced or edited.get("measurements") or edited.get("annotations")):
            return self.reslicer.create_view_grids(self.original, frame).for_plane(plane)
        return None

    def preserve_cell_grid(self, snapshot, key, view):
        if "sliceFrame" in view and "sliceGrid" not in view:
            plane = MprPlane(key.split("|", 2)[1])
            grid = self._cell_grid(view["sliceFrame"], plane, snapshot["edits"]["views"].get(key, {}))
            if grid is not None:
                view["sliceGrid"] = grid

    def closed(self, snapshot):
        if self.uid not in snapshot["series"]:
            return False
        if snapshot.get("type") == TabType.COMPARE_MPR:
            for group in snapshot["mprCompare"]["groups"]:
                self.closed(group)
        elif "pet" in snapshot:
            if snapshot["type"] == TabType.PETCT_FUSION and self.modality != "CT":
                return False
            snapshot["mpr"] = self.expanded_state(snapshot.get("mpr"))
            return True
        elif snapshot.get("type") != TabType.MPR:
            return False
        else:
            snapshot["mpr"] = self.expanded_state(snapshot.get("mpr"), self._marked_planes(snapshot["edits"]))
        self.edits(snapshot["edits"])
        snapshot.pop("regionResults", None)
        return True

    def refresh(self, tab, meta, referenced=frozenset()):
        if tab.historyController is not None:
            referenced = referenced | tab.historyController.reindex_stack(self)
        if tab.tab_config.tab_type == TabType.COMPARE_MPR:
            for group in tab.groups:
                if group.tab_config.series_metas[0].series_uid == self.uid:
                    self.refresh(group, meta, referenced)
            return
        tab._tab_config = replace(tab.tab_config, series_metas=(meta,))
        if self.grew:
            # No reply queued for the old grid can populate either the
            # slice panes or the shared 3D reference after this point.
            tab._active_mpr_requests.clear()
            tab._mpr_request_window_revisions.clear()
            tab._mpr_request_phase_identifiers.clear()
            if tab.mprLayout is not None:
                tab.mprLayout.invalidate_grid(meta)
        if self.grew and tab._target_mpr_state is not None:
            from voxplane.ui.workspace_snapshot import editable_state
            pinned = self._marked_planes(editable_state(tab), referenced)
            tab._initial_mpr_state = self.initial_state()
            tab._mpr_3d_reset_state = self.expanded_state(tab._mpr_3d_reset_state, pinned)
            tab._set_target_mpr_state(self.expanded_state(tab._target_mpr_state, pinned))
        voi = tab.voiController
        if voi is not None:
            voi.cancel()
            self._regions(voi.records)
            voi.sources.clear()
            voi.evaluations.clear()
            voi._region_summaries.clear()
            voi._contour_cache.clear()
            voi._schedule()
        for view in tab.viewports_by_id.values():
            self.refresh_plane(view, meta)
        tab.retry_initial_load()

    def refresh_plane(self, view, meta, referenced=()):
        view.viewport_config = replace(view.viewport_config, series_meta=meta)
        measure, notes = view._measure_controller, view._text_annotation_controller
        view.cancelMeasurement()
        notes.cancelDraft()
        state = {**measure.persistent_state(), **notes.persistent_state()}
        plane = view.viewport_config.viewport_type
        self._view(state, plane)
        measure.restore_state(state)
        notes.restore_state(state)
        if hasattr(view, "slice_frame"):
            if view.slice_grid is None:
                from voxplane.ui.workspace_snapshot import view_key
                view.slice_grid = self._cell_grid(view.slice_frame, plane, state, view_key(view) in referenced)
            view.request_render()
