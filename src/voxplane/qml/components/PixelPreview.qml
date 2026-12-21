pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Window
import QtQuick.Controls.Basic as Basic

// Keep both export checks at one source pixel per physical screen pixel.
// Reserve space outside the image for scroll bars, including the last row and column.
Item {
    id: root
    required property string imageName
    required property string scrollName
    required property url source
    required property bool actualSize
    property real pixelAspect: 1
    readonly property bool ready: frame.ready
    readonly property real nativeWidth: frame.sourceSize.width / Screen.devicePixelRatio
    readonly property real nativeHeight: frame.sourceSize.height / Screen.devicePixelRatio
    readonly property real gutter: 10
    readonly property bool overflowX: actualSize && nativeWidth > width
    readonly property bool overflowY: actualSize && nativeHeight > height

    onActualSizeChanged: {
        viewport.cancelFlick()
        viewport.contentX = 0
        viewport.contentY = 0
        if (actualSize)
            viewport.forceActiveFocus(Qt.OtherFocusReason)
    }
    Flickable {
        id: viewport
        objectName: root.scrollName
        width: Math.max(0, root.width - (root.overflowY ||
                (root.overflowX && root.nativeHeight > root.height - root.gutter) ? root.gutter : 0))
        height: Math.max(0, root.height - (root.overflowX ||
                (root.overflowY && root.nativeWidth > root.width - root.gutter) ? root.gutter : 0))
        clip: true
        interactive: root.actualSize
        boundsBehavior: Flickable.StopAtBounds
        contentWidth: Math.max(width, frame.width)
        contentHeight: Math.max(height, frame.height)
        Keys.enabled: root.actualSize
        Keys.onRightPressed: horizontal.increase()
        Keys.onLeftPressed: horizontal.decrease()
        Keys.onDownPressed: vertical.increase()
        Keys.onUpPressed: vertical.decrease()
        Basic.ScrollBar.vertical: AppScrollBar {
            id: vertical
            objectName: root.scrollName + "Vertical"
            parent: root
            height: viewport.height
            stepSize: size / 2
        }
        Basic.ScrollBar.horizontal: AppScrollBar {
            id: horizontal
            objectName: root.scrollName + "Horizontal"
            parent: root
            orientation: Qt.Horizontal
            x: 0
            y: root.height - height
            width: viewport.width
            height: 8
            stepSize: size / 2
        }
        Image {
            id: frame
            objectName: root.imageName
            readonly property bool ready: status === Image.Ready
            readonly property real fit: Math.min(viewport.width / Math.max(1, sourceSize.width),
                                                 viewport.height / Math.max(1, sourceSize.height * root.pixelAspect))
            source: root.source
            width: root.actualSize ? root.nativeWidth : fit * sourceSize.width
            height: root.actualSize ? root.nativeHeight : fit * sourceSize.height * root.pixelAspect
            x: (viewport.contentWidth - width) / 2
            y: (viewport.contentHeight - height) / 2
            fillMode: Image.Stretch
            smooth: !root.actualSize
            cache: false
        }
    }
}
