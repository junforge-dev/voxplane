pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Window
import QtQuick.Controls.Basic as Basic
import QtQuick.Layouts
import "../components" as Components
import "../theme"

Basic.Dialog {
    id: dialog
    Components.DialogKeys {
        popup: dialog
        defaultButton: dialog.controller.scanning ? null : dialog.retryDefault ? retryButton : closeButton
        escapeButton: dialog.controller.importFinalizing ? backgroundButton : closeButton
    }
    objectName: "importTaskDialog"
    required property var controller
    property bool inlineControlsAvailable: false
    readonly property bool warning: controller.importError || controller.importWarning
    readonly property bool retryable: warning && !controller.importConflict && !controller.scanning
    readonly property bool retryDefault: retryable && controller.importError
    parent: Basic.Overlay.overlay
    anchors.centerIn: parent
    // A separate popup window stays above native VTK hosts as well as QML views.
    popupType: Basic.Popup.Window
    // Native popup geometry must not inherit changing text/layout size hints.
    implicitWidth: 460
    implicitHeight: 260
    width: Math.min(implicitWidth, parent ? parent.width - 32 : implicitWidth)
    height: Math.min(implicitHeight, parent ? parent.height - 32 : implicitHeight)
    modal: false
    // The OS supplies the window frame and the only caption close control.
    title: qsTrId("text.0611")
    focus: true
    padding: 16
    topPadding: 8
    bottomPadding: 8
    spacing: 0
    closePolicy: controller.scanning ? Basic.Popup.NoAutoClose : Basic.Popup.CloseOnEscape
    background: Rectangle {
        objectName: "importTaskSurface"
        color: Theme.panelBackgroundStrong
    }
    header: Item {
        implicitHeight: 72
        RowLayout {
            anchors.fill: parent
            anchors.margins: 16
            spacing: 12
            Rectangle {
                Layout.preferredWidth: 36
                Layout.preferredHeight: 36
                radius: 18
                color: dialog.warning ? Theme.warningSurface : Theme.infoSurface
                Components.AppIcon {
                    anchors.centerIn: parent
                    iconName: "folder"
                    iconSize: 22
                    iconColor: dialog.warning ? Theme.warningColor : Theme.infoColor
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: 4
                Text {
                    objectName: "importTaskTitle"
                    Layout.fillWidth: true
                    text: dialog.controller.importFinalizing ? qsTrId("text.0614")
                        : dialog.controller.scanning ? qsTrId("text.0612")
                        : dialog.controller.importWarning ? qsTrId("import.partial")
                        : dialog.controller.importError ? qsTrId("text.0613") : qsTrId("text.0614")
                    color: Theme.textPrimary
                    font.pixelSize: 17
                    font.weight: Font.DemiBold
                    elide: Text.ElideRight
                }
                Text {
                    objectName: "importTaskHint"
                    Layout.fillWidth: true
                    visible: !dialog.controller.importConflict
                    text: dialog.controller.scanning ? qsTrId("text.0615")
                        : dialog.controller.importWarning ? qsTrId("import.partialHint")
                        : dialog.controller.importError ? qsTrId("text.0616") : qsTrId("text.0617")
                    color: Theme.textMuted
                    font.pixelSize: 12
                    elide: Text.ElideRight
                }
            }
        }
    }
    onClosed: controller.closeImportTask()
    Connections {
        target: dialog.contentItem.Window.window
        function onClosing(event) {
            // Keep progress and its cancel action reachable while work is running.
            if (dialog.visible && dialog.controller.scanning && dialog.controller.importTaskOpen)
                event.accepted = false
        }
    }
    Connections {
        target: dialog.controller
        function onImportTaskChanged() {
            if (dialog.controller.importTaskOpen && !dialog.visible) dialog.open()
            else if (!dialog.controller.importTaskOpen && dialog.visible) dialog.close()
        }
    }

    contentItem: ColumnLayout {
        implicitWidth: 0
        implicitHeight: 0
        spacing: 12
        Basic.ScrollView {
            id: messageArea
            objectName: "importTaskMessageArea"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumWidth: 0
            Layout.minimumHeight: 40
            clip: true
            background: null
            contentWidth: availableWidth
            Basic.ScrollBar.horizontal.policy: Basic.ScrollBar.AlwaysOff
            Basic.ScrollBar.vertical: Components.AppScrollBar {}
            TextEdit {
                objectName: "importTaskMessage"
                width: messageArea.availableWidth
                rightPadding: messageArea.effectiveScrollBarWidth
                readOnly: true
                selectByMouse: true
                text: dialog.controller.statusMessage
                textFormat: TextEdit.PlainText
                color: Theme.textPrimary
                selectionColor: Theme.textSelectionBackground
                selectedTextColor: Theme.textSelectionForeground
                font.pixelSize: 13
                wrapMode: TextEdit.Wrap
            }
        }
        Components.AppProgressBar {
            objectName: "importTaskProgress"
            Layout.fillWidth: true
            Layout.preferredHeight: 4
            visible: dialog.controller.scanning
            indeterminate: dialog.controller.importProgress < 0
            value: Math.max(0, dialog.controller.importProgress)
        }
        Text {
            Layout.fillWidth: true
            visible: dialog.controller.scanning && !dialog.controller.importFinalizing
            text: qsTrId("text.0618")
            color: Theme.textMuted
            font.pixelSize: 12
            wrapMode: Text.Wrap
        }
    }
    component TaskButton: Components.AppButton {
        id: actionButton
        signal triggeredForTask()
        property int importAtPress: -1
        compact: true
        onPressed: importAtPress = dialog.visible ? dialog.controller.importActionRevision : -1
        onClicked: if (importAtPress === dialog.controller.importActionRevision) triggeredForTask()
        // A native popup can retain a mouse grab even after it has been dismissed.
        Connections {
            target: dialog
            function onAboutToHide() { actionButton.importAtPress = -1 }
        }
    }
    footer: Components.AppDialogFooter {
        separatorVisible: false
        leading: TaskButton {
            objectName: "importTaskChoose"
            text: qsTrId("text.0619")
            visible: dialog.retryable
            onTriggeredForTask: dialog.controller.openImportDialog()
        }
        TaskButton {
            id: backgroundButton
            objectName: "importTaskBackground"
            visible: dialog.controller.scanning && (dialog.inlineControlsAvailable || dialog.controller.importFinalizing)
            text: qsTrId("import.background")
            onTriggeredForTask: dialog.controller.closeImportTask()
        }
        TaskButton {
            id: closeButton
            objectName: "importTaskClose"
            enabled: !dialog.controller.importFinalizing
            minimumButtonWidth: 80
            text: dialog.controller.scanning ? qsTrId("text.0620") : qsTrId("common.ok")
            actionRole: !dialog.controller.scanning && !dialog.retryDefault ? "primary" : "neutral"
            onTriggeredForTask: {
                if (dialog.controller.scanning) dialog.controller.cancelImport()
                else dialog.close()
            }
        }
        TaskButton {
            id: retryButton
            objectName: "importTaskRetry"
            minimumButtonWidth: 80
            text: qsTrId("text.0009")
            actionRole: dialog.retryDefault ? "primary" : "neutral"
            visible: dialog.retryable
            onTriggeredForTask: dialog.controller.retryImport()
        }
    }
}
