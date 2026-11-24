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
    spacing: 12

    component ToolRow: RowLayout {
        id: toolRow
        required property string tool
        required property string title
        required property string details
        property bool requiresAI: true
        readonly property var needs: root.analysis?.requirements(tool) ?? ({})
        readonly property string installation: {
            const dependency = root.analysis?.activeTool
            return root.analysis?.installationState(tool) ?? "unsupported"
        }
        Layout.fillWidth: true
        ColumnLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: 3
            Text {
                Layout.fillWidth: true
                text: toolRow.title
                font.bold: true
                color: Theme.textPrimary
                wrapMode: Text.Wrap
            }
            Text {
                Layout.fillWidth: true
                text: toolRow.details
                color: Theme.textSecondary
                wrapMode: Text.Wrap
            }
            Text {
                Layout.fillWidth: true
                text: [toolRow.needs.platforms, toolRow.needs.device,
                    qsTrId("ctAi.space").replace("{size}", String(toolRow.needs.min_free_gib ?? "")),
                    qsTrId(toolRow.installation === "ready" ? "ctAi.installed" : toolRow.installation === "unsupported"
                        ? "ctAi.unsupported" : "ai.notInstalled")].join(" · ")
                color: Theme.textSecondary
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
        }
        Components.AppButton {
            objectName: "ctAiInstall_" + toolRow.tool
            text: qsTrId(root.analysis?.activeTool === toolRow.tool ? "autoSeg.cancel" : "ctAi.install")
            enabled: !!root.analysis && (root.analysis.activeTool === toolRow.tool
                || (!root.analysis.activeTool && !root.segmentation?.busy && toolRow.installation === "available"
                    && (!toolRow.requiresAI || root.aiEnabled)))
            onClicked: {
                if (root.analysis.activeTool === toolRow.tool) root.analysis.cancel()
                else root.analysis.install(toolRow.tool)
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
            model: root.analysis?.taskCatalog ?? []
            delegate: ToolRow {
                required property var modelData
                tool: modelData.tool
                title: qsTrId(modelData.titleId)
                details: qsTrId(modelData.descriptionId)
            }
        }
    }
    SettingsSection {
        Layout.fillWidth: true
        settingsController: root.settingsController
        sectionKey: "services-radiomics"
        title: qsTrId("ctAi.radiomics")
        ToolRow {
            requiresAI: false
            tool: "radiomics"
            title: "PyRadiomics"
            details: qsTrId("ai.radiomicsHelp")
        }
    }
    Text {
        Layout.fillWidth: true
        text: root.analysis?.statusMessage ?? ""
        visible: text.length > 0
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        color: Theme.textSecondary
    }
    LocalSegmentationSettings {
        settingsController: root.settingsController
        Layout.fillWidth: true
    }
}
