pragma ComponentBehavior: Bound
import QtQuick
import "../../../theme"

Item {
    id: root
    objectName: "viewportMetadataOverlay"
    required property var viewportController
    property bool technicalOnly: false
    readonly property string pendingSlice: viewportController?.pendingSliceText ?? ""
    property bool showPendingSlice: false
    onPendingSliceChanged: if (!pendingSlice) showPendingSlice = false
    Timer {
        // A quick seek needs no flash. Keep the latest target visible while
        // the user continues scrolling through one long read.
        interval: 150
        running: root.pendingSlice.length > 0 && !root.showPendingSlice
        onTriggered: root.showPendingSlice = !!root.pendingSlice
    }
    readonly property string sourceHistory: overlay.lossyHistory ? qsTrId("viewport.lossySource") : ""
    readonly property string technicalContext: sourceHistory
        ? [frameContext, sourceHistory].filter(Boolean).join("\n")
        : frameContext
    readonly property string frameContext: {
        if (overlay.planarRgbCapture)
            return qsTrId("basic.checkPlanarRgb")
        if (overlay.subtractionPending || overlay.projectionDerived)
            return [qsTrId(overlay.projectionDerived ? "cine.derived" : "cine.sourceFrame"),
                    overlay.subtractionPending ? qsTrId("cine.notSubtracted") : ""].filter(Boolean).join("\n")
        if (value("presentationKind") === "SC" && !technicalOnly)
            return qsTrId("basic.capture")
        if (value("scaleBasis") && !technicalOnly)
            return qsTrId(value("scaleBasis"))
        if (cprWorkspace && viewportController?.imageRows > 0
                && (overlay.cprHistorical || !value("cprRole").startsWith("reference")))
            return [overlay.cprHistorical ? qsTrId("cpr.statusHistoricalPlane") : (statusText || qsTrId("cpr.statusCurrentResult")), value("cprPathContext")].filter(Boolean).join("\n")
        if (cprWorkspace)
            return statusText
        return value("phaseNumber") ? "Phase: " + value("phaseNumber") + " / " + value("phaseCount") : ""
    }
    property bool hideSensitiveInfo: false
    property bool multiViewport: false
    property string viewMode: ""
    property real centerLabelGap: 24
    property real sharedCornerWidth: 0
    property real scaleTextBudget: 0
    readonly property real localCornerWidth: Math.max(0, (width - centerLabelGap) / 2)
    property string statusText: ""
    readonly property bool hasViewSelector: viewMode !== "" && !value("presentationKind")
    readonly property string modeLabel: ({stack: qsTrId("layout.originalSlices"), axial: qsTrId("layout.axialReconstruction"),
        coronal: qsTrId("layout.coronalReconstruction"), sagittal: qsTrId("layout.sagittalReconstruction")})[viewMode] ?? ""
    readonly property int textPixelSize: Math.max(10, Math.round((options.fontSize ?? 12) * fontScale))
    readonly property real textRowHeight: textPixelSize * (options.lineHeight ?? 1.2)
    readonly property real selectorWidth: Math.min(Math.ceil(modeMetrics.advanceWidth) + 30, Math.max(0, (width - centerLabelGap) / 2))
    readonly property real selectorHeight: Math.max(24, modeSizing.implicitHeight + 6)
    readonly property bool inlineViewPosition: hasViewSelector && (cprWorkspace || (options.topLeft ?? [])[0] === "viewPosition")
    readonly property rect positionRect: Qt.rect(modeRow.x + positionLabel.x, modeRow.y + positionLabel.y,
        positionLabel.width, positionLabel.height)
    readonly property string positionText: {
        const raw = value("viewPosition")
        if (!raw) return qsTrId("layout.orientationUnavailable")
        const planes = {Axial: qsTrId("layout.orientationAxial"), Coronal: qsTrId("layout.orientationCoronal"),
            Sagittal: qsTrId("layout.orientationSagittal"), Oblique: qsTrId("layout.orientationOblique")}
        // Read the actual frame geometry, not the selected reconstruction mode.
        // Preserve Oblique even in a reconstructed view.
        const text = viewMode === "stack" ? raw : raw.replace(/^(Axial|Coronal|Sagittal),?\s*/, "")
        return text.replace(/^(Axial|Coronal|Sagittal|Oblique)/, name => planes[name])
            .replace(", ", " · ").replace(/(\d)mm\b/g, "$1 mm")
    }
    TextMetrics { id: modeMetrics; font.pixelSize: root.textPixelSize; font.weight: Font.DemiBold; text: root.modeLabel }
    TextMetrics {
        id: positionMetrics
        font.pixelSize: root.textPixelSize
        font.features: ({ "tnum": 1 })
        // Decide CPR wrapping from the available space, never the live value.
        text: "S: 8888.88 mm"
    }
    Text {
        id: modeSizing
        visible: false
        width: Math.max(1, root.selectorWidth - 30)
        text: root.modeLabel
        font.pixelSize: root.textPixelSize; font.weight: Font.DemiBold
        wrapMode: Text.Wrap
        maximumLineCount: 4
    }
    readonly property var overlay: viewportController ? viewportController.overlayInfo : ({})
    readonly property var cursorInfo: viewportController ? viewportController.cursorController.cursorInfo : ({})
    readonly property var options: viewportController?.settingsController.canvasPreferences.corners ?? ({})
    readonly property bool petWorkspace: !!overlay.viewRole
    readonly property bool cprWorkspace: !!overlay.cprRole
    readonly property string spacingLine: field("spacing")
    readonly property string positionLine: field("viewPosition")
    readonly property string sliceLine: field("slice")
    readonly property string transformLine: field("transform")
    readonly property var transformParts: transformLine.split(" · ")
    readonly property var positionParts: positionLine.split(", ")
    readonly property var sliceParts: sliceLine.startsWith("Slice: ")
        ? ["Slice:", sliceLine.slice("Slice: ".length)] : []
    readonly property var thicknessParts: ["Source thk:", value("sliceThickness") + " mm"]
    readonly property string thicknessLine: field("sliceThickness")
    FontMetrics {
        id: readingMetrics
        font.pixelSize: root.textPixelSize
        font.weight: root.overlay.compactOverlay ? Font.Normal : Font.DemiBold
    }
    FontMetrics {
        id: minimumReadingMetrics
        font.pixelSize: 7
        font.weight: readingMetrics.font.weight
        font.features: root.cprWorkspace ? ({ "tnum": 1 }) : ({})
    }
    readonly property real thicknessWidth: readingMetrics.advanceWidth("Source thickness: 888.888 mm") + 2
    readonly property real positionWidth: readingMetrics.advanceWidth("Sagittal, R: 8888.888mm") + 2
    readonly property real sliceWidth: readingMetrics.advanceWidth("Slice: 8888.88 / 8888") + 2
    readonly property real transformWidth: readingMetrics.advanceWidth("Rot: 270° · Flip: HV") + 2
    readonly property real bottomTextHeight: Math.max(bottomLeft.visible ? bottomLeft.height : 0,
                                                     bottomRight.visible ? bottomRight.height : 0)
    readonly property real topLeftTextHeight: (topLeft.visible ? topLeft.height : 0) + (hasViewSelector ? modeRow.height : 0)
    readonly property real bottomLeftTextHeight: bottomLeft.visible ? bottomLeft.height : 0
    readonly property real fontScale: multiViewport || width < 640 || height < 480 ? 0.85 : 1
    readonly property color backgroundColor: viewportController?.canvasBackgroundColor ?? Theme.imageBlack
    readonly property bool lightBackground: backgroundColor.r * 0.299 + backgroundColor.g * 0.587 + backgroundColor.b * 0.114 > 0.6
    readonly property color textColor: options.colorMode === "custom" ? options.color : lightBackground ? Theme.overlayDarkText : Theme.overlayText
    readonly property string unitWarning: overlay.ctUnitUnknown ? qsTrId("ct.unitUnknown") : ""
    // A configured field may be missing from the rendered rows in a small tile.
    readonly property bool unitWarningVisible: visible && unitWarning !== ""
        && [topLeft, topRight, bottomLeft, bottomRight].some(c => c.visible && c.rows.includes(unitWarning))
    TextMetrics {
        id: warningSize
        text: root.unitWarning
        font.pixelSize: root.textPixelSize
        font.weight: root.overlay.compactOverlay ? Font.Normal : Font.DemiBold
    }
    readonly property bool hasOverlayContent: technicalContext.length > 0 || showPendingSlice || !technicalOnly
    visible: hasOverlayContent

    readonly property var occupiedRegions: {
        if (!visible) return []
        const regions = [topLeft, topRight, bottomLeft, bottomRight].filter(item => item.visible)
            .map(item => ({x: item.x + (item.horizontalAlignment === Text.AlignRight ? item.width - item.inkWidth : 0),
                           y: item.y, width: item.inkWidth, height: item.height}))
        if (modeRow.visible)
            regions.push({x: modeRow.x, y: modeRow.y, width: modeRow.width, height: modeRow.height})
        return regions
    }

    function value(key) {
        const text = String(overlay[key] ?? "").trim()
        return text === "--" || text === "—" ? "" : text
    }
    function label(key, title, unit = "") { const text = value(key); return text ? title + text + unit : "" }
    function windowLabels(ct) {
        if (!ct && viewportController?.voiLutActive) return ["VOI LUT"]
        return [label(ct ? "ctWindowWidth" : "windowWidth", ct ? "CT WW: " : "WW: "),
                label(ct ? "ctWindowCenter" : "windowCenter", "WL: ")].filter(Boolean)
    }
    function planePosition() {
        return value("viewPosition")
            .replace(/^(Axial|Coronal|Sagittal|Oblique)/, name => name.toUpperCase())
            .replace(", ", " · ").replace(/(\d)mm\b/g, "$1 mm")
    }
    // Corner field labels stay English regardless of UI or external language packs.
    // Patient and series values are source metadata and are never translated.
    function field(key) {
        // Descriptions, manufacturer strings and UIDs can all identify a case.
        // A custom corner layout must respect the same masking as defaults.
        if (hideSensitiveInfo) {
            if (!["viewPosition", "slice", "modality", "exposure", "sliceThickness", "window",
                   "cursor", "zoom", "transform", "instanceNumber", "matrix", "spacing",
                   "cprDistance", "cprSampling"].includes(key)) return ""
            if (key === "exposure" && value("modality") === "PT") return ""
        }
        switch (key) {
        case "viewPosition": {
            if (value("cprRole") === "curved") return value("cprReconstruction") || "CPR"
            if (value("cprRole") === "cross") return "CROSS-SECTION"
            const role = value("viewRole")
            if (role === "fusion")
                return ["FUSION", planePosition()].filter(Boolean).join(" · ")
            if (role === "mip") return value("viewType")
            if (role) return [role === "ct" ? "CT" : "PET", planePosition()].filter(Boolean).join(" · ")
            return value("viewPosition") || value("viewType").toUpperCase()
        }
        case "slice": {
            if (overlay.clipNumber)
                return "Clip: " + overlay.clipNumber + " / " + overlay.clipCount
                    + " · Frame: " + overlay.sourceFrameNumber + " / " + overlay.sourceFrameCount
                    + (overlay.elapsedMs != null ? " · " + Math.round(overlay.elapsedMs * 10) / 10 + " ms" : "")
            if (overlay.presentationKind)
                return Number(value("sliceCount")) > 1 ? "Image: " + value("sliceIndex") + " / " + value("sliceCount") : ""
            if (value("viewRole") === "mip") return overlay.registrationPreview ? "Reduced-resolution projection" : "Whole-volume projection"
            if (petWorkspace) return value("sliceIndex") ? "Reformatted slice: " + value("sliceIndex") + " / " + value("sliceCount")
                + (overlay.compactOverlay || !value("sourceSliceCount") ? "" : "\nSource images: " + value("sourceSliceCount")
                    + " (" + (value("viewRole") === "ct" ? "CT" : "PET") + ")") : ""
            return label("sliceIndex", "Slice: ") + (value("sliceCount") ? " / " + value("sliceCount") : "")
        }
        case "studyDate": return value("viewRole") === "fusion"
            ? [label("ctStudyDate", "CT study date: "), label("petStudyDate", "PET study date: ")].filter(Boolean).join("\n")
            : label("studyDate", "Study date: ")
        case "patientName": return label("patientName", "Patient: ")
        case "patientId": return overlay.suppressIdentifiers ? "" : label("patientId", "ID: ")
        case "seriesDescription": return value("viewRole") === "fusion"
            ? [label("ctSeries", "CT series: "), label("petSeries", "PET series: ")].filter(Boolean).join("\n")
            : value(key)
        case "exposure": return value("modality") === "MR" ? value("mrParameters") : value("modality") === "PT"
            ? [label("radiopharmaceutical", "Tracer: "),
               petWorkspace ? [label("correctedImage", "Corrections: "), label("decayCorrection", "Decay correction: ")].filter(Boolean).join("\n")
                   : "Correction: " + value("correctedImage") + " · " + value("decayCorrection")].filter(Boolean).join("\n")
            : [label("kvp", "kV: "), label("tubeCurrentMa", "mA: ")].filter(Boolean).join("   ")
        case "sliceThickness": return label("sliceThickness", overlay.cprRole ? "Source thk: "
            : petWorkspace || overlay.reformatted ? "Source thickness: " : "Thickness: ", " mm")
        case "window": {
            if (overlay.sourceColor === true) return ""
            if (overlay.ctUnitUnknown && overlay.mappingMode !== "custom")
                return windowLabels(false).join("   ") + "\n" + unitWarning
            if (overlay.derivedMapping) {
                const mode = overlay.mappingMode === "custom" ? "Custom range" : "Source mapping"
                const range = value("mappingLower") && value("mappingUpper")
                    ? mode + ": " + value("mappingLower") + " – " + value("mappingUpper") + " " + value("pixelUnit")
                    : mode
                return overlay.ctUnitUnknown ? range + "\n" + unitWarning : range
            }
            if (value("modality") === "PT") {
                const lines = [label("petDisplayUpper", petWorkspace ? "Display range: 0 – " : "PET Range: 0 – ", " " + value("pixelUnit"))]
                if (!overlay.compactOverlay)
                    lines.push(label("petUnits", petWorkspace ? "DICOM units: " : "Source Units: "),
                               label("suvType", petWorkspace ? "SUV type: " : "SUV Type: "))
                if (value("viewRole") === "fusion")
                    lines.push(windowLabels(true).join("   "))
                return lines.filter(Boolean).join("\n")
            }
            return windowLabels(false).join("   ")
        }
        case "cursor": if (overlay.registrationPreview) return "Preview MIP · Release to refine"
            if (cprWorkspace) return cursorInfo.inside
                ? (cursorInfo.label ?? "Value") + ": " + cursorInfo.value + " " + (cursorInfo.unit ?? "") : ""
            return (petWorkspace ? "Col: " : "X: ") + (cursorInfo.x ?? "--") + (petWorkspace ? "   Row: " : "   Y: ") + (cursorInfo.y ?? "--")
            + (overlay.sourceColor === true ? "" : "\n" + (value("viewRole") === "mip" ? "PET max" : cursorInfo.label ?? "Value") + ": " + (cursorInfo.value ?? "--") + " " + (cursorInfo.unit ?? ""))
            + (viewportController?.secondaryCursorText ? "\n" + viewportController.secondaryCursorText : "")
        case "zoom": return label("zoom", "Zoom: ")
        case "matrix": return value("rows") && value("columns") ? (petWorkspace ? "Matrix: " : "") + value("rows") + " × " + value("columns") : ""
        case "spacing": return value("pixelSpacingY") && value("pixelSpacingX")
            ? "Row × col: " + value("pixelSpacingY") + " × " + value("pixelSpacingX") + " mm" : ""
        default: return value(key)
        }
    }
    function fieldsFor(corner) {
        // Anonymous exports use a closed allowlist, never configured metadata.
        if (technicalOnly) return cprWorkspace && corner === "topLeft"
            ? ["viewPosition", "cprDistance"] : []
        const compactFields = ["viewPosition", "slice", "patientName", "patientId", "studyDate", "window", "transform", "cursor"]
        // CPR uses one source volume. Identity/acquisition metadata belongs to
        // the tab/series context; output indices count path samples, not slices.
        const cprFields = {topLeft: String(overlay.cprRole ?? "").startsWith("reference")
            ? ["viewPosition", "slice"] : ["viewPosition", "cprDistance", "cprSampling"], topRight: [], bottomLeft: ["window"], bottomRight: ["cursor"]}
        return (cprWorkspace ? cprFields[corner] : options[corner] ?? []).filter((key, index) => !(corner === "topLeft" && inlineViewPosition && index === 0))
            .filter(key => !overlay.compactOverlay || compactFields.includes(key))
    }
    // Size typical readings once for the current layout. Crossing 99/100 or
    // moving from air to tissue must not change the apparent size of a digit.
    // Longer values and units can still shrink further to fit the corner.
    Text {
        id: cursorSizing
        visible: false
        width: Math.max(1, Math.floor(topLeft.width))
        readonly property string digits: root.viewportController?.imageColumns >= 1000
            || root.viewportController?.imageRows >= 1000 ? "8888" : "888"
        text: (root.petWorkspace ? "Col: " + digits + "   Row: " + digits : "X: " + digits + "   Y: " + digits)
            + "\nCT: -8888.8 HU"
        font.pixelSize: root.textPixelSize
        font.weight: root.overlay.compactOverlay ? Font.Normal : Font.DemiBold
        fontSizeMode: Text.HorizontalFit
        minimumPixelSize: 7
    }
    component CornerText: Item {
        id: corner
        required property string section
        objectName: "overlay-" + section
        readonly property var fields: root.fieldsFor(section)
        // Only the corner selected for the cursor should track mouse events.
        readonly property string cursorText: fields.includes("cursor") ? root.field("cursor") : ""
        readonly property var cursorLines: cursorText ? cursorText.split("\n") : []
        readonly property string values: fields.map(key => key === "cursor" ? cursorText : root.field(key))
            .filter(Boolean).join("\n")
        property string text: values
        property int horizontalAlignment: Text.AlignLeft
        property real reservedHeight: 0
        readonly property real pixelSize: root.textPixelSize
        readonly property real preferredHeight: pixelSize * (root.options.lineHeight ?? 1.2)
        readonly property int maxRows: root.overlay.compactOverlay ? 4 : 12
        readonly property int originalLimit: Math.max(0, Math.min(maxRows,
            Math.floor((root.height / 2 - 12 - reservedHeight) / preferredHeight)))
        // Keep the original rows first. When adding technical readings above
        // a calibrated scale, use excess leading before consuming its space.
        readonly property real scaleBudget: section.startsWith("bottom") ? root.scaleTextBudget : 0
        readonly property int expandedLimit: scaleBudget > 0 ? Math.min(maxRows,
            Math.floor(scaleBudget / Math.min(preferredHeight, pixelSize * 1.2))) : originalLimit
        readonly property int rowLimit: Math.max(originalLimit, expandedLimit)
        readonly property real rowHeight: scaleBudget > 0 && rows.length > primaryRows.length
            ? Math.min(preferredHeight, scaleBudget / rows.length) : preferredHeight
        readonly property var windowFields: root.windowLabels(root.value("viewRole") === "fusion")
        readonly property string windowLine: windowFields.join("   ")
        // Even at the smallest readable size a full decimal can exceed one
        // line. Move only the label, leaving the numeric string intact.
        readonly property var windowRows: {
            if (!fields.includes("window")) return windowFields
            const result = []
            for (const field of windowFields) {
                const colon = field.indexOf(": ")
                if (colon > 0 && minimumReadingMetrics.advanceWidth(field) > Math.floor(width))
                    result.push(field.slice(0, colon + 1), field.slice(colon + 2))
                else result.push(field)
            }
            return result
        }
        // Split only the configured readings. Reserve space for other rows first,
        // especially window values and source warnings. Use fixed width examples
        // so the layout remains stable when the crosshair crosses an integer.
        readonly property bool reflowMpr: root.overlay.reformatted === true
            && !root.petWorkspace && !root.cprWorkspace && !root.technicalOnly
        function wrapReadings(lines) {
            let spare = originalLimit - lines.length
            // Adjacent MPR columns can differ by a fraction of a pixel.
            const available = Math.floor(width)
            if (!reflowMpr || spare <= 0 || available >= root.thicknessWidth) return lines
            const result = []
            for (const line of lines) {
                let pair
                if (line === root.positionLine && available < root.positionWidth)
                    pair = root.positionParts
                else if (line === root.thicknessLine)
                    pair = root.thicknessParts
                else if (line === root.sliceLine && available < root.sliceWidth)
                    pair = root.sliceParts
                else if (line === root.transformLine && available < root.transformWidth)
                    pair = root.transformParts
                if (spare > 0 && pair?.length === 2) {
                    result.push(pair[0], pair[1])
                    spare--
                } else result.push(line)
            }
            return result
        }
        readonly property var primaryRows: {
            const lines = text.split("\n").filter(line => line
                && (line !== root.unitWarning || warningSize.advanceWidth + 2 <= width))
            const index = lines.indexOf(windowLine)
            if (index < 0 || originalLimit === 0) return wrapReadings(lines.slice(0, originalLimit))
            const split = originalLimit >= windowFields.length && windowSize.advanceWidth > width
            const values = split ? windowFields : [windowLine]
            const before = lines.slice(0, Math.min(index, originalLimit - values.length))
            return wrapReadings(before.concat(values, lines.slice(index + 1)).slice(0, originalLimit))
        }
        readonly property var mrReadings: {
            if (!fields.includes("exposure") || root.value("modality") !== "MR") return []
            const lines = root.field("exposure").split("\n")
            return lines.concat(lines.join(" · ").split(" · "))
        }
        // Only spend rows left after fitting the window, geometry and warnings.
        // Keep each MR parameter together with its value and unit.
        readonly property var rows: {
            let spare = expandedLimit - primaryRows.length
            const extra = windowRows.length - windowFields.length
            if (spare <= 0 || (!mrReadings.length && !extra)) return primaryRows
            const lines = primaryRows.slice()
            const index = extra > 0 && spare >= extra ? lines.indexOf(windowFields[0]) : -1
            if (index >= 0 && windowFields.every((field, i) => lines[index + i] === field)) {
                lines.splice(index, windowFields.length, ...windowRows)
                spare -= extra
            }
            if (spare <= 0 || !mrReadings.length) return lines
            const result = []
            for (const line of lines) {
                const pair = spare > 0 && mrReadings.includes(line)
                    && readingMetrics.advanceWidth(line) > Math.floor(width) ? line.split(" · ") : []
                if (pair.length === 2) {
                    result.push(pair[0], pair[1])
                    spare--
                } else result.push(line)
            }
            return result
        }
        TextMetrics {
            id: windowSize
            text: corner.windowLine
            font: inkSizing.font
        }
        width: root.sharedCornerWidth > 0 ? Math.min(root.localCornerWidth, root.sharedCornerWidth) : root.localCornerWidth
        height: rows.length * rowHeight
        clip: true
        visible: root.viewportController !== null && text.length > 0
        readonly property real inkWidth: Math.min(width, inkSizing.implicitWidth)
        Text {
            id: inkSizing
            visible: false
            textFormat: Text.PlainText
            text: corner.rows.join("\n")
            font.pixelSize: corner.pixelSize
            font.features: root.cprWorkspace ? ({ "tnum": 1 }) : ({})
            font.weight: root.overlay.compactOverlay ? Font.Normal : Font.DemiBold
        }
        Column {
            width: parent.width
            Repeater {
                model: corner.rows.length
                Text {
                    required property int index
                    objectName: "cornerInformationLine"
                    width: corner.width
                    height: corner.rowHeight
                    text: corner.rows[index] ?? ""
                    // Keep the complete plane coordinate, source warning and
                    // fractional window values visible in narrow viewports.
                    readonly property bool isReading: corner.cursorLines.includes(text)
                    fontSizeMode: isReading || text === corner.windowLine || corner.windowFields.includes(text)
                        || corner.windowRows.includes(text) || corner.mrReadings.includes(text)
                        || text === root.spacingLine || text === root.thicknessLine
                        || text === root.positionLine || text === root.sourceHistory
                        || (text === root.frameContext && root.overlay.phaseNumber > 0)
                        || (corner.reflowMpr && (text === root.sliceLine || text === root.transformLine
                            || root.positionParts.includes(text) || root.thicknessParts.includes(text)
                            || root.sliceParts.includes(text) || root.transformParts.includes(text)))
                        ? Text.HorizontalFit : Text.FixedSize
                    minimumPixelSize: minimumReadingMetrics.font.pixelSize
                    color: text === root.unitWarning || text === root.sourceHistory
                        ? (root.lightBackground ? Theme.overlayDarkText : Theme.warningOnCanvas)
                        : root.textColor
                    font.pixelSize: isReading ? cursorSizing.fontInfo.pixelSize : corner.pixelSize
                    font.features: root.cprWorkspace ? ({ "tnum": 1 }) : ({})
                    font.weight: root.overlay.compactOverlay ? Font.Normal : Font.DemiBold
                    horizontalAlignment: corner.horizontalAlignment
                    verticalAlignment: Text.AlignVCenter
                    style: Text.Outline
                    styleColor: root.lightBackground ? Theme.overlayLightOutline : Theme.overlayOutline
                    textFormat: Text.PlainText
                    wrapMode: Text.NoWrap
                    maximumLineCount: 1
                    elide: Text.ElideRight
                }
            }
        }
    }
    // The live dropdown is a sibling of the exported viewport. Keep plain text here
    // so a captured image retains the view mode and physical position, without UI.
    Item {
        id: modeRow
        objectName: "twoDModeInformation"
        x: 2; y: 2
        width: topLeft.width
        readonly property bool positionOnNextLine: root.inlineViewPosition
            && (root.cprWorkspace ? positionMetrics.advanceWidth : positionLabel.implicitWidth)
                > Math.max(0, width - root.selectorWidth - 4)
        height: root.selectorHeight + (positionOnNextLine ? root.textRowHeight : 0)
        visible: root.hasViewSelector && !root.technicalOnly
        Text {
            objectName: "twoDModeLabel"
            width: Math.max(0, root.selectorWidth - 30); height: root.selectorHeight
            text: root.modeLabel
            font.pixelSize: root.textPixelSize; font.weight: Font.DemiBold
            verticalAlignment: Text.AlignVCenter
            color: root.textColor
            style: Text.Outline
            styleColor: root.lightBackground ? Theme.overlayLightOutline : Theme.overlayOutline
            elide: Text.ElideRight
            wrapMode: Text.Wrap
            maximumLineCount: 4
        }
        Text {
            id: positionLabel
            objectName: "twoDModePosition"
            x: modeRow.positionOnNextLine ? 0 : root.selectorWidth + 4
            y: modeRow.positionOnNextLine ? root.selectorHeight : 0
            width: Math.max(0, parent.width - x)
            height: modeRow.positionOnNextLine ? root.textRowHeight : root.selectorHeight
            visible: root.inlineViewPosition
            text: root.inlineViewPosition ? root.positionText : ""
            fontSizeMode: Text.HorizontalFit
            minimumPixelSize: 7
            font.pixelSize: root.textPixelSize; font.weight: Font.Normal
            font.features: root.cprWorkspace ? ({ "tnum": 1 }) : ({})
            verticalAlignment: Text.AlignVCenter
            color: root.textColor
            style: Text.Outline
            styleColor: root.lightBackground ? Theme.overlayLightOutline : Theme.overlayOutline
            textFormat: Text.PlainText
            elide: Text.ElideRight
        }
    }
    CornerText {
        id: topLeft
        section: "topLeft"
        anchors.left: parent.left; anchors.top: parent.top
        anchors.leftMargin: 2
        anchors.topMargin: 2 + reservedHeight
        reservedHeight: root.hasViewSelector && !root.technicalOnly ? modeRow.height : 0
    }
    CornerText {
        id: topRight
        section: "topRight"
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: 2
        horizontalAlignment: Text.AlignRight
        text: [root.technicalContext, root.showPendingSlice ? root.pendingSlice : "",
               values].filter(Boolean).join("\n")
    }
    CornerText { id: bottomLeft; section: "bottomLeft"; anchors.left: parent.left; anchors.bottom: parent.bottom; anchors.margins: 2 }
    CornerText { id: bottomRight; section: "bottomRight"; anchors.right: parent.right; anchors.bottom: parent.bottom; anchors.margins: 2; horizontalAlignment: Text.AlignRight }
}
