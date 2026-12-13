"""Palette origins survive preference changes, linked renders and workspace restores."""
from dataclasses import replace

import numpy as np
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest

from voxplane.core.pet_reconstruction import PetReconstructor
from voxplane.core.volume_manager import VolumeManager
from voxplane.core.workspace_state import decode, encode
from voxplane.ui.controller.settings_controller import SettingsController
from voxplane.ui.controller.workspace_controller import WorkspaceController
from voxplane.ui.dicom_image_provider import DicomImageProvider
from voxplane.ui.workspace_snapshot import tab_snapshot, apply_tab_snapshot, view_key
from test_dicom_tags import qt_app, wait_until
from test_input_settings_qml import reading_scene
from test_montage_controller import _controller as montage
from test_pet_fusion import paired_series
from test_series_sidebar import sidebar_scene
from test_tag_qml import click, find
from test_viewport_transform import _controller, _render_result
from test_workspace_persistence import populated_app


@pytest.mark.parametrize("factory", [_controller, montage])
def test_same_value_override_ignores_changes_and_reset_follows_again(qt_app, factory):
    view = factory()
    settings = view.settingsController
    requests = []
    view.renderRequested.connect(requests.append)
    view.applyColorMap("grayscale")
    assert not view.colorMapFollowsDefault
    settings.setValue("colormap", "pet", "cardiac")
    settings.setValue("colormap", "gray", "hotIron")
    assert view.activeColorMap == "grayscale" and not requests
    view.followColorMap()
    assert view.colorMapFollowsDefault and view.activeColorMap == "hotIron"
    settings.setValue("colormap", "gray", "pet")
    assert view.activeColorMap == "pet"
    if factory == montage:
        view.dispose()
    else:
        view.shutdown()


def test_palette_request_supersedes_inflight_frame(qt_app):
    view = _controller()
    try:
        view.request_first_loader()
        old = replace(_render_result(view), response_id=view._latest_request_id)
        view.applyColorMap("hotIron")
        pending = view._latest_request_id
        assert pending != old.response_id
        view.settingsController.setValue("colormap", "pet", "cardiac")
        assert view._latest_request_id == pending
        view.handleRenderResult(old)
        assert view._frame_meta is None
    finally:
        view.shutdown()


@pytest.mark.parametrize("legacy,explicit", [(True, False), (False, True), (False, False)])
def test_restore_preserves_legacy_style_and_explicit_origin(qt_app, tmp_path, legacy, explicit):
    app, _ = populated_app(tmp_path)
    try:
        tab = app.workspaceController.activeTab
        view = tab.activeViewport
        if explicit:
            view.applyColorMap("grayscale")
        record = decode(encode(tab_snapshot(tab)))
        if legacy:
            del record["views"][view_key(view)]["colorMapFollowsDefault"]
        app.settingsController.setValue("colormap", "gray", "hotIron")
        apply_tab_snapshot(tab, record)
        assert view.colorMapFollowsDefault == (not legacy and not explicit)
        assert view.activeColorMap == ("hotIron" if view.colorMapFollowsDefault else "grayscale")
        app.settingsController.setValue("colormap", "gray", "cardiac")
        assert view.activeColorMap == ("cardiac" if view.colorMapFollowsDefault else "grayscale")
        assert tab_snapshot(tab)["views"][view_key(view)]["colorMapFollowsDefault"] == view.colorMapFollowsDefault
    finally:
        app.shutdown()


def test_fusion_pet_and_overlay_follow_independently(qt_app, paired_series):
    catalog, ct, pet = paired_series
    workspace = WorkspaceController(catalog, DicomImageProvider())
    settings = SettingsController(workspace, path=False)
    workspace._settings_controller = settings
    renderer = PetReconstructor(catalog, VolumeManager())
    requests = []
    workspace.renderRequested.connect(requests.append)
    try:
        workspace.createFusionTab(ct.series_instance_uid, pet.series_instance_uid)
        tab = workspace.activeTab
        workspace.handleRenderResult(renderer.render(requests[-1]))
        before = tab.petController._modality_pixel.copy()
        n = len(requests)
        settings.setValue("colormap", "gray", "pet")
        assert len(requests) == n and tab.petColorMap == "grayscale-inverted"
        tab.setFusionColorMap("hotIron")
        settings.setValue("colormap", "fusion", "hotMetal")
        assert len(requests) == n and not tab.fusionFollowsDefault
        settings.setValue("colormap", "pet", "cardiac")
        assert (requests[-1].pet_color_map, requests[-1].fusion_color_map) == ("cardiac", "hotIron")
        pending = requests[-1]
        tab.followColorMap(True)
        assert requests[-1].fusion_color_map == "hotMetal"
        assert not tab.accepts_render_result(renderer.render(pending))
        workspace.handleRenderResult(renderer.render(requests[-1]))
        np.testing.assert_equal(tab.petController._modality_pixel, before)
        tab.setPetColorMap("cardiac")
        saved = decode(encode(tab_snapshot(tab)))
        settings.setValue("colormap", "pet", "hotIron")
        settings.setValue("colormap", "fusion", "pet")
        apply_tab_snapshot(tab, saved)
        assert not tab.petFollowsDefault and tab.fusionFollowsDefault
        assert tab.petColorMap == "cardiac" and tab.fusionColorMap == "pet"
        del saved["pet"]["fusionFollowsDefault"]
        apply_tab_snapshot(tab, saved)
        assert not tab.fusionFollowsDefault and tab.fusionColorMap == "hotMetal"
    finally:
        workspace.shutdown()


def test_ct_visible_pixels_and_revision_survive_pet_change(sidebar_scene, tmp_path):
    window, app, tab = reading_scene(sidebar_scene)
    view = tab.activeViewport
    QTest.keyClick(window, Qt.Key_C)
    click(window, find(window, "colorMap-hotIron"))
    wait_until(lambda: not view.render_pending)
    assert view.activeColorMap == "hotIron"
    before = app._image_provider._images[view.viewportId].copy()
    revision = view._image_revision

    def visible_hot_iron():
        frame = window.grabWindow()
        # The phantom's orange body occupies the center of the real pixel layer.
        # A restored tab can have a ready provider while its canvas is still empty.
        layer = find(window, "dicomPixelLayer")
        point = layer.mapToScene(QPointF(layer.width() / 2, layer.height() / 2))
        x, y = (round(v * frame.devicePixelRatio()) for v in (point.x(), point.y()))
        if not frame.valid(x, y):
            return False
        color = frame.pixelColor(x, y)
        return color.red() > 180 and color.blue() < 75

    wait_until(visible_hot_iron)
    assert window.grabWindow().save(str(tmp_path / "ct-hotIron.png"))
    app.workspaceController.openSettings()
    app.settingsController.selectCategory("colormap")
    click(window, find(window, "colorMapModality-pet"))
    click(window, find(window, "colorMap-pet-cardiac"))
    assert SettingsController(path=app.settingsController._path).section("colormap")["pet"] == "cardiac"
    app.workspaceController.activateTabId(tab.tab_config.tab_id)
    wait_until(lambda: not view.render_pending)
    assert view.activeColorMap == "hotIron" and view._image_revision == revision
    assert before == app._image_provider._images[view.viewportId]
    assert find(window, "colorMap-hotIron").property("checked")
    wait_until(visible_hot_iron)
    assert window.grabWindow().save(str(tmp_path / "ct-after.png"))
    click(window, find(window, "colorMap-follow"))
    assert view.colorMapFollowsDefault and view.activeColorMap == "grayscale"
    wait_until(lambda: view._image_revision > revision)
    assert not sidebar_scene[3], sidebar_scene[3]
