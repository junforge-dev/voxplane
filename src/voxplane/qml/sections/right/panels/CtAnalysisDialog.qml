pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as Basic
import QtQuick.Layouts
import "../../../components" as Components
import "../../../theme"

Components.AppDialog {
    id: dialog
    objectName: "ctAnalysisDialog"
    required property var analysis
    required property var tab
    required property var voi
    property string tool: "nodules"
    readonly property bool ownsMessage: {
        const dependency = [analysis?.statusMessage, analysis?.messageTool, analysis?.activeTool, voi?.phaseIndex, visible]
        return !!analysis && !!tab && analysis.ownsMessage(tab, tool)
    }
    readonly property bool detecting: tool === "nodules"
    readonly property var selection: voi?.selected ?? ({})
    readonly property var report: {
        const dependencies = [analysis?.revision, selection, voi?.phaseIndex, tab?.activeViewport?.imageSource]
        return visible && analysis && tab ? analysis.resultFor(tab, tool) : ({})
    }
    readonly property var rows: detecting ? report.candidates ?? [] : report.features ?? []
    readonly property string installation: {
        const revision = analysis?.revision
        const active = analysis?.activeTool
        return visible && analysis ? analysis.installationState(tool) : ""
    }
    readonly property string maskTarget: (selection.id ?? "") + "/" + (voi?.phaseIndex ?? -1)
    onMaskTargetChanged: confirmMask.checked = false
    Connections {
        target: dialog.voi
        ignoreUnknownSignals: true
        function onEditsChanged() { confirmMask.checked = false }
    }
    onOpened: confirmMask.checked = false
    parent: Basic.Overlay.overlay
    x: ((parent?.width ?? width) - width) / 2
    y: ((parent?.height ?? height) - height) / 2
    width: Math.min(760, (parent?.width ?? 800) - 32)
    height: Math.min(620, (parent?.height ?? 660) - 32)
    title: qsTrId("ctAi." + tool)
    subtitle: {
        const dependency = [tab?.activeViewport?.imageSource, voi?.phaseIndex, visible]
        const title = visible && tab ? analysis?.sourceTitle(tab) ?? "" : ""
        return (title ? title + " · " : "") + (detecting ? "MONAI · Lung Nodule CT Detection" : "PyRadiomics · CT / HU")
    }
    component Info: Text {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        color: Theme.textSecondary
        font.pixelSize: 13
    }
    contentItem: ColumnLayout {
        spacing: 10
        Info { text: qsTrId(dialog.detecting ? "ctAi.detectHelp" : "ctAi.maskHelp") }
        Info {
            visible: dialog.installation !== "ready" && !!dialog.analysis
            readonly property var needs: dialog.analysis?.requirements(dialog.tool) ?? ({})
            text: (needs.platforms ?? "") + " · " + (needs.device ?? "") + " · "
                + qsTrId("ctAi.space").replace("{size}", String(needs.min_free_gib ?? ""))
        }
        Components.AppCheckBox {
            id: confirmMask
            objectName: "ctAiConfirmMask"
            visible: !dialog.detecting
            enabled: dialog.selection.kind === "segmentation"
            text: enabled ? qsTrId("ctAi.confirm") + " · " + dialog.selection.name : qsTrId("ctAi.selectMask")
        }
        Info {
            visible: text.length > 0
            text: dialog.report.stale ? qsTrId("ctAi.stale")
                : dialog.report.completed ? new Date(dialog.report.completed).toLocaleString(Qt.locale(), Locale.ShortFormat) + " · " +
                    (dialog.detecting ? (dialog.report.model ?? "") + " " + (dialog.report.bundle_version ?? "") + " · " + (dialog.report.device ?? "")
                     : (dialog.report.version ?? "") + " · " + (dialog.report.maskName ?? "")) : ""
        }
        Info {
            visible: !!dialog.report.completed && dialog.detecting
            text: qsTrId("ctAi.count") + " " + dialog.rows.length
        }
        Info {
            visible: !dialog.detecting && !!dialog.report.completed
            text: (dialog.report.preset ?? "") + " · " + qsTrId("ctAi.presetHelp")
        }
        ListView {
            id: list
            objectName: "ctAnalysisRows"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            spacing: 4
            model: dialog.rows
            Basic.ScrollBar.vertical: Basic.ScrollBar {}
            delegate: RowLayout {
                id: row
                required property var modelData
                required property int index
                width: list.width - 14
                Info {
                    text: dialog.detecting ? "#" + (row.index + 1) + "   " + qsTrId("ctAi.score") + " "
                        + Number(row.modelData.score).toFixed(3) + "   LPS (mm)  "
                        + (row.modelData.center_lps_mm ?? []).map(v => Number(v).toFixed(1)).join(", ")
                        : qsTrId("ctAi.feature." + (row.modelData.name ?? "").split("_").pop())
                }
                Text {
                    visible: !dialog.detecting && list.width >= 550
                    Layout.preferredWidth: list.width * 0.39
                    text: dialog.detecting ? "" : row.modelData.name
                    textFormat: Text.PlainText
                    font.pixelSize: 11
                    color: Theme.textMuted
                    elide: Text.ElideRight
                }
                Text {
                    visible: !dialog.detecting
                    Layout.preferredWidth: dialog.detecting ? 0 : 118
                    horizontalAlignment: Text.AlignRight
                    color: Theme.textPrimary
                    text: dialog.detecting ? "" : Number(row.modelData.value).toLocaleString(Qt.locale(), "g", 7)
                        + (row.modelData.unit === "1" ? "" : "  " + (row.modelData.unit ?? ""))
                }
                Components.AppComboBox {
                    visible: dialog.detecting
                    readonly property var choices: ["pending", "accepted", "dismissed"]
                    model: choices.map(s => qsTrId("ctAi." + s))
                    currentIndex: choices.indexOf(row.modelData.review ?? "pending")
                    onActivated: i => dialog.analysis.review(dialog.tab, row.index, choices[i])
                }
                Components.AppButton {
                    visible: dialog.detecting
                    text: qsTrId("ctAi.locate")
                    onClicked: { dialog.analysis.locate(dialog.tab, row.index); dialog.close() }
                }
            }
        }
        Info {
            objectName: "ctAnalysisStatus"
            text: dialog.ownsMessage ? dialog.analysis.statusMessage : dialog.analysis?.activeTool ? qsTrId("ctAi.otherJob") : ""
            visible: text.length > 0
        }
        Basic.ProgressBar {
            visible: !!dialog.analysis?.activeTool
            Layout.fillWidth: true
            indeterminate: visible
        }
        RowLayout {
            Layout.fillWidth: true
            Components.AppButton {
                text: qsTrId("ctAi.export")
                visible: !dialog.detecting && dialog.rows.length > 0
                enabled: !dialog.report.stale
                onClicked: dialog.analysis.exportResults(dialog.tab)
            }
            Components.AppButton {
                visible: dialog.detecting && dialog.rows.length > 0
                text: qsTrId("ctAi.hideBox")
                onClicked: dialog.analysis.hideBox(dialog.tab)
            }
            Item { Layout.fillWidth: true }
            Components.AppButton {
                id: run
                objectName: "ctAiAnalyze"
                text: dialog.analysis?.activeTool && dialog.ownsMessage ? qsTrId("autoSeg.cancel")
                    : dialog.installation === "unsupported" ? qsTrId("ctAi.unsupported")
                    : qsTrId(dialog.installation === "ready" ? "ctAi.run" : "ctAi.installRun")
                enabled: !!dialog.analysis && ((dialog.analysis.activeTool === dialog.tool && dialog.ownsMessage)
                    || (!dialog.analysis.activeTool && dialog.installation !== "unsupported"
                        && (dialog.detecting || confirmMask.checked)))
                onClicked: {
                    if (dialog.analysis.activeTool) dialog.analysis.cancel()
                    else dialog.analysis.analyze(dialog.tool, dialog.tab)
                }
            }
        }
    }
}
