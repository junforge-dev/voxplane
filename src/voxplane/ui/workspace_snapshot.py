"""Explicit adapters between live controllers and portable value snapshots."""
from voxplane.i18n import message as _msg
from dataclasses import replace

import numpy as np
from PySide6.QtCore import QSignalBlocker

from voxplane.core.volume_edit_storage import PackedEditMask
from voxplane.model import TabType, TwoDViewType
from voxplane.model.measure import RoiMeasurement


# Automatic table layers can be regenerated. A user-drawn crop must always
# survive retirement of a previous automatic mask, including in history.
_TABLE_MODEL = "support-projection-v1"


def view_key(view):
    config = view.viewport_config
    return f"{config.series_uid}|{config.viewport_type.value}|{config.role}"


def _saved_cell_grid(view, state, edits):
    """Recover the grid behind annotations on pre-existing, independent 2D planes."""
    if (grid := state.get("sliceGrid")) is not None:
        return grid
    config = view.viewport_config
    # Older files stored the first sampling choice in the measurement
    # navigation state only. Never infer it from rounded display spacing.
    for field in ("sources", "annotationPlanes"):
        for source in edits.get(field, {}).values():
            if source.get("kind") != "mpr":
                continue
            params = source.get("parameters")
            if not isinstance(params, dict):
                raise ValueError(_msg('text.0222'))
            if (params.get("series_uid") != config.series_uid
                    or params.get("plane") != config.viewport_type):
                continue
            grid = params.get("mpr_grid")
            navigation = source.get("navigation")
            if grid is None and getattr(navigation, "view_grids", None) is not None:
                grid = navigation.view_grids.for_plane(config.viewport_type)
            if grid is not None:
                from voxplane.core.mpr_sampling import valid_plane_grid
                if not valid_plane_grid(grid):
                    raise ValueError(_msg('text.0222'))
                return grid
    return None


def _volume_edits(view, *, history):
    from voxplane.core.workspace_state import MAX_MASK_VOXELS

    crop, bed = view.crop_mask, view._bed_mask
    state = dict(crop=crop, bed=bed, bedEnabled=view._bed_enabled)
    if bed is not None:
        state["bedModel"] = _TABLE_MODEL
    if crop is None or isinstance(crop, PackedEditMask):
        return state
    # Keep the legacy file layout whenever these masks fit. For a larger
    # extrusion only the shared plane needs storage. History stays compact
    # even for small volumes so a UI edit never expands a broadcast crop.
    if history or crop.size + (bed.size if bed is not None else 0) > MAX_MASK_VOXELS:
        axes = [i for i, (n, stride) in enumerate(zip(crop.shape, crop.strides)) if n > 1 and stride == 0]
        if len(axes) == 1:
            state["cropGrid"] = crop.shape
            state["crop"] = crop[tuple(slice(1) if i == axes[0] else slice(None) for i in range(3))]
    return state


def _volume_masks(view, record):
    crop, bed = record.get("crop"), record.get("bed")
    enabled = record.get("bedEnabled", False)
    if type(enabled) is not bool or (enabled and bed is None):
        raise ValueError(_msg('workspace.invalidBedRemoval'))
    grid = view.volume.modality_pixels.shape if view.volume is not None else None
    for mask in (crop, bed):
        if isinstance(mask, PackedEditMask):
            if mask.shape != grid:
                raise ValueError(_msg('text.0020'))
            continue
        if mask is not None and (not isinstance(mask, np.ndarray) or mask.dtype != np.bool_
                                 or mask.ndim != 3 or grid is None):
            raise ValueError(_msg('text.0020'))
    if "cropGrid" in record:
        saved = record["cropGrid"]
        # Only the verified live volume can determine the restored extent.
        # Never allocate a grid or interpret arbitrary saved dimensions here.
        if (not isinstance(crop, np.ndarray) or not isinstance(saved, tuple) or not all(type(n) is int for n in saved)
                or saved != grid or [n for n, full in zip(crop.shape, grid) if n != full] != [1]):
            raise ValueError(_msg('text.0020'))
        crop = np.broadcast_to(crop, grid)
    if any(mask is not None and mask.shape != grid for mask in (crop, bed)):
        raise ValueError(_msg('text.0020'))
    return crop, bed


