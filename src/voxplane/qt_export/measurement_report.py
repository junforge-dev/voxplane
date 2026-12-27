"""Data-only measurement export; formatted values never replace source statistics."""
from voxplane.i18n import message as _msg
from voxplane.i18n.messages import Message, localize, snapshot
import csv
from datetime import datetime
import io
import math
import re
from voxplane.application.measurement_values import format_length_mm, report_slice_number
from voxplane.core.measurement_format import DEFAULT_DECIMAL_PLACES, format_measurement
from voxplane.qt_export.report_labels import anonymous_unit

COLUMNS = (
    ("patient", _msg('text.0159')), ("patient_id", _msg('text.0029')), ("series", _msg('text.0160')),
    ("modality", _msg('text.0026')), ("view", _msg('text.0161')), ("slice", _msg('text.0162')),
    ("phase", _msg('text.0163')), ("id", _msg('text.0164')), ("kind", _msg('text.0165')),
    ("length_mm", _msg('text.0166')), ("angle_deg", _msg('text.0167')),
    ("width_mm", _msg('text.0168')), ("height_mm", _msg('text.0169')), ("area_mm2", _msg('text.0170')),
    ("volume_cm3", _msg('text.0171')), ("pixel_count", _msg('text.0172')),
    ("mean", _msg('text.0173')), ("std", "SD"), ("minimum", _msg('text.0174')), ("maximum", _msg('text.0175')),
    ("unit", _msg('text.0176')), ("threshold", _msg('text.0177')),
    ("origin", _msg('text.0178')), ("orientation", _msg('text.0179')), ("text", _msg('text.0180')),
    ("perimeter_mm", _msg("measurement.perimeter")),
    ("name", _msg("results.rename")),
    ("reference_status", _msg("report.referenceStatus")),
)

FWHM_COLUMNS = (
    ("fwhm_mm", "FWHM (mm)"), ("slice_thickness_mm", _msg("ramp.reportThickness")),
    ("profile_direction", _msg("ramp.direction")),
)
MTF_COLUMNS = tuple(
    (f"{metric}_{axis}", f"{metric.upper()} {axis.upper()} (lp/mm)")
    for metric in ("mtf50", "mtf10") for axis in ("x", "y")
)
ANALYSIS_COLUMNS = (
    ("actual_method", _msg("mtf.details")),
    ("profile_warnings", _msg("ramp.reportWarnings")),
)

MEASUREMENT_COLUMNS = frozenset({"length_mm", "angle_deg", "width_mm", "height_mm", "area_mm2",
                                 "perimeter_mm", "volume_cm3", "mean", "std", "minimum", "maximum", "threshold",
                                 "fwhm_mm", "slice_thickness_mm", *(key for key, _ in MTF_COLUMNS)})


from isotome_core.utils import csv_cell as cell


def _report_cell(row, key, decimal_places):
    value = row.get(key)
    if key == "length_mm" and isinstance(value, (int, float)) and not isinstance(value, bool):
        return format_length_mm(value, decimal_places, missing="")
    return cell(value, decimal_places=decimal_places if key in MEASUREMENT_COLUMNS else None)


def csv_bytes(rows, *, translations=None, decimal_places=DEFAULT_DECIMAL_PLACES):
    translations = snapshot() if translations is None else translations
    rows = localize(list(rows), translations)
    columns = COLUMNS
    if any("fwhm_mm" in row for row in rows):
        columns += FWHM_COLUMNS
    if any("mtf50_x" in row for row in rows):
        columns += MTF_COLUMNS
    if any("actual_method" in row for row in rows):
        columns += ANALYSIS_COLUMNS
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow([localize(label, translations) for _, label in columns])
    for row in rows:
        if "profile_warnings" in row:
            row["profile_warnings"] = " | ".join(row["profile_warnings"])
        writer.writerow([_report_cell(row, key, decimal_places) for key, _ in columns])
    return output.getvalue().encode("utf-8-sig")


