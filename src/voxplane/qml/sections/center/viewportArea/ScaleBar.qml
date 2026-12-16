pragma ComponentBehavior: Bound
import QtQuick
import "../../../theme"

Item {
    id: root
    objectName: "imageScaleBar"
    required property real pixelsPerMm
    required property bool calibrated
    required property var options
    readonly property real availablePixels: Math.max(0, Math.min(width - 32, width * 0.25, 160))
    readonly property real lengthMm: {
        if (!calibrated || !Number.isFinite(pixelsPerMm) || pixelsPerMm <= 0)
            return 0
        const selected = options.lengthMm ?? 100
        const limit = Math.min(selected, availablePixels / pixelsPerMm)
        if (!(limit > 0) || !Number.isFinite(limit)) return 0
        const power = Math.pow(10, Math.floor(Math.log10(limit)))
        return Number(((limit >= 5 * power ? 5 : limit >= 2 * power ? 2 : 1) * power).toPrecision(8))
    }
    readonly property real barPixels: lengthMm * pixelsPerMm
    visible: options.enabled !== false && lengthMm > 0
    readonly property color ink: options.color ?? Theme.scaleText
    readonly property color outline: ink.r * 0.299 + ink.g * 0.587 + ink.b * 0.114 < 0.5
                                     ? Theme.overlayLightOutline : Theme.scaleOutline
    readonly property real inkWidth: Math.max(barPixels, scaleText.implicitWidth) + 2
    readonly property rect inkRect: Qt.rect((width - inkWidth)/2, scaleText.y - 1, inkWidth, height - scaleText.y + 6)
    readonly property var occupiedRegions: visible ? [inkRect] : []
    property var reservedRegions: []
    readonly property bool overlapsLabels: reservedRegions.some(r =>
        x + inkRect.x < r.x + r.width && x + inkRect.x + inkRect.width > r.x
        && y + inkRect.y < r.y + r.height && y + inkRect.y + inkRect.height > r.y)
    height: 28
    // Keep the physical length on the foreground stroke, independent of
    // the contrasting edge over high- or low-intensity image content.
    component Stroke: Rectangle {
        color: root.ink
        Rectangle {
            z: -1
            anchors.fill: parent
            anchors.margins: -1
            color: root.outline
        }
    }
    Stroke {
        id: line
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        width: root.barPixels
        height: 1
        Stroke { width: 1; height: 7; anchors.left: parent.left; anchors.verticalCenter: parent.verticalCenter }
        Stroke { width: 1; height: 7; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter }
    }
    Text {
        id: scaleText
        objectName: "scaleBarLabel"
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: line.top
        anchors.bottomMargin: 5
        text: root.lengthMm === 100 ? "10 cm" : root.lengthMm + " mm"
        color: line.color
        font.pixelSize: 11
        style: Text.Outline
        styleColor: root.outline
    }
}
