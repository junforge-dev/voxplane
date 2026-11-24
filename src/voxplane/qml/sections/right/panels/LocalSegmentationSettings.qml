pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import "../../../components" as Components
import "../../../theme"

ColumnLayout {
    id: root
    required property var controller
    readonly property bool ctBusy: typeof appController !== "undefined" && !!appController.ctAnalysisController?.activeTool
    signal manualRequested()
    required property var settingsController
    Text {
        objectName: "autoSegEnvironmentStatus"
        Layout.fillWidth: true
        text: root.controller?.environmentMessage ?? qsTrId("autoSeg.idle")
        textFormat: Text.PlainText
        color: root.controller?.environmentState === "error" ? Theme.dangerColor : Theme.textPrimary
        wrapMode: Text.Wrap
        font.pixelSize: 13
    }
    Text {
        Layout.fillWidth: true
        visible: !!root.controller?.environment.version
        text: "TotalSegmentator " + (root.controller?.environment.version ?? "")
            + " · " + qsTrId(root.controller?.ready ? "autoSeg.modelReady" : "autoSeg.missingModel")
        color: Theme.textSecondary
        wrapMode: Text.Wrap
        font.pixelSize: 12
    }
    Text {
        Layout.fillWidth: true
        visible: text.length > 0
        text: root.controller?.compatibilityMessage ?? ""
        color: Theme.textMuted
        wrapMode: Text.Wrap
        font.pixelSize: 12
    }
    RowLayout {
        Layout.fillWidth: true
        Text { text: qsTrId("autoSeg.device"); color: Theme.textSecondary; font.pixelSize: 12 }
        Components.AppComboBox {
            objectName: "autoSegDevice"
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Accessible.name: qsTrId("autoSeg.device")
            readonly property var keys: root.controller?.devices ?? ["auto"]
            readonly property var available: root.controller?.environment.devices ?? []
            readonly property string selectedDevice: root.settingsController?.values.services.segmentationDevice ?? "auto"
            function syncSelection() { currentIndex = keys.indexOf(selectedDevice) }
            function deviceName(key) { return key === "gpu" ? "CUDA" : key.toUpperCase() }
            model: keys.map(k => k === "auto"
                ? qsTrId("autoSeg.auto") + (available.length ? " (" + deviceName(available[0]) + ")" : "")
                : deviceName(k) + (available.includes(k) ? "" : " · " + qsTrId(root.controller?.environment.version ? "autoSeg.unavailable" : "autoSeg.unchecked")))
            // ComboBox resets its index when a probe replaces the model. Reapply
            // the saved choice after that reset, without writing a new setting.
            onModelChanged: Qt.callLater(syncSelection)
            onSelectedDeviceChanged: syncSelection()
            Component.onCompleted: syncSelection()
            enabled: !!root.controller?.aiEnabled && !root.controller.busy && !root.ctBusy
            onActivated: index => root.settingsController.setValue("services", "segmentationDevice", keys[index])
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Components.AppButton {
            objectName: "autoSegDetect"
            Layout.fillWidth: true
            text: qsTrId("autoSeg.detect")
            enabled: !!root.controller?.aiEnabled && !root.controller.busy && !root.ctBusy
            onClicked: root.controller.checkEnvironment()
            Components.AppToolTip { requested: parent.hovered; text: qsTrId("autoSeg.detectHelp") }
        }
        Components.AppButton {
            objectName: "autoSegConfigurationHelp"
            iconName: "manual"
            compact: true
            Accessible.name: qsTrId("autoSeg.help")
            onClicked: root.manualRequested()
            Components.AppToolTip { requested: parent.hovered; text: qsTrId("autoSeg.help") }
        }
    }
    ColumnLayout {
        Layout.fillWidth: true
        Components.AppButton {
            objectName: "autoSegChoosePython"
            Layout.fillWidth: true
            text: qsTrId("autoSeg.python")
            enabled: !!root.controller?.aiEnabled && !root.controller.busy && !root.ctBusy
            onClicked: root.controller.choosePython()
            Components.AppToolTip {
                requested: parent.hovered
                text: qsTrId("autoSeg.pythonHint") + (root.controller?.pythonPath ? "\n" + root.controller.pythonPath : "")
            }
        }
        Components.AppButton {
            objectName: "autoSegChooseWeights"
            Layout.fillWidth: true
            text: qsTrId("autoSeg.weights")
            enabled: !!root.controller?.aiEnabled && !root.controller.busy && !root.ctBusy
            onClicked: root.controller.chooseWeights()
            Components.AppToolTip { requested: parent.hovered; text: qsTrId("autoSeg.weightsHint") + "\n" + (root.controller?.weightsPath ?? "") }
        }
        Components.AppButton {
            Layout.fillWidth: true
            text: qsTrId("autoSeg.resetEnvironment")
            enabled: !!root.controller?.aiEnabled && !root.controller.busy && !root.ctBusy
            onClicked: root.controller.resetEnvironment()
        }
    }
}
