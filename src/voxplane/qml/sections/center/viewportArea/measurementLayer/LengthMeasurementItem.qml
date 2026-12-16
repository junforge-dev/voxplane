import QtQuick
import "../LabelPlacement.js" as LabelPlacement
import "../../../../theme"

Item {
    id: root

    property var preferences: ({})
    readonly property var styleSettings: preferences.measurement ?? ({})
    property bool draftStyle: isDraft
    readonly property bool dashed: Theme.drawingLineDashed(styleSettings, draftStyle)
    property var labelPosition: null
    property var reservedRegions: []
    required property var measurement

    required property var isDraft
    required property bool isSelected
    property alias labelItem: measurementLabel
    property var mappedPoints: [
        Qt.point(Number(measurement?.startColumn ?? 0) + 0.5, Number(measurement?.startRow ?? 0) + 0.5),
        Qt.point(Number(measurement?.endColumn ?? 0) + 0.5, Number(measurement?.endRow ?? 0) + 0.5)
    ]

    property var renderedPoints: mappedPoints

    readonly property color measurementColor: Theme.drawingLineColor(styleSettings, draftStyle,
        measurement?.type === "arrow" ? Theme.annotationLineColor(styleSettings) : undefined)

    readonly property real startX:
        (mappedPoints?.length ?? 0) > 0 ? mappedPoints[0].x : 0

    readonly property real startY:
        (mappedPoints?.length ?? 0) > 0 ? mappedPoints[0].y : 0

    readonly property real endX:
        (mappedPoints?.length ?? 0) > 1 ? mappedPoints[mappedPoints.length - 1].x : 0

    readonly property real endY:
        (mappedPoints?.length ?? 0) > 1 ? mappedPoints[mappedPoints.length - 1].y : 0

    MeasurementStroke {
        anchors.fill: parent
        ink: root.measurementColor
        lineWidth: root.styleSettings.lineWidth ?? 1.5
        dashed: root.dashed
        pathData: root.renderedPoints?.length > 0
            ? "M " + root.renderedPoints.map(p => p.x + " " + p.y).join(" L ") : ""
    }

    MeasurementStroke {
        anchors.fill: parent
        visible: root.measurement?.type === "arrow"
        ink: root.measurementColor
        lineWidth: root.styleSettings.lineWidth ?? 1.5
        filled: true
        readonly property real angle: Math.atan2(root.endY - root.startY, root.endX - root.startX)
        readonly property real headSize: root.styleSettings.annotationSize ?? 14
        function wing(offset) {
            return (root.endX - headSize * Math.cos(angle + offset)) + " "
                + (root.endY - headSize * Math.sin(angle + offset))
        }
        pathData: visible ? "M " + root.endX + " " + root.endY
            + " L " + wing(-0.45) + " L " + wing(0.45) + " Z" : ""
    }

    Repeater {
        model: root.mappedPoints
        Rectangle {
            required property var modelData
            objectName: "measurementControlPoint"
            width: 6; height: 6; radius: 1
            color: root.measurementColor
            border.color: Theme.drawingOutline(root.measurementColor)
            visible: root.isDraft || root.isSelected
            x: modelData.x - width / 2
            y: modelData.y - height / 2
        }
    }

    Text {
        id: measurementLabel
        objectName: "measurementLabel"
        readonly property var displayPosition: LabelPlacement.place(root.labelPosition || Qt.point((root.startX + root.endX)/2 + 6, (root.startY + root.endY)/2 - height - 4),
            width, height, root.width, root.height, root.reservedRegions)
        x: displayPosition.x
        y: displayPosition.y

        visible: root.measurement?.type !== "arrow" && root.measurement?.metricsReady !== false
        text: root.measurement?.label ?? "--"
        color:  root.measurementColor
        font.pixelSize: root.styleSettings.fontSize ?? 13
        font.bold: true

        style: Text.Outline
        styleColor: Theme.drawingOutline(root.measurementColor)
    }
}
