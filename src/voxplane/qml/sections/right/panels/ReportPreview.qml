pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as Basic
import "../../../components" as Components
import "../../../theme"

// Only scale the frozen raster pages. Rebuilding a report could change its contents.
ColumnLayout {
    id: root
    required property var pages
    required property bool anonymous
    required property string statusText
    readonly property bool ready: pages.length > 0
    property bool enlarged: false
    spacing: 8

    onReadyChanged: {
        viewport.cancelFlick()
        enlarged = false
        viewport.contentX = 0
        viewport.contentY = 0
    }
    RowLayout {
        Layout.fillWidth: true
        Text {
            objectName: "reportPrivacyNotice"
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            text: qsTrId(root.anonymous ? "report.reviewIdentity" : "report.identityVisible")
            color: root.anonymous ? Theme.textSecondary : Theme.warningColor
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }
        Components.AppCheckBox {
            objectName: "reportPreviewZoom"
            visible: root.ready
            text: qsTrId("report.zoom")
            checked: root.enlarged
            onToggled: {
                viewport.cancelFlick()
                const top = viewport.contentY / (root.enlarged ? 2 : 1)
                root.enlarged = checked
                sheets.forceLayout()
                viewport.contentX = 0
                viewport.contentY = Math.min(top * (checked ? 2 : 1),
                                            viewport.contentHeight - viewport.height)
                viewport.forceActiveFocus(Qt.OtherFocusReason)
            }
        }
    }
    Item {
        id: frame
        Layout.fillWidth: true
        Layout.fillHeight: true
        Flickable {
            id: viewport
            objectName: "reportPreviewScroll"
            width: Math.max(0, frame.width - 10)
            height: Math.max(0, frame.height - (root.enlarged ? 10 : 0))
            boundsBehavior: Flickable.StopAtBounds
            clip: true
            contentWidth: width * (root.enlarged ? 2 : 1)
            contentHeight: Math.max(height, sheets.height)
            Keys.onRightPressed: horizontal.increase()
            Keys.onLeftPressed: horizontal.decrease()
            Keys.onDownPressed: vertical.increase()
            Keys.onUpPressed: vertical.decrease()
            Basic.ScrollBar.vertical: Components.AppScrollBar {
                id: vertical
                parent: frame
                height: viewport.height
                stepSize: size / 2
            }
            Basic.ScrollBar.horizontal: Components.AppScrollBar {
                id: horizontal
                parent: frame
                orientation: Qt.Horizontal
                x: 0
                y: frame.height - height
                width: viewport.width
                height: 8
                stepSize: size / 2
            }
            Column {
                id: sheets
                width: viewport.contentWidth
                spacing: root.enlarged ? 24 : 12
                Repeater {
                    model: root.pages
                    delegate: Image {
                        objectName: "reportPreviewPage"
                        required property string modelData
                        width: sheets.width
                        height: width * (sourceSize.height / Math.max(1, sourceSize.width))
                        source: modelData
                        fillMode: Image.PreserveAspectFit
                        cache: false
                    }
                }
                Text {
                    objectName: "reportPreviewStatus"
                    width: viewport.width
                    wrapMode: Text.Wrap
                    textFormat: Text.PlainText
                    visible: text.length > 0
                    text: root.statusText
                    color: Theme.textSecondary
                }
            }
        }
    }
}
