pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as Basic
import "../../../components" as Components
import "../../../theme"

Components.AppDialog {
    id: root
    required property var preview
    objectName: "screenshotPreviewDialog"
    parent: Basic.Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(1100, (parent?.width ?? 1132)-32)
    height: Math.min(850, (parent?.height ?? 882)-32)
    modal: true
    title: qsTrId("screenshot.preview")
    defaultButton: saveButton
    escapeButton: cancelButton
    Connections {
        target: root.preview ?? null
        function onChanged() {
            if (root.preview.ready && !root.visible)
                root.open()
            else if (!root.preview.ready && root.visible)
                root.close()
        }
    }
    onClosed: if (preview?.ready) preview.clear()
    contentItem: ColumnLayout {
        Components.PixelPreview {
            id: previewImage
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            imageName: "actualScreenshotPreview"
            scrollName: "previewScroll"
            source: root.preview?.source ?? ""
            actualSize: actualSizeButton.checked
            onSourceChanged: actualSizeButton.checked = false
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 12
            Text {
                text: root.preview?.dimensions ?? ""
                color: Theme.textPrimary
            }
            Text {
                objectName: "previewPrivacy"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                wrapMode: Text.Wrap
                text: root.preview?.anonymous ? qsTrId("screenshot.reviewHidden") : qsTrId("screenshot.reviewVisible")
                color: root.preview?.anonymous ? Theme.textSecondary : Theme.warningColor
            }
            Components.AppButton {
                id: actualSizeButton
                objectName: "previewActualSize"
                compact: true
                checkable: true
                enabled: previewImage.ready
                text: checked ? qsTrId("text.0963") : qsTrId("text.0964") + " 1∶1"
            }
        }
        Text {
            objectName: "previewPixelNotice"
            text: root.preview?.pixelNotice ?? ""
            visible: text.length > 0
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            color: Theme.warningColor
        }
        Text {
            objectName: "screenshotPreviewError"
            Layout.fillWidth: true
            text: root.preview?.error ?? ""
            textFormat: Text.PlainText
            visible: text.length > 0
            color: Theme.dangerColor
            wrapMode: Text.Wrap
        }
    }
    footer: Components.AppDialogFooter {
        Components.AppButton { id: cancelButton; text: qsTrId("text.0539"); onClicked: root.reject() }
        Components.AppButton {
            id: saveButton
            objectName: "saveScreenshotPreview"
            text: qsTrId("screenshot.save")
            enabled: !!root.preview?.ready && previewImage.ready
            onClicked: if (root.preview.save()) root.accept()
        }
    }
}
