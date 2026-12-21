pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Window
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
        Flickable {
            id: scroll
            objectName: "previewScroll"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            clip: true
            interactive: actualSize.checked
            boundsBehavior: Flickable.StopAtBounds
            contentWidth: Math.max(width, previewImage.width)
            contentHeight: Math.max(height, previewImage.height)
            Basic.ScrollBar.vertical: Basic.ScrollBar {}
            Basic.ScrollBar.horizontal: Basic.ScrollBar {}
            Image {
                id: previewImage
                readonly property bool ready: status === Image.Ready
                objectName: "actualScreenshotPreview"
                source: root.preview?.source ?? ""
                // Inspect encoded pixels at physical display resolution, including Retina.
                width: actualSize.checked ? sourceSize.width / Screen.devicePixelRatio : scroll.width
                height: actualSize.checked ? sourceSize.height / Screen.devicePixelRatio : scroll.height
                x: Math.max(0, (scroll.width - width) / 2)
                y: Math.max(0, (scroll.height - height) / 2)
                fillMode: Image.PreserveAspectFit
                smooth: !actualSize.checked
                cache: false
                onSourceChanged: actualSize.checked = false
            }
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
                id: actualSize
                objectName: "previewActualSize"
                compact: true
                checkable: true
                enabled: previewImage.ready
                text: checked ? qsTrId("text.0963") : qsTrId("text.0964") + " 1∶1"
                onCheckedChanged: {
                    scroll.cancelFlick()
                    scroll.contentX = 0
                    scroll.contentY = 0
                }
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