def _anonymous_pdf_labels(rows, images):
    """Defend automatic labels at print time, before translation erases their origin.

    Captures supply numbered Message objects. Research inventories use stable
    P/S codes. A raw name must never be mistaken for one of those labels.
    The caller remains responsible for supplied images and free-form content.
    """
    def aliases(field, key):
        def number(value):
            if isinstance(value, Message) and value.key == key:
                index = value.values.get("value1")
                if type(index) is int and index > 0:
                    return index
            return None

        reserved = {number(row[field]) for row in rows}
        assigned = {}
        next_index = 1

        def label(value):
            nonlocal next_index
            index = number(value)
            if index is None:
                if value not in assigned:
                    while next_index in reserved:
                        next_index += 1
                    assigned[value] = next_index
                    next_index += 1
                index = assigned[value]
            return _msg(key, value1=index)
        return label

    patient = aliases("patient", "text.0381")
    series = aliases("series", "text.0382")
    for row in rows:
        if "unit" in row:
            row["unit"] = anonymous_unit(row["unit"], withheld="[unit withheld]")
        if row.get("research"):
            from voxplane.qt_export.workspace_results import check_feature_units, research_provenance
            check_feature_units(row)
            row["algorithm"], row["version"] = research_provenance(row)
            if re.fullmatch(r"P[0-9]{3,}", row["patient"]) and re.fullmatch(r"S[0-9]{3,}", row["series"]):
                continue
        row["patient"] = patient(row["patient"])
        row["series"] = series(row["series"])
    for i, (caption, image) in enumerate(images):
        if isinstance(caption, Message) and caption.key == "text.0389":
            values = dict(caption.values)
            values.update(value1=patient(values["value1"]), value2=series(values["value2"]))
            images[i] = _msg(caption.key, **values), image