def editable_state(tab, *, include_qa=True, history=False):
    result = {"views": {}}
    for view in tab.viewports_by_id.values():
        state = {}
        qa = getattr(view, "_qa_controller", None)
        if include_qa and qa is not None and qa.history_state():
            state["qa"] = qa.history_state()
        measure = getattr(view, "_measure_controller", None)
        if measure is not None:
            state.update(measure.persistent_state())
        annotations = getattr(view, "_text_annotation_controller", None)
        if annotations is not None:
            state.update(annotations.persistent_state())
        if hasattr(view, "crop_mask"):
            state.update(_volume_edits(view, history=history))
        result["views"][view_key(view)] = state
    voi = getattr(tab, "_voi_controller", None)
    if voi is not None:
        result["voi"] = [{k: v for k, v in r.items() if k != "valueRange"}
                         for r in voi.records]
    if hasattr(tab, "matrix"):
        result["registration"] = {"matrix": tab.matrix.copy(), "pivot": tab.pivot.copy()}
    if hasattr(tab, "session_state"):
        result["cpr"] = tab.session_state()
    return result


def edit_signature(state):
    """Recomputed ROI statistics are not user edits and must not add undo steps."""
    from voxplane.core.workspace_state import fingerprint
    state = dict(state, views={k: dict(v) for k, v in state["views"].items()})
    if "cpr" in state:
        state["cpr"] = {key: state["cpr"][key] for key in ("paths", "crossWidthMm", "pathRanges")}
    for view in state["views"].values():
        if "qa" in view:
            qa = view["qa"]
            view["qa"] = dict(qa, records={key: None if record is None else
                {k: v for k, v in record.items() if k != "timestamp"}
                for key, record in qa.get("records", {}).items()})
        if "measurements" in view:
            view["measurements"] = {k: replace(m, metrics=type(m.metrics)())
                                    if isinstance(m, RoiMeasurement) else m
                                    for k, m in view["measurements"].items()}
    # Adding an empty scene cell or caching another orientation is not an edit.
    state["views"] = {key: view for key, view in state["views"].items()
                      if not set(view) <= {"measurements", "frames", "annotations", "labelPositions", "presentation", "sources"}
                      or any(view.values())}
    return fingerprint(state)


def _registration_matrix(record):
    from voxplane.core.pet_fusion import rigid_matrix
    try:
        matrix = record["matrix"]
        if not isinstance(matrix, np.ndarray) or matrix.shape != (4, 4) or matrix.dtype.kind not in "fiu":
            raise ValueError
        return rigid_matrix(matrix)
    except (KeyError, ValueError, TypeError, OverflowError) as exc:
        raise ValueError(_msg('text.0021')) from exc


def apply_edits(tab, state, *, restore_qa=True, previous_signature=None):
    retired_table = False
    matrix = None
    if "registration" in state and hasattr(tab, "matrix"):
        matrix = _registration_matrix(state["registration"])
        pivot = state["registration"].get("pivot")
        if (not isinstance(pivot, np.ndarray) or pivot.shape != (3,)
                or pivot.dtype.kind not in "fiu" or not np.isfinite(pivot).all()):
            raise ValueError(_msg("text.0267"))
    if "cpr" in state and hasattr(tab, "restore_session"):
        if previous_signature is not None:
            target = state["cpr"]
            current_ranges = tab.session_state()["pathRanges"]
            if target["pathRanges"] != current_ranges:
                previous_ranges = dict(state, cpr=dict(target, pathRanges=current_ranges))
                if edit_signature(previous_ranges) == previous_signature:
                    tab.restore_intervals(target["pathRanges"])
                    return
        tab.restore_session(state["cpr"])
    for view in tab.viewports_by_id.values():
        record = state.get("views", {}).get(view_key(view), {})
        qa = getattr(view, "_qa_controller", None)
        if restore_qa and qa is not None:
            qa.restore_history_state(record.get("qa", {}))
        measure = getattr(view, "_measure_controller", None)
        if measure is not None:
            measure.restore_state(record)
            measure.refresh_roi_metrics(getattr(view, "_modality_pixel", None),
                                        getattr(view, "_frame_meta", None))
        annotations = getattr(view, "_text_annotation_controller", None)
        if annotations is not None:
            annotations.restore_state(record)
        if hasattr(view, "crop_mask"):
            crop, bed = _volume_masks(view, record)
            # Validate both layers before ignoring a retired automatic mask.
            # Discard disabled caches too, so the next toggle recomputes them.
            if bed is not None and record.get("bedModel") != _TABLE_MODEL:
                retired_table |= record.get("bedEnabled", False)
                bed = None
            view._cancel_edit()
            view._clear_crop_selection()
            view.crop_mask, view._bed_mask = crop, bed
            view._bed_enabled = bed is not None and record.get("bedEnabled", False) and view.bedRemovalAvailable
            view._update_mask()
    voi = getattr(tab, "_voi_controller", None)
    if voi is not None:
        voi.cancel()
        voi.records = [dict(record) for record in state.get("voi", [])]
        if not any(r["id"] == voi._selected for r in voi.records):
            voi._selected = next((r["id"] for r in voi.current_records if r["kind"] == voi.tools.activePanel), "")
        # Fixed masks already contain their final voxels. Restore their display
        # and metrics before notifying QML; clearing first would remove every
        # mask layer for a background recomputation after each Undo / Redo.
        from voxplane.core.segmentation_masks import evaluate_mask
        restored_evaluations = {}
        for record in voi.current_records:
            volume = voi.sources.get(record["series"])
            if "mask" in record and volume is not None:
                try:
                    restored_evaluations[record["id"]] = evaluate_mask(volume.in_unit(record["unit"]), record)
                except ValueError:
                    # A changed source must follow the normal validation path,
                    # never display a historical mask on an incompatible grid.
                    pass
        voi.evaluations = restored_evaluations
        voi.reconcile_run_selection()
        voi.itemsChanged.emit()
        voi._schedule()
    if matrix is not None:
        changed = not np.array_equal(tab.matrix, matrix) or not np.array_equal(tab.pivot, pivot)
        tab.matrix, tab.pivot = matrix, pivot.copy()
        tab._registration_changed = not np.allclose(matrix, np.eye(4))
        if changed:
            tab.settingsChanged.emit()
            tab.request_render()
    return retired_table


