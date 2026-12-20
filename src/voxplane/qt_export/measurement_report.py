"""Data-only measurement export; formatted values never replace source statistics."""
from voxplane.i18n import message as _msg
from voxplane.i18n.messages import localize, snapshot
import csv
from datetime import datetime
import io
import math
from voxplane.application.measurement_values import format_length_mm
from voxplane.core.measurement_format import DEFAULT_DECIMAL_PLACES, format_measurement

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


def pdf_bytes(rows, *, anonymous=True, images=(), created=None, translations=None, decimal_places=DEFAULT_DECIMAL_PLACES, options=None, content=None):
    """Use the Qt runtime already shipped with VoxPlane; no extra packaging cost."""
    from voxplane.core.report_options import validate_options, validate_content, fitting_prefix
    options, content = validate_options(options if options is not None else {"anonymous": anonymous}), validate_content(content)
    anonymous = options["anonymous"] if options else anonymous
    images = images if options["includeImages"] else ()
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
    writer.setTitle(localize(_msg('text.0181'), translations).replace('VoxPlane', '').strip(' /'))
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

    def text(value, x, yy, w, h, size=10, bold=False, color="#213443", single=False):
        value = localize(value, translations)
        font = QFont()
        font.setPointSizeF(size * (1.2 if options["fontSize"] == "large" else 1))
        font.setBold(bold)
        painter.setFont(font)
        painter.setPen(QColor(color))
        value = QFontMetricsF(font, writer).elidedText(str(value), Qt.ElideRight, w) if single else str(value)
        painter.drawText(QRectF(x, yy, w, h), Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWordWrap, value)

    def new_page():
        nonlocal page, y
        if page:
            writer.newPage()
        page += 1
        title = content.get('title') or localize(_msg('text.0183'), translations).replace('VoxPlane', '').strip(' /')
        font = QFont(); font.setPointSizeF(17 * (1.2 if options['fontSize'] == 'large' else 1))
        title_height = max(46, QFontMetricsF(font, writer).boundingRect(QRectF(0, 0, width, 10000), Qt.TextWordWrap, title).height()+8)
        text(title, 0, 0, width, title_height, 17, True)
        text(_msg('text.0184', value1=stamp, value2=_msg('text.0185') if anonymous else _msg('text.0186'), value3=len(rows)),
             0, title_height+4, width, 35, 9, color="#596f7e")
        painter.setPen(QColor("#c8d4db"))
        painter.drawLine(0, int(title_height+50), width, int(title_height+50))
        text(" · ".join(v for v in (options["softwareName"], str(page) if options["pageNumbers"] else "") if v), 0, height - 28, width, 28, 9, color="#596f7e")
        y = title_height+70

    try:
        new_page()
        entries = [options['organization'], options['department']] + [localize(_msg('report.'+key), translations)+': '+content[key] for key in ('operator', 'reviewer', 'notes', 'conclusion') if content.get(key)]
        for label in entries:
            if not label: continue
            # Wrap user content into measured lines and paginate each paragraph.
            for paragraph in str(label).splitlines():
                font = QFont(); font.setPointSizeF(12 if options['fontSize'] == 'large' else 10)
                metrics = QFontMetricsF(font, writer)
                while paragraph:
                    count = fitting_prefix(paragraph, metrics, width-24)
                    if y+38 > height-55: new_page()
                    text(paragraph[:count], 12, y, width-24, 38)
                    y += 38
                    paragraph = paragraph[count:]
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
            if row.get("text"):
                lines.append(_msg('text.0187') + row["text"][:180])
            if options['tableDetail'] == 'detailed':
                for key in ('origin', 'orientation'):
                    if row.get(key): lines.append(key+': '+str(row[key]))
            block = 96 + len(lines) * 38
            if y + block > height - 55:
                new_page()
            painter.fillRect(QRectF(0, y, width, 40), QColor("#edf3f6"))
            text(f"{row['id']}  {row.get('name') or row['kind']}  ·  {row['patient']} / {row['series']}",
                 12, y, width-24, 40, 10, True, single=True)
            location = f"{row['modality']} · {row['view']}"
            if row.get("slice"): location += _msg('text.0188', value1=row['slice'])
            if row.get("phase"): location += _msg('text.0189', value1=row['phase'])
            text(location, 12, y + 44, width - 24, 34, 9, color="#596f7e")
            for i, line in enumerate(lines):
                text(line, 12, y + 78 + i * 38, width - 24, 38, 10, single=True)
            y += block + 14
        if not rows:
            text(_msg('text.0190'), 0, y, width, 40)
        columns = options['imageColumns']
        for index, (caption, image) in enumerate(images):
            if index % columns == 0:
                new_page()
            column_width = width / columns
            left = (index % columns) * column_width
            text(caption, left, y, column_width-12, 80, 10, True)
            target = image.size().scaled(int(column_width-12), int(height-y-150), Qt.KeepAspectRatio)
            painter.drawImage(QRectF(left+(column_width-target.width())/2, y+90, target.width(), target.height()), image)
            text(_msg('text.0191'), 0, height-64, width, 30, 9)

    finally:
        painter.end()
    result = bytes(buffer.data())
    buffer.close()
    return result
