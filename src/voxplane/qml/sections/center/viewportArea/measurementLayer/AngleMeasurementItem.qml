pragma ComponentBehavior: Bound
import QtQuick
import "../LabelPlacement.js" as LabelPlacement
import QtQuick.Shapes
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
    required property var mappedPoints
    required property bool isDraft
    required property bool isSelected
    property alias labelItem: measurementLabel
    readonly property color lineColor: Theme.drawingLineColor(styleSettings, draftStyle)
    readonly property point a: mappedPoints?.[0] ?? Qt.point(0, 0)
    readonly property point vertex: mappedPoints?.[1] ?? Qt.point(0, 0)
    readonly property point b: mappedPoints?.[2] ?? Qt.point(0, 0)
    readonly property real startAngle: Math.atan2(a.y - vertex.y, a.x - vertex.x) * 180 / Math.PI
    readonly property real sweepAngle: {
        const end = Math.atan2(b.y - vertex.y, b.x - vertex.x) * 180 / Math.PI
        return ((end - startAngle + 540) % 360) - 180
    }
    readonly property real arcRadius: Math.min(24,
        Math.hypot(a.x - vertex.x, a.y - vertex.y) / 3,
        Math.hypot(b.x - vertex.x, b.y - vertex.y) / 3)

    MeasurementStroke {
        anchors.fill: parent
        ink: root.lineColor
        lineWidth: root.styleSettings.lineWidth ?? 1.5
        dashed: root.dashed
        pathData: "M " + root.a.x + " " + root.a.y + " L " + root.vertex.x + " "
            + root.vertex.y + " L " + root.b.x + " " + root.b.y
    }
    Shape {
        preferredRendererType: Shape.CurveRenderer
        antialiasing: true
        anchors.fill: parent
        visible: root.arcRadius > 1
        component Arc: ShapePath {
            fillColor: "transparent"
            PathAngleArc {
                centerX: root.vertex.x
                centerY: root.vertex.y
                radiusX: root.arcRadius
                radiusY: root.arcRadius
                startAngle: root.startAngle
                sweepAngle: root.sweepAngle
            }
        }
        Arc {
            strokeColor: Theme.drawingOutline(root.lineColor)
            strokeWidth: (root.styleSettings.lineWidth ?? 1.5) + 1.6
        }
        Arc {
            strokeColor: root.lineColor
            strokeWidth: root.styleSettings.lineWidth ?? 1.5
        }
    }
    Repeater {
        model: root.mappedPoints
        Rectangle {
            required property var modelData
            width: 6; height: 6; radius: 3
            x: modelData.x - 3; y: modelData.y - 3
            visible: root.isDraft || root.isSelected
            color: root.lineColor
            border.color: Theme.drawingOutline(root.lineColor)
        }
    }
    Text {
        id: measurementLabel
        objectName: "measurementLabel"
        readonly property var displayPosition: LabelPlacement.place(root.labelPosition || Qt.point(root.vertex.x + 14, root.vertex.y + 14),
            width, height, root.width, root.height, root.reservedRegions)
        x: displayPosition.x
        y: displayPosition.y
        visible: root.measurement?.metricsReady !== false
        text: root.measurement?.label ?? ""
        color: root.lineColor
        font.pixelSize: root.styleSettings.fontSize ?? 13
        font.bold: true
        style: Text.Outline
        styleColor: Theme.drawingOutline(root.lineColor)
    }
}
