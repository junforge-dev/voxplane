pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as Basic
import "../../components" as Components
import "../../theme"

Components.AppDialog {
    id: dialog
    property string identifier: ""
    property string impact: ""
    signal confirmed(string identifier)
    function request(id, summary) {
        identifier = id
        impact = summary
        open()
    }
    objectName: "deletePresetDialog"
    parent: Basic.Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(480, (parent?.width ?? 512) - 32)
    title: qsTrId("settings.deletePreset")
    defaultButton: cancel
    escapeButton: cancel
    onOpened: cancel.forceActiveFocus(Qt.TabFocusReason)
    contentItem: Text {
        objectName: "deletePresetImpact"
        text: dialog.impact
        textFormat: Text.PlainText
        color: Theme.textSecondary
        font.pixelSize: 13
        wrapMode: Text.Wrap
    }
    footer: Components.AppDialogFooter {
        Components.AppButton {
            id: cancel
            objectName: "cancelDeletePreset"
            text: qsTrId("text.0539")
            onClicked: dialog.reject()
        }
        Components.AppButton {
            objectName: "confirmDeletePreset"
            text: qsTrId("text.0761")
            actionRole: "danger"
            onClicked: {
                dialog.accept()
                dialog.confirmed(dialog.identifier)
            }
        }
    }
}
