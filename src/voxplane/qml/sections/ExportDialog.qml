pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as Basic
import QtQuick.Layouts
import "../components" as Components
import "../components/ScrollFocus.js" as ScrollFocus
import "../theme"

Components.AppDialog {
    id: dialog
    defaultButton: controller?.outputDirectory ? cancelButton : exportButton
    escapeButton: controller ? cancelButton : null
    Components.DelayedActivity { id: feedback; active: dialog.visible && (dialog.controller?.busy ?? false) }
    objectName: "exportDialog"
    property var controller: null
    property var settingsController: null
    readonly property string selectedScope: controller?.exportScope ?? ""
    readonly property bool framePngOnly: selectedScope === "frame"
                                          && controller.exportScopes.includes("clip")
    readonly property bool dicomFormat: !framePngOnly && format.currentIndex === 0
    // The choice to include identifiers only covers this scope and format.
    onSelectedScopeChanged: if (visible) anonymous.checked = true
    onDicomFormatChanged: {
        if (!visible) return
        anonymous.checked = true
        controller?.setCtPerFrameRange(false)
        controller?.exportOptionsChanged()
    }
    signal manualRequested()
    parent: Basic.Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(620, parent ? parent.width - 32 : 620)
    height: Math.min(620, parent ? parent.height - 32 : 620)
    closeEnabled: !!controller && !controller.busy
    closeButtonName: "exportDialogClose"
    modal: true
    title: controller && controller.anonymousLocked ? qsTrId("text.0646") : qsTrId("text.0647")
    padding: 16
    onClosed: { preview.close(); if (controller) controller.closeDialog() }

    // A long source description can put the outcome below the visible
    // area. Wait for the layout to settle and preserve keyboard focus.
    Timer {
        id: revealOutcome
        interval: 32
        onTriggered: {
            if (!dialog.visible || dialog.controller?.busy || !outcome.visible) return
            const link = outputLink.visible && !dialog.controller?.isError
            ScrollFocus.reveal(exportScroll.contentItem, link ? outputLink : outcome)
        }
    }

    ExportFramePreview {
        id: preview
        controller: dialog.controller
        fileFormat: dialog.dicomFormat ? "dicom" : "png"
    }

    function openForSeries() {
        preview.close()
        exportScroll.contentItem.contentY = 0
        // A reused dialog can open before bindings from the previous selection refresh.
        format.currentIndex = controller.exportScope === "frame" && controller.exportScopes.includes("clip") ? 1 : 0
        anonymous.checked = true
        dialog.open()
    }

    contentItem: Basic.ScrollView {
        id: exportScroll
        clip: true
        contentWidth: availableWidth
        Basic.ScrollBar.horizontal.policy: Basic.ScrollBar.AlwaysOff
        Basic.ScrollBar.vertical: Components.AppScrollBar { id: exportBar }
        ColumnLayout {
            width: Math.max(0, exportScroll.availableWidth - exportBar.width - 4)
            spacing: 9
            Text {
                objectName: "exportSourceSummary"
                Layout.fillWidth: true
                text: dialog.controller?.sourceDescription ?? ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.textPrimary
                font.pixelSize: 13
            }
            Text {
                objectName: "exportSelectionCount"
                Layout.fillWidth: true
                text: dialog.controller?.exportScope === "" ? qsTrId("basic.waitForFrame")
                      : (dialog.controller?.selectionPosition ? dialog.controller.selectionPosition + " · " : "")
                      + I18n.format(qsTrId("export.selectionCount"), {frames: dialog.controller?.selectedFrameCount ?? 0,
                                                                     files: dialog.controller?.sourceFileCount ?? 0})
                color: Theme.textSecondary
                wrapMode: Text.Wrap
                font.pixelSize: 13
            }
            RowLayout {
                Layout.fillWidth: true
                visible: dialog.controller?.exportScope === "" || !!dialog.controller?.exportScopes?.includes("frame")
                enabled: dialog.controller && !dialog.controller.busy
                Components.AppButton {
                    objectName: "exportScopeSeries"
                    Layout.fillWidth: true
                    compact: true
                    text: qsTrId("basic.allImages")
                    actionRole: dialog.controller?.exportScope === "series" ? "primary" : "neutral"
                    onClicked: dialog.controller.selectExportScope("series")
                }
                Components.AppButton {
                    objectName: "exportScopeClip"
                    Layout.fillWidth: true
                    visible: dialog.controller?.exportScopes?.includes("clip") ?? false
                    compact: true
                    text: qsTrId("basic.thisClip")
                    actionRole: dialog.controller?.exportScope === "clip" ? "primary" : "neutral"
                    onClicked: dialog.controller.selectExportScope("clip")
                }
                Components.AppButton {
                    objectName: "exportScopeFrame"
                    visible: dialog.controller?.exportScopes?.includes("frame") ?? false
                    Layout.fillWidth: true
                    compact: true
                    text: dialog.controller?.exportScopes?.includes("clip")
                          ? qsTrId("basic.thisFramePng") : qsTrId("basic.thisImage")
                    actionRole: dialog.controller?.exportScope === "frame" ? "primary" : "neutral"
                    onClicked: {
                        if (dialog.controller.exportScopes.includes("clip")) format.currentIndex = 1
                        dialog.controller.selectExportScope("frame")
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Text { text: qsTrId("text.0650"); color: Theme.textPrimary; font.pixelSize: 13 }
                Components.AppComboBox {
                    id: format
                    objectName: "exportFormat"
                    Layout.fillWidth: true
                    model: ["DICOM (.dcm)", "PNG (.png)"]
                    enabled: dialog.controller && dialog.controller.sourceFileCount > 0
                             && !dialog.controller.busy && !dialog.framePngOnly
                }
            }
            Text {
                objectName: "exportClipHint"
                Layout.fillWidth: true
                visible: dialog.framePngOnly
                text: qsTrId("basic.clipForDicom")
                color: Theme.textSecondary
                wrapMode: Text.Wrap
                font.pixelSize: 13
            }
            Text {
                Layout.fillWidth: true
                objectName: "exportOutputCount"
                text: dialog.dicomFormat
                    ? I18n.format(qsTrId("export.dicomCount"), {files: dialog.controller?.sourceFileCount ?? 0,
                                                                 frames: dialog.controller?.sourceFrameCount ?? 0})
                      + (dialog.controller?.selectedFrameCount < dialog.controller?.sourceFrameCount
                         ? "\n" + qsTrId("mr.frameExportNotice") : "")
                    : I18n.format(qsTrId("export.pngCount"), {frames: dialog.controller?.selectedFrameCount ?? 0})
                color: Theme.textSecondary
                font.pixelSize: 13
                wrapMode: Text.Wrap
            }
            Components.AppCheckBox {
                objectName: "exportCtFrameRange"
                Layout.fillWidth: true
                visible: !dialog.dicomFormat && (dialog.controller?.ctRangeAvailable ?? false)
                enabled: visible && !dialog.controller.busy
                wrapLabel: true
                text: qsTrId("export.ctFrameRange")
                checked: dialog.controller?.ctPerFrameRange ?? false
                onToggled: {
                    anonymous.checked = true
                    dialog.controller?.setCtPerFrameRange(checked)
                }
            }
            Components.AppCheckBox {
                id: anonymous
                objectName: "exportAnonymous"
                text: dialog.dicomFormat ? qsTrId("export.anonymousTags") : qsTrId("export.anonymousPng")
                checked: true
                onToggled: dialog.controller?.exportOptionsChanged()
                enabled: dialog.controller && !dialog.controller.busy && !dialog.controller.anonymousLocked
            }
            Text {
                objectName: "exportPixelNotice"
                Layout.fillWidth: true
                text: dialog.controller?.pixelNotice || qsTrId("export.pixelNotice")
                wrapMode: Text.Wrap
                color: dialog.controller?.pixelNotice ? Theme.warningColor : Theme.textPrimary
                font.pixelSize: 13
            }
            Text {
                objectName: "exportTechnicalNotice"
                Layout.fillWidth: true
                visible: dialog.dicomFormat && anonymous.checked
                text: qsTrId("export.checkCodes")
                wrapMode: Text.Wrap
                color: Theme.textPrimary
                font.pixelSize: 13
            }
            RowLayout {
                Layout.fillWidth: true
                Components.AppButton {
                    objectName: "reviewExportFrames"
                    text: qsTrId("export.reviewFrames")
                    compact: true
                    enabled: !dialog.controller?.busy && dialog.controller?.sourceFileCount > 0
                    onClicked: preview.open()
                }
                Components.AppLinkButton {
                    objectName: "seriesExportManualLink"
                    Layout.fillWidth: true
                    text: qsTrId("text.0651")
                    enabled: !dialog.controller?.busy
                    tooltip: qsTrId("text.0652")
                    onClicked: {
                        dialog.close()
                        dialog.manualRequested()
                    }
                }
            }
            Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.dividerColor }
            Text { text: qsTrId("text.0653"); color: Theme.textPrimary; font.pixelSize: 13 }
            Text {
                objectName: "exportDestination"
                Layout.fillWidth: true
                text: dialog.settingsController ? dialog.settingsController.exportDirectory : ""
                textFormat: Text.PlainText
                color: Theme.textMuted
                font.pixelSize: 12
                wrapMode: Text.WrapAnywhere
            }
            Components.AppButton {
                text: qsTrId("text.0654")
                normalColor: "transparent"
                baseBorderWidth: 1
                baseBorderColor: Theme.controlBorder
                compact: true
                enabled: dialog.controller && !dialog.controller.busy
                onClicked: dialog.settingsController.chooseExportDirectory()
            }
            Components.AppProgressBar {
                objectName: "exportProgress"
                Layout.fillWidth: true
                visible: feedback.showing
                from: 0
                to: dialog.controller ? Math.max(1, dialog.controller.totalCount) : 1
                value: dialog.controller ? dialog.controller.completedCount : 0
                indeterminate: dialog.controller && dialog.controller.totalCount === 0
            }
            Text {
                id: outcome
                objectName: "exportMessage"
                Layout.fillWidth: true
                visible: text !== "" && (!dialog.controller?.busy || feedback.showing)
                text: dialog.controller ? dialog.controller.message : ""
                onTextChanged: if (outcome.text && !dialog.controller?.busy) revealOutcome.restart()
                textFormat: Text.PlainText
                color: dialog.controller?.isError ? Theme.dangerColor : Theme.textPrimary
                font.pixelSize: 13
                wrapMode: Text.Wrap
            }
            Components.AppLinkButton {
                id: outputLink
                objectName: "exportOutputDirectory"
                Layout.fillWidth: true
                visible: text !== ""
                text: dialog.controller ? dialog.controller.outputDirectory : ""
                tooltip: qsTrId("text.0655") + text
                onClicked: dialog.controller.openOutputDirectory()
            }

        }
    }
    // Switching formats and identity options also changes the default key.
    // Keep both actions under the same pointer throughout the export.
    component ExportAction: Components.AppButton {
        id: parentAction
        required property list<string> captions
        FontMetrics {
            id: metrics
            font.pixelSize: parentAction.fontPixelSize
            font.weight: parentAction.fontWeight
        }
        minimumButtonWidth: {
            let width = 0
            for (const caption of captions)
                width = Math.max(width, metrics.advanceWidth(caption))
            return Math.ceil(width) + leftPadding + rightPadding + 2
        }
    }
    footer: Components.AppDialogFooter {
        ExportAction {
            id: cancelButton
            objectName: "cancelExport"
            captions: [qsTrId("text.0539") + " (Esc)", qsTrId("text.0656") + " (Esc)",
                       qsTrId("text.0864") + " (Enter / Esc)"]
            text: dialog.controller && dialog.controller.busy ? qsTrId("text.0656")
                : dialog.controller?.outputDirectory ? qsTrId("text.0864") : qsTrId("text.0539")
            onClicked: {
                if (dialog.controller.busy) dialog.controller.cancelExport()
                else dialog.reject()
            }
        }
        ExportAction {
            id: exportButton
            objectName: "startExport"
            captions: [qsTrId("text.0657") + " (Enter)", qsTrId("export.again"),
                       qsTrId("export.originalDicom") + " (Enter)", qsTrId("export.namedPng") + " (Enter)"]
            text: !anonymous.checked
                  ? (dialog.dicomFormat ? qsTrId("export.originalDicom") : qsTrId("export.namedPng"))
                  : dialog.controller?.outputDirectory ? qsTrId("export.again") : qsTrId("text.0657")
            actionRole: "primary"
            enabled: dialog.controller && !dialog.controller.busy && dialog.controller.sourceFileCount > 0
            onClicked: dialog.controller.startExport(dialog.dicomFormat ? "dicom" : "png", anonymous.checked)
        }
    }
}
