pragma ComponentBehavior: Bound
import QtQuick
import "../../../theme"

Canvas {
    id: overlay
    objectName: "documentOverlay"
    required property var document
    required property var coordinateMapper
    required property var transformState
    readonly property var points: visible ? document?.points ?? [] : []

    onVisibleChanged: if (visible) requestPaint()
    onTransformStateChanged: if (visible) requestPaint()
    onPointsChanged: if (visible) requestPaint()
    onWidthChanged: if (visible) requestPaint()
    onHeightChanged: if (visible) requestPaint()
    onPaint: {
        const ctx = getContext("2d")
        ctx.reset()
        if (!points.length)
            return
        ctx.beginPath()
        for (let i = 0; i < points.length; ++i) {
            const point = coordinateMapper.mapDicomPixelToItem(overlay, points[i][0], points[i][1])
            if (points.length === 1)
                ctx.arc(point.x, point.y, 5, 0, 2 * Math.PI)
            else if (i === 0)
                ctx.moveTo(point.x, point.y)
            else
                ctx.lineTo(point.x, point.y)
        }
        ctx.lineJoin = "round"
        ctx.strokeStyle = Theme.reviewOutline
        ctx.lineWidth = 4
        ctx.stroke()
        ctx.strokeStyle = Theme.reviewStroke
        ctx.lineWidth = 2
        ctx.stroke()
    }
    Rectangle {
        anchors.horizontalCenter: parent.horizontalCenter
        y: 30
        width: badge.implicitWidth + 16
        height: badge.implicitHeight + 8
        radius: 4
        color: Theme.reviewBadgeBackground
        Text {
            id: badge
            anchors.centerIn: parent
            text: overlay.visible ? qsTrId("review.badge").arg(overlay.document.kind)
                .arg(overlay.document.position) : ""
            color: Theme.reviewStroke
            font.pixelSize: 12
        }
    }
}
