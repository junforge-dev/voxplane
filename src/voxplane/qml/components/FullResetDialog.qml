import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "../theme"

AppDialog {
    id: dialog
    objectName: "fullResetDialog"
    required property var tools
    property var owner: null
    property var losses: []
    property string scopeLabel: ""
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(420, parent.width - 32)
    title: qsTrId("tools.resetAll")
    defaultButton: cancel
    escapeButton: cancel
    onOpened: cancel.forceActiveFocus(Qt.TabFocusReason)
    onToolsChanged: if (visible && owner !== tools) reject()
    onAccepted: if (owner && owner === tools) owner.confirmFullReset()
    onRejected: if (owner) owner.cancelFullReset()
    Connections {
        target: dialog.tools
        ignoreUnknownSignals: true
        function onFullResetConfirmationRequested(scope, affected) {
            dialog.owner = dialog.tools
            dialog.scopeLabel = scope
            dialog.losses = affected
            dialog.open()
        }
    }
    contentItem: ColumnLayout {
        spacing: 6
        Text {
            Layout.fillWidth: true
            text: dialog.scopeLabel ? qsTrId(dialog.scopeLabel) : ""
            color: Theme.textPrimary
            wrapMode: Text.Wrap
        }
        Repeater {
            model: dialog.losses
            Text {
                required property string modelData
                Layout.fillWidth: true
                text: "•  " + qsTrId(modelData)
                color: Theme.textPrimary
                wrapMode: Text.Wrap
            }
        }
    }
    footer: AppDialogFooter {
        AppButton {
            id: cancel
            objectName: "cancelFullReset"
            text: qsTrId("toolbar.cancel")
            onClicked: dialog.reject()
        }
        AppButton {
            objectName: "confirmFullReset"
            text: qsTrId("tools.resetAll")
            onClicked: dialog.accept()
        }
    }
}
