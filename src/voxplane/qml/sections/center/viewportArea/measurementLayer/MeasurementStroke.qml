pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Shapes
import "../../../../theme"

Shape {
    id: stroke
    required property color ink
    required property real lineWidth
    required property string pathData
    property bool dashed: false
    property bool filled: false
    property alias strokeName: foreground.objectName

    preferredRendererType: Shape.CurveRenderer
    antialiasing: true

    component StrokePath: ShapePath {
        // Qt dash lengths are multiples of stroke width. Keep both paths
        // in register so a draft never looks like a completed measurement.
        readonly property real scaleFactor: stroke.lineWidth / strokeWidth
        strokeStyle: stroke.dashed ? ShapePath.DashLine : ShapePath.SolidLine
        dashPattern: [4 * scaleFactor, 2 * scaleFactor]
        // Round caps on a wide outline can close every gap at width 1.
        capStyle: stroke.dashed ? ShapePath.FlatCap : ShapePath.RoundCap
        joinStyle: ShapePath.RoundJoin
        fillColor: stroke.filled ? strokeColor : "transparent"
        PathSvg { path: stroke.pathData }
    }

    StrokePath {
        objectName: stroke.strokeName ? stroke.strokeName + "Outline" : ""
        strokeColor: Theme.drawingOutline(stroke.ink)
        strokeWidth: stroke.lineWidth + 1.6
    }
    StrokePath {
        id: foreground
        strokeColor: stroke.ink
        strokeWidth: stroke.lineWidth
    }
}
