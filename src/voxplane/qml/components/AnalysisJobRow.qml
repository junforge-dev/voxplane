pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import "../theme"

RowLayout {
    id: row
    required property var analysis
    property var organ: null
    property bool inPanel: false
    property bool hasLocalCancel: false
    readonly property bool organJob: organ?.runningSegmentation ?? false
    readonly property string title: {
        if (organJob)
            return qsTrId("autoSeg.title") + " · " + organ.activeSourceTitle
        const tool = analysis?.activeTool
        if (!tool || analysis.installationTool) return ""
        return qsTrId(tool === "radiomics" ? "ctAi.radiomics" : "ai.task." + tool)
            + " · " + analysis.activeSourceTitle
    }
    Layout.fillWidth: true
    Layout.minimumHeight: cancel.implicitHeight
    Text {
        id: sourceLabel
        objectName: row.inPanel ? "panelAnalysisJob" : "globalAnalysisJob"
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        text: row.title
        textFormat: Text.PlainText
        elide: Text.ElideMiddle
        color: Theme.textPrimary
        font.pixelSize: 12
        Accessible.role: Accessible.StaticText
        Accessible.name: text
        HoverHandler { id: hover }
        AppToolTip {
            requested: hover.hovered && sourceLabel.truncated
            text: row.title
        }
    }
    AppButton {
        id: cancel
        objectName: row.inPanel ? "cancelPanelAnalysis" : "cancelGlobalAnalysis"
        visible: !row.hasLocalCancel
        text: qsTrId("autoSeg.cancel")
        hintText: row.title
        Accessible.description: row.title
        compact: true
        onClicked: row.organJob ? row.organ.cancel() : row.analysis?.cancel()
    }
}
