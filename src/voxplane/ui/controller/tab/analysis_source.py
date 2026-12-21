"""Resolve a single native MPR/4D source without changing the focused viewport."""


def same_source(left, right):
    if left is None or right is None:
        return False
    return left is right or (left.series_uid == right.series_uid and left.fingerprint == right.fingerprint
                             and left.geometry == right.geometry and left.pixel_value_meta == right.pixel_value_meta
                             and (bool(left.fingerprint) or left.modality_pixels is right.modality_pixels))


def analysis_start_source(tab):
    """A settled frame between playback ticks is not a selected analysis phase."""
    if getattr(tab, "playing", False) and getattr(tab, "playbackMode", "") == "phase":
        return None
    return analysis_source(tab)


def analysis_source(tab, *, require_ready=True):
    voi = getattr(tab, '_voi_controller', None)
    if (voi is None or str(tab.tab_config.tab_type) not in ('mpr', '4d')
            or getattr(voi, '_closed', False) or not voi._phase_ready
            or (require_ready and voi._draft)):
        return None
    sources = voi.sources
    if len(sources) != 1:
        return None
    volume, = sources.values()
    metas = getattr(tab.tab_config, 'series_metas', None)
    if metas is not None and (len(metas) != 1 or metas[0].series_uid != volume.series_uid):
        return None
    view = tab.activeViewport
    layout = getattr(tab, 'mprLayout', None)
    if layout is not None and view is layout.volumeViewport:
        if (not same_source(view.volume, volume)
                or require_ready and (tab._active_mpr_requests or tab._dirty_mpr_viewport_ids)):
            return None
        planes = tab.viewports_by_id.values()
    else:
        planes = (view,)
    phase = voi._phase if voi._phase is not None else -1
    for plane in planes:
        if (not same_source(getattr(plane, '_voi_volume', None), volume)
                or getattr(plane, '_voi_phase', phase) != phase
                or getattr(plane, 'loadState', '') == 'error'
                or (hasattr(plane, '_plane_geometry') and plane._plane_geometry is None)
                or (require_ready and getattr(plane, 'render_pending', False))):
            return None
    return voi, volume