def tab_snapshot(tab):
    if getattr(tab, "registration_pending", False):
        raise ValueError(_msg("pet.registrationChanged"))
    config = tab.tab_config
    record = {"type": config.tab_type.value, "label": config.tab_label,
              "series": [m.series_uid for m in config.series_metas]}
    if config.tab_type == TabType.TAG:
        record["tag"] = tab.tagController.browsing_state()
        return record
    if config.tab_type in (TabType.SETTINGS, TabType.PACS, TabType.MANUAL):
        return record
    focused = tab.viewports_by_id.get(tab.focusedViewportId)
    if focused is None and tab.mprLayout is not None and tab.focusedViewportId == tab.mprLayout.volumeViewport.viewportId:
        focused = tab.mprLayout.volumeViewport
    record.update(edits=editable_state(tab, include_qa=False), views={}, activeView=view_key(tab.activeViewport) if tab.activeViewport is not None else "",
                  focusedView=view_key(focused) if focused is not None else "",
                  mpr=tab._target_mpr_state, projection=tab.toolController.mpr_projection_settings,
                  linkedWindow=tab._linked_mpr_window, phase=tab._current_phase_index,
                  fps=tab._fps, playbackMode=tab.playbackMode, tool=str(tab.toolController.activeTool),
                  toolSelection=tab.toolController.persistent_selection())
    if getattr(tab, "cine", None) and tab.cine.clip:
        record["cineSourceTiming"] = tab.cine.prefer_source
    if config.tab_type == TabType.FOUR_D:
        record["phaseIdentifiers"] = tab._phase_identifiers
    if getattr(tab, "_voi_controller", None) is not None:
        if getattr(tab, "_ct_analysis", None):
            from copy import deepcopy
            record["ctAnalysis"] = deepcopy(tab._ct_analysis)
        from voxplane.ui.workspace_results import region_summaries
        if summaries := region_summaries(tab.voiController):
            record["regionResults"] = summaries
        record["segmentationTool"] = tab.voiController.persistent_selection()
    if tab.mprLayout is not None:
        record["mprLayout"] = tab.mprLayout.snapshot()
    if hasattr(tab, "twoDLayout"):
        record["twoDLayout"] = tab.twoDLayout.snapshot()
    for view in tab.viewports_by_id.values():
        state = {}
        independent = getattr(view, "_independent_measurement_source", None)
        # Locating a 4D measurement prepares its independent plane before any
        # of the three replies. A workspace describes the last complete phase.
        if independent and not (config.tab_type == TabType.FOUR_D and tab._rendering_phase_index is not None):
            state["independentSource"] = independent
        analyses = {}
        for name in ("mtf", "fwhm", "qa"):
            controller = getattr(view, "_" + name + "_controller", None)
            if controller is not None:
                analyses[name] = controller.persistent_state()
        if analyses:
            state["analyses"] = analyses
        if hasattr(view, "slice_frame"):
            state["sliceFrame"] = view.slice_frame
            if view.slice_grid is not None:
                state["sliceGrid"] = view.slice_grid
            elif (geometry := view._plane_geometry) is not None:
                edits = record["edits"]["views"][view_key(view)]
                if edits.get("measurements") or edits.get("annotations"):
                    from voxplane.model.dicom_core import MprGridSpec
                    state["sliceGrid"] = MprGridSpec(geometry.rows, geometry.columns,
                                                     geometry.row_spacing, geometry.column_spacing)
        if hasattr(view, "_state"):
            state["image"] = view._state
            if hasattr(view, "colorMapFollowsDefault"):
                state["colorMapFollowsDefault"] = view.colorMapFollowsDefault
            if hasattr(view, "prefer_voi_lut"):
                state["preferVoiLut"] = view.prefer_voi_lut
            if (config.tab_type == TabType.TWO_D and view.viewport_config.viewport_type == TwoDViewType.STACK
                    and view._baseline_slice_index is not None and view._baseline_window is not None):
                # The first successfully decoded slice can differ from the
                # current one. Preserve its reset behavior without reading it again.
                state["stackReset"] = dict(index=view._baseline_slice_index, window=view._baseline_window,
                                           preferVoiLut=view._baseline_prefer_voi_lut)
        if hasattr(view, "state"):
            state.update(volume=view.state, display=view.display_state)
        if getattr(view, "isFusionVolume", False) and view.scene is None:
            raise ValueError(_msg("pet.volumeNotReady"))
        if getattr(view, "scene", None) is not None:
            scene = view.scene
            request = scene.request
            record["fusionSource"] = dict(mpr=scene.state, ctWindow=scene.ct_window,
                petMeta=scene.pet_volume.pixel_value_meta, petUpper=scene.pet_window.width,
                matrix=np.asarray(request.transform).reshape(4, 4),
                plane=request.plane, ctInverted=request.ct_inverted,
                opacity=request.opacity, petColor=request.pet_color_map, fusionColor=request.fusion_color_map)
        for key in ("_column_count", "_details_expanded", "_unit", "_upper",
                    "_threshold_fraction", "_opacity", "_palette", "_mode",
                    "_ct_opacity", "_pet_opacity", "_ct_preset"):
            if hasattr(view, key):
                state[key] = getattr(view, key)
        if hasattr(view, "restore_volume_palette"):
            state["colorMapFollowsDefault"] = view.colorMapFollowsDefault
        display = getattr(view, "_pet_display", None)
        if display is not None:
            state["petDisplay"] = display.target
        record["views"][view_key(view)] = state
    if config.tab_type == TabType.COMPARE_MPR:
        record["mprCompare"] = tab.comparison_snapshot()
    if config.tab_type == TabType.COMPARE_2D:
        record["compareSync"] = tab.syncOperations
        record["compareScrollMode"] = tab.scrollMode
    if hasattr(tab, "pet_display"):
        record["pet"] = {key: getattr(tab, key) for key in (
            "_plane", "_ct_window", "_ct_inverted", "_opacity", "_pet_color", "_fusion_color",
            "_compact_crosshair", "_compact_overlay")}
        record["pet"].update(display=tab.pet_display.target, petFollowsDefault=tab.petFollowsDefault,
                             fusionFollowsDefault=tab.fusionFollowsDefault)
    return record


