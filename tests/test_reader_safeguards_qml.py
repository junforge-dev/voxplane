"""Verify rendered privacy controls, error recovery and localized WW/WL labels."""
from dataclasses import replace

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtTest import QTest

from test_dicom_tags import qt_app, wait_until
from test_series_sidebar import sidebar_scene
from test_tag_qml import click, descendants, find
from test_source_integrity import change_file
from voxplane.model import DicomFolderScanSnapshot


def open_tab(scene, mode="2d"):
    win, app, records, warnings = scene
    rec = records[0]
    win.resize(1280, 720)
    ws = app.workspaceController
    ws.createTab(rec.series_instance_uid, "CT", mode)
    wait_until(lambda: ws.activeLoadState.status == "ready")
    QTest.qWait(80)
    return ws.activeViewport


def corners(win):
    return "\n".join(str(i.property("text")) for i in descendants(win.contentItem())
                     if i.isVisible() and i.objectName().startswith("overlay-")
                     and i.metaObject().indexOfProperty("text") >= 0)


@pytest.mark.parametrize("mode", ["2d", "mpr"])
@pytest.mark.parametrize("hidden", [True, False])
def test_masking_covers_custom_corner_descriptions_uid_and_date(sidebar_scene, tmp_path, mode, hidden):
    win, app, records, warnings = sidebar_scene
    rec = records[0]
    settings = app.settingsController
    assert settings.setValue("privacy", "hideIdentity", hidden)
    assert settings.setValue("corners", "topLeft", ["seriesDescription", "studyDescription", "seriesUid", "slice"])
    view = open_tab(sidebar_scene, mode)
    assert view.hideSensitiveInfo == hidden
    visible = corners(win)
    assert "Slice:" in visible
    if hidden:
        for token in [rec.series_description, rec.study_description, rec.series_instance_uid,
                      rec.patient_name, rec.patient_id, "2026/09/03"]:
            assert token and token not in visible
    else:
        assert rec.series_description in visible and rec.study_description in visible
        assert rec.patient_id in visible
    assert not warnings


def test_hidden_montage_masks_free_text_and_acquisition_datetime(sidebar_scene, tmp_path):
    win, app, records, warnings = sidebar_scene
    rec = records[0] = replace(records[0], study_description="PRIVATE-STUDY", series_description="PRIVATE-SERIES")
    rec = records[0] = replace(rec, instances=tuple(replace(i, acquisition_datetime="20261215") for i in rec.instances))
    app.panelController.update_series_session(DicomFolderScanSnapshot(tmp_path, 3, 3, 0, [rec]))
    app.settingsController.setValue("privacy", "hideIdentity", True)
    view = open_tab(sidebar_scene, "montage")
    assert view.patientName == view.patientSummary == "—"
    assert view.descriptionSummary == view.seriesDescription == view.acquisitionDateTime == "—"
    assert not any("PRIVATE-" in str(i.property("text")) for i in descendants(find(win, "montageDetails"))
                   if i.isVisible())
    assert not warnings


@pytest.mark.parametrize("locale", ["pt-BR", "zh-CN", "en-US"])
def test_window_value_labels_fit_their_own_columns(sidebar_scene, locale):
    win, app, records, warnings = sidebar_scene
    assert app.settingsController.setValue("appearance", "language", locale)
    open_tab(sidebar_scene)
    labels = []
    bounds = []
    for code, name in [("WW", "windowWidthInput"), ("WL", "windowCenterInput")]:
        field = find(win, name)
        label, = [i for i in field.parentItem().childItems() if i != field and i.isVisible()
                  and code in str(i.property("text"))]
        labels.append(label.property("text"))
        position = label.mapToScene(QPointF(0, 0))
        bounds.append((position.x(), position.x() + label.property("contentWidth")))
        left = field.mapToScene(QPointF(0, 0)).x()
        assert position.x() >= left - 1
        assert position.x() + label.property("contentWidth") <= left + field.width() + 1
        assert not label.property("truncated")
    assert bounds[1][0] - bounds[0][1] >= 4, (labels, bounds)
    if locale == "pt-BR":
        assert labels[0] in ("Largura da janela · WW", "Largura · WW", "WW"), labels
    assert not warnings


def test_failed_slice_has_in_place_return_action(sidebar_scene):
    win, app, records, warnings = sidebar_scene
    view = open_tab(sidebar_scene)
    view.setSliceIndex(0)
    wait_until(lambda: not view.render_pending)
    first = view._frame_meta.instance_meta.sop_instance_uid
    change_file(records[0].instances[1].path)
    view.setSliceIndex(1)
    wait_until(lambda: view.loadState == "error")
    assert find(win, "closeFailedViewport").isEnabled()
    click(win, find(win, "returnToVerifiedSlice"))
    wait_until(lambda: view.loadState == "ready" and view.sliceIndex == 0)
    assert view._frame_meta.instance_meta.sop_instance_uid == first
    assert not any(i.isVisible() and i.objectName() == "returnToVerifiedSlice" for i in descendants(win.contentItem()))
    assert not warnings


@pytest.mark.parametrize("locale", ["pt-BR", "en-US", "zh-CN"])
def test_series_summary_and_save_action_are_not_clipped(sidebar_scene, locale):
    win, app, records, warnings = sidebar_scene
    assert app.settingsController.setValue("appearance", "language", locale)
    open_tab(sidebar_scene)
    uid = records[0].series_instance_uid
    row = find(win, "series-" + uid)
    count = find(win, "seriesCount-" + uid)
    right = count.mapToItem(row, QPointF(count.property("contentWidth"), 0)).x()
    assert right <= row.width() - 4, (right, row.width(), count.property("text"))
    assert not count.property("truncated") and "3" in count.property("text")
    save = find(win, "beginSaveWindowTemplate")
    assert save.property("displayedButtonCaption") == save.property("text")
    assert not warnings
