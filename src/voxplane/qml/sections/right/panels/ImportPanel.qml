pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import "../../../components" as Components
import "../../../theme"

ColumnLayout {
    id: panel
    Components.DelayedActivity { id: feedback; active: panel.visible && (panel.controller?.busy ?? false) }
    objectName: "associatedImportPanel"
    property var controller: null
    property var regionController: null
    property var toolController: null
    spacing: 10
    Components.PanelHeading {
        objectName: "ImportPanelHeading"
        title: qsTrId("seg.importTitle")
        explanation: qsTrId("seg.importHelp")
    }

    Components.AppButton {
        objectName: "importSegmentation"
        Layout.fillWidth: true
        text: panel.controller?.importMode === "mpr" ? qsTrId("seg.importInMpr") : qsTrId("seg.import")
        actionRole: "primary"
        enabled: !!panel.controller && !panel.controller.busy && panel.controller.importMode !== "unavailable"
        onClicked: panel.controller.importSegmentation()
    }
    Components.AppProgressBar {
        Layout.fillWidth: true
        visible: feedback.showing
        indeterminate: true
    }
    Text {
        objectName: "segmentationImportMessage"
        Layout.fillWidth: true
        text: panel.controller?.operation === "import" ? panel.controller.message : ""
        textFormat: Text.PlainText
        visible: text !== "" && (!panel.controller?.busy || feedback.showing)
        color: panel.controller?.isError ? Theme.dangerColor : Theme.textSecondary
        font.pixelSize: 12
        wrapMode: Text.Wrap
    }
    Components.AppButton {
        visible: feedback.showing
        objectName: "cancelAssociatedImport"
        text: panel.controller?.operation === "import" ? qsTrId("seg.cancelImport") : qsTrId("text.0656")
        onClicked: panel.controller.cancel()
    }
    Components.AppButton {
        objectName: "manageImportedSegments"
        Layout.fillWidth: true
        text: qsTrId("seg.manage")
        visible: (panel.regionController?.items.length ?? 0) > 0
        onClicked: {
            if (panel.toolController?.manageImportedSegments)
                panel.toolController.manageImportedSegments()
            else panel.toolController?.activateTool("segmentation")
        }
    }

}