def apply_tab_snapshot(tab, record) -> str | None:
    """Restore VOI state atomically and return any notice for the workspace."""
    voi = getattr(tab, "_voi_controller", None)
    if voi is None or "views" not in record:
        return _apply_tab_snapshot(tab, record)
    with QSignalBlocker(voi):
        notice = _apply_tab_snapshot(tab, record)
    voi.itemsChanged.emit()
    voi.changed.emit()
    voi.analysisChanged.emit(False)
    return notice


def _apply_tab_snapshot(tab, record):
    if tab.tab_config.tab_type == TabType.TAG:
        if "tag" in record:
            state = record["tag"]
            if state.get("page", 1) != tab.tagController.currentPage:
                # Wait for the restored instance just as for the initial Tag read.
                tab.parent()._load_states[tab.tab_config.tab_id].restart()
            tab.tagController.restore_browsing_state(state)
        return
    if "views" not in record:
        return
    tab.pausePlayback()
    temporal = tab.tab_config.tab_type == TabType.FOUR_D
    if temporal:
        identifiers = tuple(record.get("phaseIdentifiers", tab._phase_identifiers))
        if identifiers != tab._phase_identifiers or not 0 <= record.get("phase", 0) < len(identifiers):
            raise ValueError(_msg('results.changedSource'))
    if tab.tab_config.tab_type == TabType.COMPARE_MPR:
        tab.restore_comparison(record["mprCompare"])
        for view in tab.viewports_by_id.values():
            if view_key(view) == record.get("activeView"):
                tab.activateViewport(view.viewportId)
        apply_edits(tab, record["edits"], restore_qa=False)
        tab.toolController.restore_selection(record.get("toolSelection"), record.get("tool"))
        return
    from voxplane.ui.controller.viewport.image_2d.montage_viewport_controller import MontageViewportController
    from voxplane.ui.controller.viewport.image_2d.mpr_viewport_controller import MprViewportController
    if hasattr(tab, "twoDLayout"):
        tab.twoDLayout.restore(record.get("twoDLayout", {}))
        loading = getattr(tab.parent(), "_load_states", {}).get(tab.tab_config.tab_id)
        if loading is not None and loading.loading:
            loading._expected = set(tab.viewports_by_id)
    tab.pausePlayback()
    mode = record.get("playbackMode", "slice" if record.get("tool") == "slice-play" else "phase")
    tab._playback_mode = "phase" if tab.temporalPlayback and mode == "phase" else "slice"
    tab.playbackModeChanged.emit()
    tab.playbackAvailabilityChanged.emit()
    tab._current_phase_index = max(0, min(record.get("phase", 0), max(0, tab.phaseCount - 1)))
    if tab.temporalPlayback and tab.voiController is not None:
        tab.voiController.set_phase(tab._current_phase_index, ready=False)
    tab.setFps(record.get("fps", 2))
    if getattr(tab, "cine", None) and tab.cine.clip:
        tab.cine.useSource(record.get("cineSourceTiming", True))
    tab.phaseChanged.emit()
    tab._target_mpr_state = record.get("mpr")
    tab._mpr_3d_reset_state = tab._target_mpr_state
    tab.toolController._mpr_projection_settings = record["projection"]
    tab.toolController.mprProjectionChanged.emit()
    if "pet" in record:
        pet = record["pet"]
        tab.restore_palettes(pet)
        for key in ("_plane", "_ct_window", "_ct_inverted", "_opacity",
                    "_compact_crosshair", "_compact_overlay"):
            setattr(tab, key, pet[key])
        tab.pet_display.target = pet["display"]
        tab.settingsChanged.emit()
    # Choose the grid before restoring a maximized viewport. The user-facing
    # layout command exits maximization, so calling it last would erase focus.
    if tab.mprLayout is not None:
        tab.mprLayout.restore(record.get("mprLayout", {}))
    notice = None
    for view in tab.viewports_by_id.values():
        state = record["views"].get(view_key(view))
        if state is None:
            continue
        independent = state.get("independentSource")
        if temporal and independent:
            # Older workspaces may contain a pending target in just one plane.
            # Retain the actual measurements and their sources for later use.
            phase_id = independent["parameters"].get("phase_identifier")
            if type(phase_id) is not int or phase_id != tab._phase_identifiers[tab._current_phase_index]:
                independent = None
                notice = _msg("workspace.phaseAligned")
        view._independent_measurement_source = independent
        if independent:
            view._mpr_state = independent.get("navigation", tab._target_mpr_state)
        elif isinstance(view, MprViewportController) and tab._target_mpr_state is not None:
            view.apply_mpr_state(tab._target_mpr_state)
        for name, analysis in state.get("analyses", {}).items():
            controller = getattr(view, "_" + name + "_controller", None)
            if controller is not None:
                controller.restore_state(analysis)
        if hasattr(view, "slice_frame"):
            view.slice_frame = state.get("sliceFrame")
            view.slice_grid = _saved_cell_grid(view, state, record["edits"]["views"].get(view_key(view), {}))
        if "image" in state:
            saved = state["image"]
            if "stackReset" in state:
                reset = state["stackReset"]
                if (view.viewport_config.viewport_type != TwoDViewType.STACK
                        or not 0 <= reset["index"] < view.viewport_config.series_meta.slice_count):
                    raise ValueError(_msg("text.0223"))
                view._baseline_slice_index = reset["index"]
                if not view.viewport_config.series_meta.presentation_only:
                    view._baseline_window = reset["window"]
                    view._baseline_prefer_voi_lut = reset["preferVoiLut"]
            if hasattr(view, "prefer_voi_lut"):
                view.prefer_voi_lut = state.get("preferVoiLut", False) is True
            view._state = replace(saved, width=view._state.width, height=view._state.height,
                                  slice_count=view._state.slice_count)
            if hasattr(view, "restore_palette"):
                view.restore_palette(state)
            # A reopened view can already be visible before restoration. The
            # ensuing render has the same index, so it will not emit this signal.
            if hasattr(view, "sliceChanged"):
                view.sliceChanged.emit()
            view.transformChanged.emit()
            if hasattr(view, "viewportSettingsChanged"):
                view.viewportSettingsChanged.emit()
            if hasattr(view, "windowLevelChanged"):
                view.windowLevelChanged.emit()
        if "volume" in state:
            view._set_state(state["volume"])
            view._set_display_state(state["display"])
        for key in ("_column_count", "_details_expanded", "_unit", "_upper",
                    "_threshold_fraction", "_opacity", "_mode",
                    "_ct_opacity", "_pet_opacity", "_ct_preset"):
            if key in state and hasattr(view, key):
                setattr(view, key, state[key])
        if hasattr(view, "restore_volume_palette"):
            view.restore_volume_palette(state)
        if "petDisplay" in state:
            view._pet_display.target = state["petDisplay"]
        if hasattr(view, "restore_pet_display"):
            view.restore_pet_display(state)
        if isinstance(view, MontageViewportController):
            view.columnCountChanged.emit()
            view.detailsExpandedChanged.emit()
        if view_key(view) == record.get("activeView"):
            tab.activateViewport(view.viewportId)
        if view_key(view) == record.get("focusedView"):
            tab.focusSingleViewport(view.viewportId)
    # Restore geometry before submitting new renders; frame-bound metrics will
    # refresh only after their matching plane has been accepted.
    voi = getattr(tab, "_voi_controller", None)
    if voi is not None:
        from voxplane.core.ct_analysis_state import selected_run

        voi._region_summaries = record.get("regionResults", {})
        tab._ct_analysis = record.get("ctAnalysis", {})
        for group in tab._ct_analysis.values():
            # Older workspaces stored only the visible nodule box.
            if "selectedCandidate" in group:
                selected_run(group, "nodules").setdefault("lesionIndex", group["selectedCandidate"])
    if apply_edits(tab, record["edits"], restore_qa=False):
        warning = _msg("workspace.retiredBedRemoval")
        notice = f"{notice} {warning}" if notice else warning
    if tab.tab_config.tab_type == TabType.CPR:
        tab.restore_measurement_planes(record["views"])
    if record.get("linkedWindow") is not None:
        tab._set_mpr_window(record["linkedWindow"], render=False)
    if hasattr(tab, "pet_display"):
        tab.request_render()
    elif tab._target_mpr_state is not None:
        tab._dirty_mpr_viewport_ids.update(tab._mpr_viewport_ids())
        tab._try_start_next_mpr_render()
    else:
        for view in tab.viewports_by_id.values():
            if not hasattr(view, "volume"):
                view.request_render()
    if tab.tab_config.tab_type == TabType.COMPARE_2D:
        tab.restore_sync(record.get("compareSync", {}))
        tab.setScrollMode(record.get("compareScrollMode", "relative"))
    tab.toolController.restore_selection(record.get("toolSelection"), record.get("tool"))
    if voi is not None:
        voi.restore_selection(record.get("segmentationTool"))
    if tab.mprLayout is not None:
        tab.mprLayout.sync_state()
        if record.get("activeView") == view_key(tab.mprLayout.volumeViewport):
            tab.mprLayout.activate()
        if record.get("focusedView") == view_key(tab.mprLayout.volumeViewport):
            tab.focusSingleViewport(tab.mprLayout.volumeViewport.viewportId)
    return notice


def apply_fusion_source(tab, state):
    """Rebuild a detached 3D scene through the normal PET worker, without pixels in the file."""
    matrix = _registration_matrix(state)
    tab._target_mpr_state, tab._plane = state["mpr"], state["plane"]
    tab._ct_window, tab._ct_inverted = state["ctWindow"], state["ctInverted"]
    tab._opacity = state["opacity"]
    tab.restore_palettes({"_pet_color": state["petColor"], "_fusion_color": state["fusionColor"]})
    tab.matrix = matrix
    tab.pet_display.target = replace(tab.pet_display.target, meta=state["petMeta"],
        upper=state["petUpper"], control=max(tab.pet_display.target.control, state["petUpper"]))
    tab.request_render()
