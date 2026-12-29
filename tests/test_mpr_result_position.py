"""Numeric slice indices identify nearest samples. Reports also identify the actual plane."""
import csv
import math
from io import StringIO
from threading import Event

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtGui import QAccessible
from PySide6.QtPdf import QPdfDocument
from PySide6.QtTest import QTest

from test_four_d_tools import temporal
from test_mpr_slice_position import draw_length, open_ramp, qt_app, sidebar_scene, wait_until
from test_tag_qml import click, descendants, find
from voxplane.application.measurement_values import format_slice_number, report_slice_number
from voxplane.i18n import localize
from voxplane.i18n.messages import builtin
from voxplane.qt_export.measurement_report import COLUMNS, csv_bytes, pdf_bytes
from voxplane.ui.controller.measurement_report_controller import capture_results, report_images
from voxplane.ui.controller.workspace_results_controller import _display
from voxplane.ui.report_reference_images import render_references
from voxplane.ui.workspace_results import collect_results


@pytest.mark.parametrize("mode", ["2d", "mpr"])
@pytest.mark.parametrize("plane,number,locations", [
    ("axial", 25, ("I 170.625 mm", "I 170.00 mm")),
    ("coronal", 33, ("A 77.852 mm", "A 77.50 mm")),
    ("sagittal", 33, ("R 57.852 mm", "R 57.50 mm")),
])
def test_measurements_on_either_side_of_a_jump_are_distinguishable(
        sidebar_scene, tmp_path, mode, plane, number, locations):
    _, app, _, warnings = sidebar_scene
    view = open_ramp(app, tmp_path / "ramp", mode, plane)
    workspace, catalog = app.workspaceController, app._series_catalog
    tab = workspace.activeTab
    tab.activateViewport(view.viewportId)
    listing = tab.measurementResults
    assert locations[0].split()[1] + "mm" in view.overlayInfo["viewPosition"]
    draw_length(view)
    view.setSliceIndex(number - 1)
    wait_until(lambda: view.exportReady)
    assert locations[1].split()[1] + "mm" in view.overlayInfo["viewPosition"]
    draw_length(view)

    rows, references, _ = capture_results(workspace, catalog, include_images=True)
    assert len(rows) == len(references) == 2
    assert all(row["slice"] == number for row in rows)
    assert rows[0]["origin"] != rows[1]["origin"]
    # Neither the identity nor the machine-readable slice column is a label.
    columns = [key for key, _ in COLUMNS]
    data = list(csv.reader(StringIO(csv_bytes(rows).decode("utf-8-sig"))))[1:]
    assert [row[columns.index("slice")] for row in data] == [str(number)] * 2
    assert len({row[columns.index("origin")] for row in data}) == 2

    inventory = collect_results(workspace, catalog)
    for labels in ([localize(r["location"]) for r in listing.items],
                   [_display(r, 2)["location"] for r in inventory],
                   [localize(r["caption"]) for r in references]):
        assert len(labels) == 2
        for expected in locations:
            assert sum(expected in label for label in labels) == 1, labels
    images, issues = render_references(references, catalog, Event(), lambda _: None)
    assert not issues and len(images) == 2
    target = tmp_path / "positions.pdf"
    target.write_bytes(pdf_bytes(rows, images=report_images(images),
                                 options={"anonymous": True, "includeImages": True},
                                 translations=builtin("en-US")["messages"]))
    doc = QPdfDocument()
    try:
        assert doc.load(str(target)) == QPdfDocument.Error.None_
        text = "".join(doc.getAllText(i).text() for i in range(doc.pageCount()))
        for expected in locations:
            # Both the table and each associated image must identify the plane.
            assert "".join(text.split()).count(expected.replace(" ", "")) == 2
        assert "Linear" not in text
    finally:
        doc.close()
    assert not warnings, warnings


def test_narrow_list_keeps_entire_position_inside_each_locate_button(sidebar_scene, tmp_path):
    window, app, _, warnings = sidebar_scene
    window.resize(1440, 900)
    app.languageController.selectLanguage("zh-CN")
    app.settingsController.setValue("layout", "rightPanelWidth", 240)
    view = open_ramp(app, tmp_path / "ramp", "mpr", "axial")
    tab = app.workspaceController.activeTab
    tab.activateViewport(view.viewportId)
    tab.toolController.activateTool("measure")
    first = draw_length(view)
    view.setSliceIndex(24)
    wait_until(lambda: view.exportReady)
    draw_length(view)
    second, = set(view._measure_controller._measurements) - {first}
    panel = find(window, "rightPanel")
    wait_until(lambda: panel.width() == 240)
    positions = []
    for index, (mid, location, expected) in enumerate([
            (first, "I 170.625 mm", 148.), (second, "I 170.00 mm", 164.)]):
        button = find(window, f"locateMeasurement-{index}")
        QTest.qWait(40)
        assert location in QAccessible.queryAccessibleInterface(button).text(QAccessible.Name)
        label, = [item for item in descendants(button)
                  if item.isVisible() and location in str(item.property("text"))]
        point = label.mapToItem(button, QPointF())
        positions.append((point.x(), point.y()))
        assert point.x() >= 0 and point.x() + label.width() <= button.width() + .5
        assert point.y() >= 0 and point.y() + label.height() <= button.height() + .5
        assert not label.property("truncated")
        click(window, button)
        wait_until(lambda: view.exportReady and view.measurementController.selectedMeasurementId == mid)
        assert view._modality_pixel[32, 32] == pytest.approx(expected)
    assert positions[0] == pytest.approx(positions[1], abs=1.)
    assert not warnings, warnings


