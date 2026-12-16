pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import "../components" as Components
import "../theme"

Rectangle {
    id: root
    required property var controller
    required property bool shortcutsAllowed
    color: Theme.panelBackgroundStrong
    border.color: Theme.panelBorder
    radius: 6

    Shortcut {
        context: Qt.WindowShortcut
        sequence: "Escape"
        enabled: root.shortcutsAllowed && cancel.enabled
        onActivated: root.controller.cancel()
    }
    RowLayout {
        anchors.fill: parent
        anchors.leftMargin: 12
        anchors.rightMargin: 6
        spacing: 10

        Components.AppBusyIndicator {
            Layout.preferredWidth: 18
            Layout.preferredHeight: 18
            running: root.visible
        }
        Text {
            objectName: "activeWorkspaceRestoreMessage"
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            text: root.controller?.cancelling ? qsTrId("batch.cancelling") : (root.controller?.message ?? "")
            color: Theme.textPrimary
            font.pixelSize: 13
            textFormat: Text.PlainText
            elide: Text.ElideRight
        }
        Components.AppButton {
            id: cancel
            objectName: "cancelActiveWorkspaceRestore"
            text: qsTrId("text.0642")
            enabled: !!root.controller && root.controller.restoring && !root.controller.cancelling
            compact: true
            onClicked: root.controller.cancel()
        }
    }
}
