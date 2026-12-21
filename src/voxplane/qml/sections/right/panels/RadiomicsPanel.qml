pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as Basic
import QtQuick.Window
import "../../../components/ScrollFocus.js" as ScrollFocus
import "../../../components" as Components
import "../../../theme"

ColumnLayout {
    id: panel
    objectName: "ctRadiomicsPanel"
    required property var analysis
    required property var tab
    readonly property var voi: tab?.voiController ?? null
    readonly property var selection: voi?.selected ?? ({})
    readonly property bool playingPhases: !!tab?.playing && tab.playbackMode === "phase"
    readonly property bool volumetricMask: {
        const dependencies = [selection, tab?.analysisSourceRevision, analysis?.revision]
        return selection.kind === "segmentation" && !playingPhases && !!analysis && !!tab && analysis.canAnalyzeNow(tab)
            && analysis.hasVolumetricMask(tab)
    }
    readonly property var report: {
        const dependencies = [analysis?.revision, selection, voi?.phaseIndex, tab?.analysisSourceRevision]
        return analysis && tab ? analysis.resultFor(tab, "radiomics") : ({})
    }
    readonly property bool ownsJob: {
        const dependencies = [analysis?.revision, analysis?.messageTool, analysis?.activeTool, voi?.phaseIndex, selection, tab?.analysisSourceRevision]
        return !playingPhases && !!analysis && !!tab && analysis.ownsMessage(tab, "radiomics")
    }
    readonly property string activeTool: analysis?.activeTool ?? ""
    readonly property string installation: {
        const dependency = activeTool
        return analysis?.installationState("radiomics") ?? ""
    }
    readonly property string maskTarget: (selection.id ?? "") + "/" + (voi?.phaseIndex ?? -1)
    readonly property bool organSegmentationBusy: typeof appController !== "undefined" && !!appController.localSegmentationController?.busy
    signal backRequested()
    onMaskTargetChanged: confirm.checked = false
    Connections {
        target: panel.voi
        function onEditsChanged() { confirm.checked = false }
    }
    spacing: 6
    component Note: Text {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        color: Theme.textSecondary
        font.pixelSize: 12
    }
    Flickable {
        id: controls
        objectName: "radiomicsControls"
        Layout.fillWidth: true
        Layout.minimumHeight: 0
        Layout.preferredHeight: Math.min(contentHeight, availableHeight)
        readonly property real availableHeight: Math.max(0, panel.height - actions.implicitHeight - panel.spacing
            - (job.visible ? Math.max(job.implicitHeight, job.Layout.minimumHeight) + panel.spacing : 0)
            - (panel.report.completed ? Math.min(110, panel.height * 0.55) + panel.spacing : 0))
        clip: true
        contentHeight: controlsColumn.implicitHeight
        contentWidth: width
        interactive: contentHeight > height + 1
        boundsBehavior: Flickable.StopAtBounds
        Basic.ScrollBar.vertical: Components.AppScrollBar {}
        Connections {
            target: controls.Window.window
            function onActiveFocusItemChanged() {
                if (controls.interactive)
                    ScrollFocus.revealFocused(controls, controls.Window.window?.activeFocusItem)
            }
        }
        ColumnLayout {
            id: controlsColumn
            width: controls.width - (controls.interactive ? 9 : 0)
            spacing: panel.spacing
            RowLayout {
                Layout.fillWidth: true
                Note { text: qsTrId("ctAi.radiomics"); font.bold: true; font.pixelSize: 15; color: Theme.textPrimary }
                Components.AppButton {
                    objectName: "ctAiBackToMask"
                    compact: true
                    text: qsTrId("ctAi.backToMask")
                    onClicked: panel.backRequested()
                }
            }
            Components.AppButton {
                objectName: "ctAiReturnToLesion"
                Layout.fillWidth: true
                compact: true
                visible: {
                    const dep = [panel.selection, panel.tab?.analysisSourceRevision, panel.analysis?.revision]
                    return !!panel.tab && !!panel.analysis?.canReturnToLesion(panel.tab)
                }
                text: qsTrId("ctAi.returnLesion")
                onClicked: panel.analysis.returnToLesion(panel.tab)
            }
            Note {
                text: panel.selection.kind !== "segmentation" ? qsTrId("ctAi.selectMask")
                    : panel.voi.phaseIndex < 0 ? panel.selection.name
                    : panel.selection.name + " · " + qsTrId("autoSeg.phase").replace("{phase}", String(panel.voi.phaseIndex + 1))
                font.bold: true
            }
            Note {
                visible: panel.selection.kind === "segmentation" && !panel.volumetricMask
                text: qsTrId("ctAi.extendMask")
            }
            Components.AppCheckBox {
                id: confirm
                objectName: "ctAiConfirmMask"
                Layout.fillWidth: true
                enabled: panel.volumetricMask
                text: qsTrId("ctAi.confirm")
                Accessible.description: panel.selection.name ?? ""
            }
            Note {
                visible: panel.installation !== "ready"
                readonly property var needs: panel.analysis?.requirements("radiomics") ?? ({})
                text: (needs.platforms ?? "") + " · " + qsTrId("ctAi.space").replace("{size}", String(needs.min_free_gib ?? ""))
            }
            Note {
                visible: !!panel.report.completed
                text: panel.report.stale ? qsTrId("ctAi.stale") : qsTrId("ctAi.presetHelp")
                color: panel.report.stale ? Theme.warningColor : Theme.textSecondary
            }
            Components.AppProgressBar {
                Layout.fillWidth: true
                visible: !!panel.analysis?.activeTool && panel.ownsJob
                to: 100
                value: panel.analysis?.downloadPercent ?? -1
                indeterminate: visible && panel.analysis.downloadPercent < 0
            }
            Note {
                objectName: "ctAnalysisStatus"
                text: panel.organSegmentationBusy ? qsTrId("ai.busy") : panel.ownsJob ? panel.analysis.statusMessage
                    : panel.analysis?.activeTool ? qsTrId("ctAi.otherJob") : ""
                visible: text.length > 0
            }
            Note {
                objectName: "radiomicsCsvError"
                color: Theme.dangerColor
                text: {
                    const dependencies = [panel.report, panel.maskTarget, panel.analysis?.revision, panel.analysis?.statusMessage]
                    return panel.analysis?.csvError(panel.tab) ?? ""
                }
                visible: text.length > 0
            }
        }
    }
    RadiomicsTable {
        visible: !!panel.report.completed
        Layout.fillWidth: true
        Layout.fillHeight: true
        features: panel.report.features ?? []
    }
    Item { Layout.fillHeight: true; visible: !panel.report.completed }
    Components.AnalysisJobRow {
        id: job
        inPanel: true
        analysis: panel.analysis
        visible: !!analysis?.activeTool && !analysis.installationTool
        hasLocalCancel: panel.ownsJob && analysis?.activeTool === "radiomics"
    }
    RowLayout {
        id: actions
        Layout.fillWidth: true
        Components.AppButton {
            objectName: "ctAiAnalyze"
            hintText: job.hasLocalCancel ? job.title : ""
            Accessible.description: hintText
            Layout.fillWidth: true
            compact: true
            text: panel.ownsJob && panel.analysis?.activeTool ? qsTrId("autoSeg.cancel")
                : panel.installation === "unsupported" ? qsTrId("ctAi.unsupported")
                : qsTrId(panel.installation === "ready" ? "ctAi.run" : "ctAi.installRun")
            enabled: !!panel.analysis && (panel.analysis.activeTool
                ? panel.ownsJob && panel.analysis.activeTool === "radiomics"
                : !panel.organSegmentationBusy && confirm.enabled && confirm.checked && panel.installation !== "unsupported")
            onClicked: {
                if (panel.analysis.activeTool) panel.analysis.cancel()
                else panel.analysis.analyze("radiomics", panel.tab)
            }
        }
        Components.AppButton {
            objectName: "ctAiExportCsv"
            visible: !!panel.report.completed
            text: qsTrId("ctAi.export")
            enabled: !panel.report.stale
            compact: true
            onClicked: panel.analysis.exportResults(panel.tab)
        }
    }
}