def test_location_is_numeric_and_independent_of_orientation_polarity():
    for sign in (-1., 1.):
        pose = (1., 1., 11., 22., -170.625, 1., 0., 0., 0., sign, 0.)
        assert format_slice_number(25, "axial", pose) == "25 · I 170.625 mm"
        assert format_slice_number(25, "stack", pose) == 25
        assert format_slice_number(25, "cpr", pose) == 25
    assert report_slice_number({"slice": 25, "_view_type": "axial", "origin": "private"}) == 25


@pytest.mark.parametrize("pose", [
    None, (), (1., 1.), (1., 1., 0., 0., 0., 1., 0., 0., 1., 0., 0.),
    *((1., 1., 0., 0., v, 1., 0., 0., 0., 1., 0.)
      for v in ("private", "1.5", True, float("nan"), float("inf"), 10**400)),
])
def test_unusable_plane_retains_only_the_sample_number(pose):
    assert format_slice_number(25, "axial", pose) == 25


def test_same_plane_in_two_phases_has_distinct_translatable_captions(temporal):
    tab, _, (_, workspace) = temporal
    view = tab.activeViewport
    draw_length(view)
    tab.setPhaseIndex(2)
    draw_length(view)
    rows, references, _ = capture_results(workspace, workspace._series_catalog, include_images=True)
    assert len(rows) == len(references) == 2 and rows[0]["slice"] == rows[1]["slice"]
    for locale, label in (("zh-CN", "时相"), ("en-US", "Phase"), ("pt-BR", "Fase")):
        captions = [localize(p["caption"], builtin(locale)["messages"]) for p in references]
        assert label + " 1" in captions[0] and label + " 3" in captions[1]


def test_workspace_pdf_identifies_both_planes_after_closing_the_tab(sidebar_scene, tmp_path):
    _, app, _, warnings = sidebar_scene
    app.languageController.selectLanguage("en-US")
    view = open_ramp(app, tmp_path / "ramp", "mpr", "axial")
    workspace = app.workspaceController
    workspace.activeTab.activateViewport(view.viewportId)
    draw_length(view)
    view.setSliceIndex(24)
    wait_until(lambda: view.exportReady)
    draw_length(view)
    assert workspace.closeTab(workspace.activeTabId)
    results = app.workspaceResults
    results.refresh("workspace")
    assert len(results.rows) == 2
    results.select([row["key"] for row in results.rows])
    path = tmp_path / "research.pdf"
    assert results.export_to(path, format="pdf", include_images=True)
    wait_until(lambda: not results.report.busy, timeout=15000)
    assert not results.report.isError, results.report.message
    doc = QPdfDocument()
    try:
        assert doc.load(str(path)) == QPdfDocument.Error.None_
        text = "".join(doc.getAllText(i).text() for i in range(doc.pageCount()))
        compact = "".join(text.split())
        for expected in ("I170.625mm", "I170.00mm"):
            assert compact.count(expected) == 2
        assert "Linear" not in text
    finally:
        doc.close()
    assert not warnings, warnings


@pytest.mark.parametrize("angle", [45.0, -45.0, 44.99, 45.01])
def test_diagonal_direction_matches_the_displayed_measurement_plane(sidebar_scene, tmp_path, angle):
    from voxplane.model import MprPlane
    _, app, _, warnings = sidebar_scene
    view = open_ramp(app, tmp_path / "ramp", "mpr", "axial")
    workspace = app.workspaceController
    tab = workspace.activeTab
    tab.activateViewport(view.viewportId)
    tab._handle_crosshair_rotation_requested(MprPlane.CORONAL, math.radians(angle))
    wait_until(lambda: all(v.exportReady for v in tab.viewports_by_id.values()))
    draw_length(view)
    rows, pictures, _ = capture_results(workspace, app._series_catalog, include_images=True)
    label = view.overlayInfo["viewPosition"]
    assert label.startswith("Oblique, ")
    expected = label.split(", ")[1].replace(": ", " ").replace("mm", " mm")
    en = builtin("en-US")["messages"]
    # Target and slice index still refer to the original viewport. Only
    # the displayed plane name follows the recorded geometry.
    assert rows[0]["_view_type"] == "axial"
    assert collect_results(workspace, app._series_catalog)[0]["view"] == "oblique"
    for locale, plane in (("en-US", "Oblique"), ("zh-CN", "斜位"), ("pt-BR", "Oblíquo")):
        assert plane in localize(pictures[0]["caption"], builtin(locale)["messages"])
    assert expected in localize(pictures[0]["caption"], en)
    assert expected in localize(tab.measurementResults.items[0]["location"], en)
    assert not warnings
