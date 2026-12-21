pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import "../../components" as Components
import "../../theme"

ColumnLayout {
    id: root
    required property var settingsController
    readonly property var analysis: typeof appController !== "undefined" ? appController.ctAnalysisController ?? null : null
    readonly property var segmentation: typeof appController !== "undefined" ? appController.localSegmentationController ?? null : null
    readonly property bool aiEnabled: settingsController.values.services.aiEnabled
    // Organ segmentation and renal cyst analysis share one TotalSegmentator installation.
    readonly property var aiTools: [...new Set(["totalseg", ...(analysis?.taskCatalog ?? []).map(t => t.tool)])]
    spacing: 12

    component ToolRow: RowLayout {
        id: row
        required property string tool
        readonly property var info: root.analysis?.requirements(tool) ?? ({})
        readonly property string installation: {
            const dependencies = [root.analysis?.preparingPackage, root.aiEnabled]
            return root.analysis?.installationState(tool) ?? "unsupported"
        }
        readonly property var capabilities: {
            const tasks = (root.analysis?.taskCatalog ?? []).filter(t => t.tool === tool).map(t => qsTrId(t.titleId))
            if (tool === "totalseg") tasks.unshift(qsTrId("ai.organOutlines"))
            return tasks
        }
        readonly property bool preparing: root.analysis?.preparingPackage === tool
        readonly property bool ownsInstall: root.analysis?.installationTool === tool
        readonly property bool installing: ownsInstall && root.analysis.activeTool === tool
        Layout.fillWidth: true
        spacing: 10
        Layout.topMargin: 4
        ColumnLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: 4
            Text {
                objectName: "installPurpose_" + row.tool
                Layout.fillWidth: true
                text: row.info.purposeId ? qsTrId(row.info.purposeId) : ""
                font.pixelSize: 16
                font.weight: Font.DemiBold
                color: Theme.textPrimary
                wrapMode: Text.Wrap
            }
            Text {
                Layout.fillWidth: true
                objectName: "installCapabilities_" + row.tool
                text: row.capabilities.join(" · ")
                visible: !!text
                color: Theme.textSecondary
                font.pixelSize: 13
                font.weight: Font.Normal
                wrapMode: Text.Wrap
            }
            Components.AppProgressBar {
                id: progress
                objectName: "installProgress_" + row.tool
                Layout.fillWidth: true
                visible: row.preparing
                from: 0
                to: 100
                value: root.analysis?.downloadPercent ?? -1
                indeterminate: visible && root.analysis.downloadPercent < 0
                Accessible.name: root.analysis?.statusMessage ?? ""
            }
            Timer {
                id: preparationClock
                property string elapsed: ""
                running: progress.visible && progress.indeterminate
                interval: 1000
                repeat: true
                triggeredOnStart: true
                onTriggered: elapsed = root.analysis?.preparationElapsed() ?? ""
            }
            Text {
                objectName: "installStatus_" + row.tool
                Layout.fillWidth: true
                visible: !!text
                text: {
                    if (row.preparing && preparationClock.running && preparationClock.elapsed)
                        return root.analysis.statusMessage + " · " + qsTrId("ctAi.elapsed").replace("{time}", preparationClock.elapsed)
                    return row.preparing || (row.ownsInstall && (row.installation !== "ready" || root.analysis.statusMessage !== qsTrId("ctAi.installed")))
                        ? root.analysis.statusMessage : ""
                }
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: row.preparing ? Theme.primaryColor : Theme.textSecondary
                font.pixelSize: 12
            }
        }
        Components.HelpButton {
            objectName: "installRequirements_" + row.tool
            explanation: [row.info.name, (row.tool === "radiomics" ? qsTrId("analysis.platformRadiomics") : qsTrId("analysis.platformSeg")), row.info.device,
                qsTrId("ctAi.space").replace("{size}", String(row.info.min_free_gib ?? ""))].join("\n")
        }
        Components.AppButton {
            objectName: "ctAiInstall_" + row.tool
            text: qsTrId(row.installing ? "autoSeg.cancel" : row.preparing ? "ctAi.state.installing" : row.installation === "ready" ? "ctAi.installed"
                : row.installation === "unsupported" ? "ctAi.unsupported" : "ai.oneClickInstall")
            Accessible.name: (row.info.purposeId ? qsTrId(row.info.purposeId) + " · " : "") + text
            enabled: !!root.analysis && (row.installing || (!root.analysis.activeTool && !root.segmentation?.busy
                && row.installation === "available" && (row.tool === "radiomics" || root.aiEnabled)))
            onClicked: {
                if (row.installing) root.analysis.cancel()
                else root.analysis.install(row.tool)
            }
        }
    }

    SettingsSection {
        Layout.fillWidth: true
        settingsController: root.settingsController
        sectionKey: "services-ct-analysis"
        title: qsTrId("ai.models")
        description: qsTrId("ai.optIn")
        Components.AppCheckBox {
            objectName: "setting-services-aiEnabled"
            text: qsTrId("ai.enable")
            checked: root.aiEnabled
            onClicked: root.settingsController.setValue("services", "aiEnabled", checked)
        }
        Repeater {
            model: root.aiTools
            delegate: ToolRow {
                required property string modelData
                tool: modelData
            }
        }
    }
    SettingsSection {
        Layout.fillWidth: true
        settingsController: root.settingsController
        sectionKey: "services-radiomics"
        title: qsTrId("ctAi.radiomics")
        description: qsTrId("ai.radiomicsHelp")
        ToolRow { tool: "radiomics" }
    }
}
