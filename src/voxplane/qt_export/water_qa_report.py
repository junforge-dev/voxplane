"""Paginated QA PDF from an immutable result and its matching viewport capture."""
from datetime import datetime

from PySide6.QtCore import QBuffer, QIODevice, QRectF, Qt, QMarginsF
from PySide6.QtGui import QPdfWriter, QPageSize, QPageLayout, QPainter, QFont, QColor, QFontMetricsF

from voxplane.i18n import message as _msg
from voxplane.i18n.messages import localize, snapshot
from voxplane.core.measurement_format import format_measurement

METRICS = (("water_ct_hu", "text.1079"), ("noise_hu", "qa.noiseSd"), ("noise_percent", "qa.noisePercent"),
           ("uniformity_hu", "text.1081"), ("consistency_range_hu", "text.1082"),
           ("horizontal_difference_hu", "text.1083"), ("vertical_difference_hu", "text.1084"),
           ("noise_range_hu", "qa.noiseRange"))


def pdf_bytes(result, *, slice_number, spacing, screenshot, software_name="",
              calculated_at="", decimal_places=2, translations=None, report_kind="water", options=None, content=None):
    """Never silently create a report without its image or add a default brand."""
    from voxplane.core.report_options import validate_options, validate_content, wrapped_lines, wrapped_label
    options = validate_options(options if options is not None else {'softwareName': software_name, 'tableDetail': 'detailed'})
    content = validate_content(content)
    software_name = options['softwareName']
    translations = snapshot() if translations is None else translations
    def tr(key):
        return localize(_msg(key), translations)
    def fmt(value):
        return format_measurement(value, decimal_places, missing="—")
    if options["includeImages"] and (screenshot is None or screenshot.isNull()):
        raise ValueError(tr("qa.reportCaptureFailed"))
    if report_kind not in ("water", "air"):
        raise ValueError("Unknown QA report category")
    air_report = report_kind == "air"
    rois = tuple(r for r in result.rois if (r.group == "air") == air_report)
    if not rois:
        raise ValueError("No ROI in the requested QA report category")
    title = tr("qa.airReportTitle" if air_report else "qa.waterReportTitle")
    title = content.get("title") or title
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    writer = QPdfWriter(buffer)
    writer.setResolution(144)
    writer.setPageSize(QPageSize(QPageSize.A4))
    writer.setPageMargins(QMarginsF(16, 16, 16, 16), QPageLayout.Millimeter)
    writer.setTitle(title)
    writer.setCreator(software_name)
    writer.setPageOrientation(QPageLayout.Landscape if options["orientation"] == "landscape" else QPageLayout.Portrait)
    painter = QPainter(writer)
    if not painter.isActive():
        raise OSError(tr("text.0182"))
    for hint in (QPainter.Antialiasing, QPainter.TextAntialiasing, QPainter.SmoothPixmapTransform):
        painter.setRenderHint(hint)
    width, height = writer.width(), writer.height()
    page, y = 0, 0

    def font(size=9, bold=False):
        f = QFont()
        f.setPointSizeF(size * (1.2 if options["fontSize"] == "large" else 1))
        f.setBold(bold)
        painter.setFont(f)
        return QFontMetricsF(f, writer)

    def text(value, rect, *, size=9, bold=False, color="#213443", align=Qt.AlignLeft):
        font(size, bold)
        painter.setPen(QColor(color))
        painter.drawText(rect, align | Qt.AlignVCenter | Qt.TextWordWrap, str(value))

    def new_page():
        nonlocal page, y
        if page:
            writer.newPage()
        page += 1
        y = 0
        # Keep the scope with the measurements even on a detached printout.
        text(scope, QRectF(0, scope_y, width, scope_height), size=8, color="#596f7e")
        painter.setPen(QColor("#d5dfe5"))
        painter.drawLine(0, int(footer_y - 6), width, int(footer_y - 6))
        text(footer, QRectF(0, footer_y, width-70, footer_height), size=8, color="#596f7e")
        text(str(page) if options["pageNumbers"] else "", QRectF(width-60, footer_y, 60, footer_height),
             size=8, align=Qt.AlignRight)

    def table(title, headers, rows, weights, *, left=0, extent_width=None):
        nonlocal y
        extent_width = width if extent_width is None else extent_width
        widths = [extent_width*w/sum(weights) for w in weights]
        metrics, strong = font(), font(bold=True)
        # Share spare width with long localized headings and signed numbers.
        minima = []
        for index, label in enumerate(headers):
            longest = max(strong.horizontalAdvance(word) for word in label.split())
            if index:
                longest = max(longest, *(metrics.horizontalAdvance(str(r[index])) for r in rows))
            minima.append(longest + 24)
        spare = [max(w - minimum, 0) for w, minimum in zip(widths, minima)]
        if sum(minima) < extent_width and sum(spare):
            scale = (extent_width - sum(minima)) / sum(spare)
            widths = [minimum + space * scale for minimum, space in zip(minima, spare)]

        def cells(values, face):
            labels = [wrapped_label(v, face, w-20, 28) for v, w in zip(values, widths)]
            return [v for v, _ in labels], max(h for _, h in labels) + 6

        def row(values, extent, header=False, shaded=False):
            nonlocal y
            painter.fillRect(QRectF(left, y, extent_width, extent), QColor("#e9f0f4" if header else "#f5f8fa" if shaded else "white"))
            x = left
            for value, w in zip(values, widths):
                text(value, QRectF(x+10, y+3, w-20, extent-6), bold=header)
                x += w
            painter.setPen(QColor("#d5dfe5"))
            painter.drawLine(round(left), round(y+extent), round(left+extent_width), round(y+extent))
            y += extent

        title, title_height = wrapped_label(title, font(11, True), extent_width, 40)
        headers, header_height = cells(headers, strong)
        body = [cells(values, metrics) for values in rows]
        if y + title_height + 4 + header_height + body[0][1] > bottom:
            new_page()
        text(title, QRectF(left, y, extent_width, title_height), size=11, bold=True)
        y += title_height + 4
        row(headers, header_height, header=True)
        for i, (values, extent) in enumerate(body):
            if y+extent > bottom:
                new_page()
                row(headers, header_height, header=True)
            if y+extent > bottom:
                raise ValueError(tr("text.0182"))
            row(values, extent, shaded=i % 2 == 1)
        y += 14

    try:
        footer, footer_height = wrapped_label(software_name, font(8), width - 70, 60)
        footer_y = height - footer_height - 6
        source = f"CT · {tr('qa.reportSlice')} {slice_number}"
        scope, scope_height = wrapped_label(f"{source}   ·   {tr('qa.reportFootnote')}", font(8), width, 32)
        scope_y = footer_y - 14 - scope_height
        bottom = scope_y - 10
        new_page()
        title, title_height = wrapped_label(title, font(18, True), width, 60)
        text(title, QRectF(0, y, width, title_height), size=18, bold=True)
        y += title_height+6
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        if calculated_at:
            stamp = datetime.fromisoformat(calculated_at).astimezone().strftime("%Y-%m-%d %H:%M")
        text(f"{source} · {stamp}", QRectF(0, y, width, 30))
        y += 32
        details = f"{tr('qa.pixelSpacing')}: {fmt(spacing[0])} × {fmt(spacing[1])} mm"
        face = font()
        if result.phantom is not None and not air_report:
            diameter = f"{tr('qa.phantomDiameter')}: {fmt(result.phantom.radius_mm*2)} mm"
            joined = f"{details}   ·   {diameter}"
            details = joined if face.horizontalAdvance(joined) <= width-4 else details + "\n" + diameter
        details, details_height = wrapped_label(details, face, width, 34)
        text(details, QRectF(0, y, width, details_height))
        y += details_height+8
        # Fit the whole screenshot without stretching or cropping its ROI overlays.
        image_height, image_width = 460, width*.49
        section_page, section_top = page, y
        ih = 0
        if options['includeImages']:
            scale = min(image_width/screenshot.width(), image_height/screenshot.height(), (bottom-y-100)/screenshot.height())
            iw, ih = screenshot.width()*scale, screenshot.height()*scale
            painter.drawImage(QRectF((image_width-iw)/2, y, iw, ih), screenshot)
        available = [] if air_report else [
            (tr(label), fmt(getattr(result, key)), "%" if key == "noise_percent" else "HU")
            for key, label in METRICS if getattr(result, key) is not None]
        if air_report and len(rois) == 1:
            available = [(tr('text.0173'), fmt(rois[0].mean_hu), 'HU'),
                         ('SD', fmt(rois[0].std_hu), 'HU')]
        if available:
            left = width*.53 if options["includeImages"] else 0
            table(tr('qa.reportSummary'), [tr('qa.reportMetric'), tr('qa.reportValue'), tr('qa.reportUnit')], available,
                  [2.5, 1.3, .8], left=left, extent_width=width-left)
        if options["includeImages"]:
            if page == section_page:
                y = max(y, section_top+ih) + 10
            note, note_height = wrapped_label(tr("qa.reportImageHint"), font(8), width, 32)
            if y + note_height > bottom:
                new_page()
            text(note, QRectF(0, y, width, note_height), size=8, color="#596f7e")
            y += note_height+6
        table(tr('text.1085'), ["ROI", tr('text.0173')+"\nHU", "SD\nHU", tr('text.0174')+"\nHU",
               tr('text.0175')+"\nHU", tr('qa.reportPixels')] + ([] if air_report else ["Δ"+tr('qa.reportCenter')+"\nHU"]),
              [[localize(r.label, translations), fmt(r.mean_hu), fmt(r.std_hu), fmt(r.minimum_hu),
                fmt(r.maximum_hu), str(r.pixel_count)] + ([] if air_report else [fmt(r.delta_center_hu)]) for r in rois],
              [1.3, 1, 1, 1, 1, 1] + ([] if air_report else [1]))
        if options['tableDetail'] == 'detailed':
            table(tr('qa.reportGeometry'), ["ROI / "+tr("qa.reportGroup"), "X\npx", "Y\npx", tr('qa.reportDiameter')+"\nmm", tr('qa.reportArea')+"\nmm²"],
                  [[localize(r.label, translations)+" / "+tr({"uniformity":"qa.uniformityGroup", "noise":"qa.noiseGroup", "air":"qa.airTab"}[r.group]), fmt(r.column), fmt(r.row), fmt(r.radius_mm*2),
                    fmt(r.area_mm2)] for r in rois], [2.3, 1, 1, 1, 1.5])
        entries = [options['organization'], options['department']] + [tr('report.'+key)+': '+content[key] for key in ('operator', 'reviewer', 'notes', 'conclusion') if content.get(key)]
        for label in entries:
            if not label: continue
            metrics = font(9)
            line_height = metrics.height()+10
            for line in wrapped_lines(label, metrics, width-4):
                if y+line_height > bottom:
                    new_page()
                text(line, QRectF(0, y, width, line_height))
                y += line_height
            y += 10
    finally:
        painter.end()
    data = bytes(buffer.data())
    buffer.close()
    return data
