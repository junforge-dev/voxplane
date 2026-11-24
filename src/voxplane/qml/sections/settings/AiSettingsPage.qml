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
            const dependencies = [root.analysis?.activeTool, root.aiEnabled]
            return root.analysis?.installationState(tool) ?? "unsupported"
        }
        readonly property bool ownsInstall: root.analysis?.installationTool === tool
        readonly property bool installing: ownsInstall && root.analysis.activeTool === tool
        Layout.fillWidth: true
        spacing: 8
        ColumnLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: 2
            Text {
                objectName: "installPurpose_" + row.tool
                Layout.fillWidth: true
                text: row.info.purposeId ? qsTrId(row.info.purposeId) : ""
                font.bold: true
                color: Theme.textPrimary
                wrapMode: Text.Wrap
            }
            Text {
                Layout.fillWidth: true
                text: row.info.name ?? ""
                color: Theme.textSecondary
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            Text {
                objectName: "installStatus_" + row.tool
                Layout.fillWidth: true
                visible: !!text
                text: row.ownsInstall && (row.installing || row.installation !== "ready" || root.analysis.statusMessage !== qsTrId("ctAi.installed"))
                    ? root.analysis.statusMessage : ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.textSecondary
                font.pixelSize: 12
            }
        }
        Components.HelpButton {
            objectName: "installRequirements_" + row.tool
            explanation: [row.info.platforms, row.info.device,
                qsTrId("ctAi.space").replace("{size}", String(row.info.min_free_gib ?? ""))].join("\n")
        }
        Components.AppButton {
            objectName: "ctAiInstall_" + row.tool
            text: qsTrId(row.installing ? "autoSeg.cancel" : row.installation === "ready" ? "ctAi.installed"
                : row.installation === "unsupported" ? "ctAi.unsupported" : "ai.oneClickInstall")
            Accessible.name: row.info.name + " · " + text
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
    Components.AppButton {
        id: advanced
        objectName: "autoSegAdvanced"
        compact: true
        checkable: true
        text: qsTrId("ai.totalConfig")
        Accessible.checkable: true
        Accessible.checked: checked
    }
    LocalSegmentationSettings {
        visible: advanced.checked
        settingsController: root.settingsController
        Layout.fillWidth: true
    }
}
