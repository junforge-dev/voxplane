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
    readonly property string tool: "nodules"
    property bool editUnavailable: false
    onAboutToShow: editUnavailable = false
    readonly property bool ownsMessage: {
        const dependency = [analysis?.statusMessage, analysis?.messageTool, analysis?.activeTool, voi?.phaseIndex, visible]
        return !!analysis && !!tab && analysis.ownsMessage(tab, tool)
    }
    readonly property var report: {
        const dependencies = [analysis?.revision, voi?.phaseIndex, tab?.activeViewport?.imageSource]
        return visible && analysis && tab ? analysis.resultFor(tab, tool) : ({})
    }
    readonly property var rows: report.candidates ?? []
    readonly property string installation: {
        const revision = analysis?.revision
        const active = analysis?.activeTool
        return visible && analysis ? analysis.installationState(tool) : ""
    }
    parent: Basic.Overlay.overlay
    x: ((parent?.width ?? width) - width) / 2
    y: ((parent?.height ?? height) - height) / 2
    width: Math.min(760, (parent?.width ?? 800) - 32)
    height: Math.min(620, (parent?.height ?? 660) - 32)
    title: qsTrId("ctAi." + tool)
    subtitle: {
        const dependency = [tab?.activeViewport?.imageSource, voi?.phaseIndex, visible]
        const title = visible && tab ? analysis?.sourceTitle(tab) ?? "" : ""
        return (title ? title + " · " : "") + "MONAI · Lung Nodule CT Detection"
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
        Info { text: qsTrId("ctAi.detectHelp") }
        Info {
            visible: dialog.installation !== "ready" && !!dialog.analysis
            readonly property var needs: dialog.analysis?.requirements(dialog.tool) ?? ({})
            text: (needs.platforms ?? "") + " · " + (needs.device ?? "") + " · "
                + qsTrId("ctAi.space").replace("{size}", String(needs.min_free_gib ?? ""))
        }
        Info {
            visible: !!dialog.report.completed
            text: qsTrId("ctAi.count") + " " + dialog.rows.length + " · " +
                (dialog.report.bundle_version ?? "") + " · " + (dialog.report.device ?? "")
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
                    text: "#" + (row.index + 1) + "   " + qsTrId("ctAi.score") + " "
                        + Number(row.modelData.score).toFixed(3) + "   LPS (mm)  "
                        + (row.modelData.center_lps_mm ?? []).map(v => Number(v).toFixed(1)).join(", ")
                }
                Components.AppComboBox {
                    readonly property var choices: ["pending", "accepted", "dismissed"]
                    model: choices.map(s => qsTrId("ctAi." + s))
                    currentIndex: choices.indexOf(row.modelData.review ?? "pending")
                    onActivated: i => dialog.analysis.review(dialog.tab, row.index, choices[i])
                }
                Components.AppButton {
                    objectName: "ctAiEditCandidate_" + row.index
                    text: qsTrId("ctAi.drawLesion")
                    onClicked: {
                        if (dialog.analysis.editCandidate(dialog.tab, row.index)) dialog.close()
                        else dialog.editUnavailable = true
                    }
                }
                Components.AppButton {
                    text: qsTrId("ctAi.locate")
                    onClicked: { dialog.analysis.locate(dialog.tab, row.index); dialog.close() }
                }
            }
        }
        Info {
            objectName: "ctAnalysisStatus"
            text: dialog.editUnavailable ? qsTrId("ctAi.waitForSlice")
                : dialog.ownsMessage ? dialog.analysis.statusMessage : dialog.analysis?.activeTool ? qsTrId("ctAi.otherJob") : ""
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
                visible: dialog.rows.length > 0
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
                    || (!dialog.analysis.activeTool && dialog.installation !== "unsupported"))
                onClicked: {
                    if (dialog.analysis.activeTool) dialog.analysis.cancel()
                    else dialog.analysis.analyze(dialog.tool, dialog.tab)
                }
            }
        }
    }
}
