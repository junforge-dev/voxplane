pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import "../../../components" as Components
import "../../../components/ScrollFocus.js" as ScrollFocus
import "../../../theme"
import "../../settings" as Settings
import "../components" as PanelComponents

ColumnLayout {
    id: root
    objectName: "exportPanel"
    property var exportController: null
    property Item exportItem: null
    property Item tabExportItem: null
    property var settingsController: null
    property var screenshotDraft: ({})
    Component.onCompleted: screenshotDraft = Object.assign({}, settingsController?.values?.screenshot ?? {})
    readonly property var report: exportController?.measurementReport ?? null
    readonly property var dicomResults: exportController?.dicomResults ?? null
    signal reportRequested(int scope)
    signal manualRequested()
    spacing: 10
    Text {
        objectName: "exportTargetIdentity"
        Layout.fillWidth: true
        text: root.exportController?.targetDescription ?? ""
        visible: text !== ""
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Theme.textSecondary
        font.pixelSize: 12
    }
    Components.DelayedActivity { id: imageFeedback; active: root.visible && (root.exportController?.busy ?? false) }
    Components.DelayedActivity { id: reportFeedback; active: root.visible && (root.report?.busy ?? false) }
    Components.DelayedActivity { id: resultFeedback; active: root.visible && (root.dicomResults?.busy ?? false) }
    // Reveal the outcome, including a failure with no output path, without
    // taking keyboard focus from the action that started the export.
    component RevealResult: Timer {
        required property Item targetItem
        interval: 32 // Wait for ColumnLayout and the parent clip to resize.
        onTriggered: {
            if (!targetItem.visible) return
            let view = targetItem.parent
            while (view && !(view instanceof Flickable)) view = view.parent
            if (view) ScrollFocus.reveal(view, targetItem)
        }
    }
    component ExportMessage: Text {
        id: feedback
        required property bool failed
        readonly property string errorText: failed ? text : ""
        Layout.fillWidth: true
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        font.pixelSize: 12
        color: failed ? Theme.dangerColor : Theme.textSecondary
        onErrorTextChanged: if (errorText) revealError.restart()
        RevealResult { id: revealError; targetItem: feedback }
    }
    component ExportPath: Components.AppLinkButton {
        id: resultLink
        Layout.fillWidth: true
        visible: text !== ""
        tooltip: (Qt.platform.os === "osx" ? qsTrId("text.1014") : qsTrId("text.1015")) + "\n" + text
        onTextChanged: if (resultLink.text) revealTimer.restart()
        RevealResult { id: revealTimer; targetItem: resultLink }
    }
    component ExportOption: Components.AppCheckBox {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        implicitHeight: Math.max(Theme.controlHeight, contentItem.implicitHeight + topPadding + bottomPadding)
        contentItem: Text {
            text: parent.text
            color: parent.enabled ? Theme.textSecondary : Theme.textDisabled
            font.pixelSize: Theme.bodyFontSize
            verticalAlignment: Text.AlignVCenter
            leftPadding: 26
            wrapMode: Text.Wrap
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Text {
            Layout.fillWidth: true
            text: qsTrId("text.0315")
            color: Theme.textPrimary
            font.pixelSize: 13
            font.weight: Font.DemiBold
        }
        PanelComponents.ToolActionButton {
            objectName: "exportManualLink"
            Layout.preferredWidth: 28
            Layout.preferredHeight: 28
            minimumButtonWidth: 28
            iconName: "manual"
            iconSize: 18
            label: qsTrId("text.0651")
            onClicked: root.manualRequested()
        }
    }
    ExportOption {
        id: anonymous
        objectName: "viewportExportAnonymous"
        text: qsTrId("export.hideIdentityScope")
        checked: root.screenshotDraft.anonymous ?? true
        onToggled: root.screenshotDraft = Object.assign({}, root.screenshotDraft, {anonymous: checked})
    }
    Text {
        Layout.fillWidth: true
        objectName: "capturePixelNotice"
        text: root.exportController?.pixelNotice ?? ""
        visible: text.length > 0
        color: Theme.warningColor
        wrapMode: Text.Wrap
        font.pixelSize: 12
    }
    Text {
        Layout.fillWidth: true
        objectName: "exportActualScope"
        text: I18n.format(qsTrId("export.imageScope"), {
            format: root.screenshotDraft.format === "jpeg" ? "JPEG" : "PNG",
            target: qsTrId(root.screenshotDraft.scope === "tab" ? "screenshot.tab" : "screenshot.viewport")
        }) + "\n" + qsTrId(anonymous.checked ? "export.maskedScope" : "export.identifiedScope")
        color: anonymous.checked ? Theme.textSecondary : Theme.warningColor
        wrapMode: Text.Wrap
        font.pixelSize: 12
    }
    Components.AppButton {
        id: screenshotOptionsToggle
        Layout.fillWidth: true
        text: qsTrId("screenshot.options")
        checkable: true
        compact: true
    }
    Components.ScreenshotOptions {
        visible: screenshotOptionsToggle.checked
        showAnonymous: false
        Layout.fillWidth: true
        options: root.screenshotDraft
        enabled: !root.exportController?.busy
        onEdited: options => root.screenshotDraft = options
    }
    Settings.ExportPresetPicker {
        Layout.fillWidth: true
        visible: screenshotOptionsToggle.checked && !!root.settingsController
        settingsController: root.settingsController
        kind: "screenshot"
        options: root.screenshotDraft
        onSelected: options => root.screenshotDraft = options
    }
    GridLayout {
        Layout.fillWidth: true
        columns: root.width < 310 ? 1 : 2
        columnSpacing: 6
        rowSpacing: 6
        Components.AppButton {
            objectName: "exportPng"
            Layout.fillWidth: true
            text: qsTrId("screenshot.export")
            actionRole: "primary"
            compact: true
            enabled: root.exportController?.canExportPng ?? false
            onClicked: root.exportController.previewScreenshot(root.exportItem, root.tabExportItem, root.screenshotDraft)
        }
        Components.AppButton {
            objectName: "exportDicom"
            Layout.fillWidth: true
            text: qsTrId("text.1013")
            normalColor: "transparent"
            baseBorderWidth: 1
            baseBorderColor: Theme.primaryButtonBorder
            textColor: Theme.iconActive
            compact: true
            enabled: !!root.exportController && !root.exportController.busy
            onClicked: root.exportController.exportDicom(anonymous.checked)
        }
    }
    Text {
        objectName: "pngUnavailableReason"
        Layout.fillWidth: true
        visible: !!root.exportController && !root.exportController.busy && !root.exportController.canExportPng
        text: qsTrId("export.waitForImage")
        wrapMode: Text.Wrap
        font.pixelSize: 12
        color: Theme.textMuted
    }
    Components.AppProgressBar {
        Layout.fillWidth: true
        visible: imageFeedback.showing
        value: root.exportController ? root.exportController.progress : 0
        indeterminate: value === 0
    }
    ExportMessage {
        objectName: "exportMessage"
        text: root.exportController ? root.exportController.message : ""
        visible: text !== "" && (!root.exportController?.busy || imageFeedback.showing)
        failed: root.exportController?.isError ?? false
    }
    ExportPath {
        objectName: "exportResultPath"
        text: root.exportController?.resultPath ?? ""
        onClicked: root.exportController.openResultLocation()
    }
    Components.AppButton {
        text: qsTrId("text.0656")
        visible: imageFeedback.showing
        onClicked: root.exportController.cancel()
    }
    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.borderDefault }
    Text { Layout.fillWidth: true; Layout.minimumWidth: 0; wrapMode: Text.Wrap; text: qsTrId("text.1016"); color: Theme.textPrimary; font.pixelSize: 13; font.weight: Font.DemiBold }
    Components.AppComboBox {
        id: reportScope
        objectName: "measurementReportScope"
        Layout.fillWidth: true
        Accessible.name: qsTrId("export.reportScope")
        model: [qsTrId("report.currentTab"), qsTrId("report.currentStudy"), qsTrId("report.allTabs")]
        enabled: !root.report?.busy
    }
    Text {
        objectName: "exportReportIdentity"
        Layout.fillWidth: true
        text: qsTrId(anonymous.checked ? "export.csvMasked" : "export.csvIdentified")
        color: anonymous.checked ? Theme.textSecondary : Theme.warningColor
        wrapMode: Text.Wrap
        font.pixelSize: 12
    }
    GridLayout {
        Layout.fillWidth: true
        columns: root.width < 310 ? 1 : 2
        columnSpacing: 6
        rowSpacing: 6
        Components.AppButton {
            objectName: "exportMeasurementCsv"
            text: qsTrId("text.1019")
            actionRole: "primary"
            compact: true
            Layout.fillWidth: true
            enabled: !!root.report && !root.report.busy
            onClicked: root.report.exportReport("csv", reportScope.currentIndex > 0, anonymous.checked, false, reportScope.currentIndex === 1)
        }
        Components.AppButton {
            objectName: "exportMeasurementPdf"
            text: qsTrId("text.1020")
            compact: true
            Layout.fillWidth: true
            baseBorderWidth: 1
            baseBorderColor: Theme.primaryButtonBorder
            enabled: !!root.report && !root.report.busy
            onClicked: root.reportRequested(reportScope.currentIndex)
        }
    }
    Components.AppProgressBar { Layout.fillWidth: true; visible: reportFeedback.showing; value: root.report?.progress ?? 0; indeterminate: value === 0 }
    Components.AppButton {
        text: qsTrId("text.0656")
        visible: reportFeedback.showing
        onClicked: root.report.cancel()
    }
    ExportMessage {
        objectName: "measurementReportMessage"
        text: root.report?.message ?? ""
        visible: text !== "" && (!root.report?.busy || reportFeedback.showing)
        failed: root.report?.isError ?? false
    }
    ExportPath {
        objectName: "measurementReportResultPath"
        text: root.report?.resultPath ?? ""
        onClicked: root.report.openResultLocation()
    }
    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.borderDefault }
    Text { Layout.fillWidth: true; Layout.minimumWidth: 0; wrapMode: Text.Wrap; text: qsTrId("results.title"); color: Theme.textPrimary; font.pixelSize: 13; font.weight: Font.DemiBold }
    Text {
        Layout.fillWidth: true
        text: qsTrId("results.identityNotice")
        color: Theme.textSecondary
        font.pixelSize: 12
        wrapMode: Text.Wrap
    }
    GridLayout {
        Layout.fillWidth: true
        columns: root.width < 310 ? 1 : 2
        columnSpacing: 6
        rowSpacing: 6
        Components.AppButton {
            objectName: "exportSegmentation"
            Layout.fillWidth: true
            text: qsTrId("results.seg")
            compact: true
            enabled: !!root.dicomResults && !root.dicomResults.busy
            onClicked: root.dicomResults.exportResults("seg")
        }
        Components.AppButton {
            objectName: "exportStructuredReport"
            Layout.fillWidth: true
            text: qsTrId("results.sr")
            compact: true
            enabled: !!root.dicomResults && !root.dicomResults.busy
            onClicked: root.dicomResults.exportResults("sr")
        }
    }

    Components.AppButton {
        objectName: "exportNrrdExchange"
        Layout.fillWidth: true
        text: qsTrId("nrrd.export")
        enabled: !!root.dicomResults && !root.dicomResults.busy
        onClicked: root.dicomResults.exportNrrd()
    }

    Components.AppProgressBar { Layout.fillWidth: true; visible: resultFeedback.showing; indeterminate: true }
    ExportMessage {
        objectName: "dicomResultsMessage"
        text: root.dicomResults?.operation === "export" ? root.dicomResults.message : ""
        visible: text !== "" && (!root.dicomResults?.busy || resultFeedback.showing)
        failed: root.dicomResults?.isError ?? false
    }
    Components.AppButton {
        text: qsTrId("text.0656")
        visible: resultFeedback.showing
        onClicked: root.dicomResults.cancel()
    }
    ExportPath {
        objectName: "dicomResultsPath"
        text: root.dicomResults?.resultPath ?? ""
        onClicked: root.dicomResults.openResultLocation()
    }
}