def pdf_bytes(rows, *, anonymous=True, images=(), created=None, translations=None, decimal_places=DEFAULT_DECIMAL_PLACES, options=None, content=None):
    """Use the Qt runtime already shipped with VoxPlane; no extra packaging cost."""
    from voxplane.core.report_options import validate_options, validate_content, wrapped_lines, wrapped_label
    options, content = validate_options(options if options is not None else {"anonymous": anonymous}), validate_content(content)
    anonymous = options["anonymous"]
    images = list(images) if options["includeImages"] else []
    if anonymous:
        rows = [dict(row) for row in rows]
        _anonymous_pdf_labels(rows, images)
    translations = snapshot() if translations is None else translations
    rows = localize(rows, translations)
    from PySide6.QtCore import QBuffer, QIODevice, QRectF, Qt, QMarginsF
    from PySide6.QtGui import QPdfWriter, QPageSize, QPageLayout, QPainter, QFont, QColor, QFontMetricsF
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    writer = QPdfWriter(buffer)
    writer.setResolution(144)
    writer.setPageSize(QPageSize(QPageSize.A4))
    writer.setPageMargins(QMarginsF(16, 16, 16, 16), QPageLayout.Millimeter)
    writer.setCreator(options["softwareName"])
    writer.setPageOrientation(QPageLayout.Landscape if options["orientation"] == "landscape" else QPageLayout.Portrait)
    writer.setTitle(content.get("title") or localize(_msg('text.0181'), translations).replace('VoxPlane', '').strip(' /'))
    painter = QPainter(writer)
    if not painter.isActive():
        raise OSError(_msg('text.0182'))
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.TextAntialiasing)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    width, height = writer.width(), writer.height()
    page, y = 0, 0
    stamp = created or datetime.now().strftime("%Y-%m-%d %H:%M")

    def report_font(size, bold=False):
        font = QFont()
        font.setPointSizeF(size * (1.2 if options["fontSize"] == "large" else 1))
        font.setBold(bold)
        return font

    def text(value, x, yy, w, h, size=10, bold=False, color="#213443", single=False):
        value = localize(value, translations)
        painter.setFont(report_font(size, bold))
        painter.setPen(QColor(color))
        flags = Qt.TextSingleLine if single else Qt.TextWordWrap
        painter.drawText(QRectF(x, yy, w, h), Qt.AlignLeft | Qt.AlignVCenter | flags, str(value))

    def wrap(value, metrics):
        return wrapped_lines(localize(value, translations), metrics, width - 28)

    normal = QFontMetricsF(report_font(10), writer)
    bold = QFontMetricsF(report_font(10, True), writer)
    small = QFontMetricsF(report_font(9), writer)
    content_top = 0

    def new_page():
        nonlocal page, y, content_top
        if page:
            writer.newPage()
        page += 1
        title = content.get('title') or localize(_msg('text.0183'), translations).replace('VoxPlane', '').strip(' /')
        font = report_font(17, True)
        title, title_height = wrapped_label(title, QFontMetricsF(font, writer), width, 46)
        text(title, 0, 0, width, title_height, 17, True)
        text(_msg('text.0184', value1=stamp, value2=_msg('text.0185') if anonymous else _msg('text.0186'), value3=len(rows)),
             0, title_height+4, width, 35, 9, color="#596f7e")
        painter.setPen(QColor("#c8d4db"))
        painter.drawLine(0, int(title_height+50), width, int(title_height+50))
        text(footer, 0, height - footer_height, width - 72, footer_height, 9, color="#596f7e")
        if options["pageNumbers"]:
            text(page, width - 60, height - footer_height, 60, footer_height, 9, color="#596f7e")
        y = content_top = title_height+70

    try:
        footer, footer_height = wrapped_label(options["softwareName"], small, width - 72, 28)
        bottom = height - footer_height - 27
        new_page()
        entries = [options['organization'], options['department']] + [localize(_msg('report.'+key), translations)+': '+content[key] for key in ('operator', 'reviewer', 'notes', 'conclusion') if content.get(key)]
        for label in entries:
            if not label: continue
            for line in wrap(label, normal):
                if y + 38 > bottom:
                    new_page()
                text(line, 12, y, width - 24, 38, single=True)
                y += 38
        for row in rows:
            metrics = [(localize(label, translations), _report_cell(row, key, decimal_places)) for key, label in (*COLUMNS[9:22], COLUMNS[-3])
                       if row.get(key) is not None and row.get(key) != ""]
            if "actual_method" in row:
                for key, label in (MTF_COLUMNS if "mtf50_x" in row else FWHM_COLUMNS):
                    value = _report_cell(row, key, decimal_places)
                    metrics.append((localize(label, translations), value or "—"))
            lines = ["  ·  ".join(f"{label}: {value}" for label, value in metrics[i:i+2])
                     for i in range(0, len(metrics), 2)]
            if "actual_method" in row:
                lines.append(row["actual_method"])
                for warning in row["profile_warnings"]:
                    lines.extend(str(warning).splitlines())
            if row.get("research"):
                lines.append("ID  " + row["result_id"] + "    ·    " + row["algorithm"] + " " + row["version"])
                lines.append("Rev  " + row["revision"])
                for key in ("score", "estimate_ml"):
                    if row.get(key) is not None:
                        label = localize(_msg("ctAi.score" if key == "score" else "inventory.estimate"), translations)
                        lines.append(f"{label}  {format_measurement(row[key], decimal_places)}")
                for key, value in row["features"].items():
                    lines.append(f"{key}  {format_measurement(value, decimal_places)} {row['feature_units'][key]}")
            if row.get("reference_status"):
                lines.append(row["reference_status"])
            if not anonymous and row.get("text"):
                lines.append(_msg('text.0187') + row["text"])
            if options['tableDetail'] == 'detailed':
                for key, label in (("origin", _msg("text.0178")), ("orientation", _msg("text.0179"))):
                    if row.get(key):
                        lines.append(f"{localize(label, translations)}: {row[key]}")
            name = row["kind"] if anonymous else row.get("name") or row["kind"]
            header = list(wrap(f"{row['id']}  {name}  ·  {row['patient']} / {row['series']}", bold))
            location = f"{row['modality']} · {row['view']}"
            if row.get("slice"):
                location += _msg('text.0188', value1=report_slice_number(row))
            if row.get("phase"):
                location += _msg('text.0189', value1=row['phase'])
            body = [part for line in lines for part in wrap(line, normal)]
            heading_height = len(header) * 40 + 38
            if y > content_top and y + heading_height + len(body) * 38 > bottom:
                new_page()
            while True:
                # Repeat the identity and location on each continuation page.
                # Reject an unprintable heading instead of looping or clipping.
                capacity = int((bottom - y - heading_height) // 38)
                if capacity < 0 or (body and not capacity):
                    raise ValueError(_msg('text.0182'))
                painter.fillRect(QRectF(0, y, width, len(header) * 40), QColor("#edf3f6"))
                for label in header:
                    text(label, 12, y, width - 24, 40, 10, True, single=True)
                    y += 40
                text(location, 12, y + 4, width - 24, 34, 9, color="#596f7e")
                y += 38
                for line in body[:capacity]:
                    text(line, 12, y, width - 24, 38, single=True)
                    y += 38
                if len(body) <= capacity:
                    break
                body = body[capacity:]
                new_page()
            y += 32
        if not rows:
            if y + 40 > bottom:
                new_page()
            text(_msg('text.0190'), 0, y, width, 40)
        columns = options['imageColumns']
        column_width = width / columns
        for index in range(0, len(images), columns):
            new_page()
            group = images[index:index + columns]
            headers = [wrapped_label(localize(caption, translations), bold, column_width - 12, 80)
                       for caption, image in group]
            caption_height = max(h for _, h in headers)
            note, note_height = wrapped_label(localize(_msg('text.0191'), translations), small, width, 30)
            image_y = y + caption_height + 10
            note_y = height - footer_height - note_height - 8
            if note_y - image_y < 16:
                raise ValueError(_msg('text.0182'))
            for col, ((_, image), (caption, _)) in enumerate(zip(group, headers, strict=True)):
                left = col * column_width
                text(caption, left, y, column_width - 12, caption_height, 10, True)
                target = image.size().scaled(int(column_width - 12), int(note_y - image_y - 12), Qt.KeepAspectRatio)
                painter.drawImage(QRectF(left + (column_width - target.width())/2, image_y,
                                         target.width(), target.height()), image)
            text(note, 0, note_y, width, note_height, 9)

    finally:
        painter.end()
    result = bytes(buffer.data())
    buffer.close()
    return result
