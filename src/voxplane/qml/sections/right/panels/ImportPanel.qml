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
    property var viewportController: null
    readonly property var document: viewportController?.reviewDocument ?? null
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
    ColumnLayout {
        Layout.fillWidth: true
        visible: !!panel.document
        spacing: 8
        Components.PanelHeading {
            title: qsTrId("review.title")
            explanation: qsTrId("review.guide")
        }
        Components.AppButton {
            objectName: "importDocument"
            Accessible.role: Accessible.Button
            Accessible.name: text
            Layout.fillWidth: true
            text: qsTrId("review.open")
            enabled: !!panel.controller && !panel.controller.busy && panel.viewportController?.loadState === "ready"
            onClicked: panel.controller.importDocument()
        }
        Text {
            objectName: "documentPosition"
            Accessible.role: Accessible.StaticText
            Accessible.name: text
            Layout.fillWidth: true
            visible: (panel.document?.count ?? 0) > 0
            text: visible ? qsTrId("review.entry").arg(panel.document.kind).arg(panel.document.position)
                .arg(panel.document.count).arg(panel.document.sliceNumber) : ""
            color: Theme.textPrimary
            font.pixelSize: 13
            font.weight: Font.DemiBold
            wrapMode: Text.Wrap
        }
        RowLayout {
            Layout.fillWidth: true
            visible: (panel.document?.count ?? 0) > 1
            Components.AppButton {
                objectName: "documentPrevious"
                Accessible.role: Accessible.Button
                Accessible.name: text
                Layout.fillWidth: true
                compact: true
                text: qsTrId("review.previous")
                enabled: panel.document?.position > 1
                onClicked: panel.document.step(-1)
            }
            Components.AppButton {
                objectName: "documentNext"
                Accessible.role: Accessible.Button
                Accessible.name: text
                Layout.fillWidth: true
                compact: true
                text: qsTrId("review.next")
                enabled: !!panel.document && panel.document.position < panel.document.count
                onClicked: panel.document.step(1)
            }
        }
        Components.AppButton {
            objectName: "documentLocate"
            Accessible.role: Accessible.Button
            Accessible.name: text
            Layout.fillWidth: true
            visible: (panel.document?.count ?? 0) > 0 && !panel.document.onSource
            text: qsTrId("review.locate")
            onClicked: panel.document.locate()
        }
        Text {
            objectName: "documentLabel"
            Accessible.role: Accessible.StaticText
            Accessible.name: text
            Layout.fillWidth: true
            text: panel.document?.label ?? ""
            textFormat: Text.PlainText
            visible: !!text
            color: Theme.textPrimary
            font.pixelSize: 13
            wrapMode: Text.Wrap
        }
        Components.AppButton {
            objectName: "documentClear"
            Accessible.role: Accessible.Button
            Accessible.name: text
            Layout.fillWidth: true
            visible: (panel.document?.count ?? 0) > 0
            text: qsTrId("review.clear")
            onClicked: panel.document.clear()
        }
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
