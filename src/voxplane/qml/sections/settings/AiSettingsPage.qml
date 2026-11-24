pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import "../../components" as Components
import "../../theme"

ColumnLayout {
    id: root
    required property var settingsController
    readonly property var analysis: typeof appController !== "undefined" ? appController.ctAnalysisController ?? null : null
    spacing: 12
    LocalSegmentationSettings {
        settingsController: root.settingsController
        Layout.fillWidth: true
    }
    SettingsSection {
        Layout.fillWidth: true
        settingsController: root.settingsController
        sectionKey: "services-ct-analysis"
        title: qsTrId("ctAi.tools")
        description: qsTrId("ctAi.installHelp")
        Repeater {
            model: ["totalseg", "nodules", "radiomics"]
            delegate: RowLayout {
                id: row
                required property string modelData
                Layout.fillWidth: true
                readonly property string stateLabel: {
                    const dependency = root.analysis?.activeTool
                    return root.analysis?.installationState(modelData) ?? "unsupported"
                }
                Text {
                    Layout.fillWidth: true
                    color: Theme.textPrimary
                    readonly property var needs: root.analysis?.requirements(row.modelData) ?? ({})
                    text: (row.modelData === "totalseg" ? "TotalSegmentator" : qsTrId("ctAi." + row.modelData))
                        + "\n" + (needs.device ?? "") + " · "
                        + qsTrId("ctAi.space").replace("{size}", String(needs.min_free_gib ?? ""))
                    wrapMode: Text.Wrap
                }
                Components.AppButton {
                    objectName: "ctAiInstall_" + row.modelData
                    text: qsTrId(root.analysis?.activeTool === row.modelData ? "autoSeg.cancel"
                         : row.stateLabel === "ready" ? "ctAi.installed" : row.stateLabel === "unsupported"
                         ? "ctAi.unsupported" : "ctAi.install")
                    enabled: root.analysis?.activeTool === row.modelData || (!!root.analysis && !root.analysis.activeTool
                        && row.stateLabel === "available")
                    onClicked: { if (root.analysis.activeTool) root.analysis.cancel(); else root.analysis.install(row.modelData) }
                }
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
    }
}
