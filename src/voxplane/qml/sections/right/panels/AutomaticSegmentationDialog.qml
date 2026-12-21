pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as Basic
import QtQuick.Layouts
import "../../../components" as Components
import "../../../theme"

Components.AppDialog {
    id: dialog
    defaultButton: controller?.busy ? null : startButton
    escapeButton: controller?.busy ? startButton : null
    Components.DelayedActivity { id: feedback; active: dialog.visible && (dialog.controller?.busy ?? false) }
    objectName: "automaticSegmentationDialog"
    property var controller: null
    readonly property var analysis: typeof appController !== "undefined" ? appController.ctAnalysisController ?? null : null
    readonly property string installation: {
        const dependencies = [analysis?.preparingPackage, controller?.aiEnabled]
        return analysis?.installationState("totalseg") ?? "unsupported"
    }
    readonly property bool installing: analysis?.activeTool === "totalseg" && analysis.installationTool === "totalseg"
    property var settingsController: null
    signal manualRequested()
    parent: Basic.Overlay.overlay
    width: Math.min(620, (parent?.width ?? 660) - 32)
    height: Math.min(720, (parent?.height ?? 760) - 32)
    x: ((parent?.width ?? width) - width) / 2
    y: ((parent?.height ?? height) - height) / 2
    title: qsTrId("autoSeg.title")
    titleIcon: "auto-segmentation"
    subtitle: (controller?.targetTitle ?? "") + " · " + qsTrId("autoSeg.fast")
    readonly property var filteredOrgans: (controller?.organs ?? []).filter(
        o => (o.name + " " + o.id).toLowerCase().includes(search.text.toLowerCase()))
    onFilteredOrgansChanged: syncOrgans()
    Component.onCompleted: syncOrgans()
    function syncOrgans() {
        // Selection/status notifications must update existing delegates so a
        // click or Space does not discard the scroll position or active focus.
        const rows = filteredOrgans
        let sameOrder = organModel.count === rows.length
        for (let i = 0; sameOrder && i < rows.length; ++i)
            sameOrder = organModel.get(i).organId === rows[i].id
        if (!sameOrder) {
            organModel.clear()
            for (const row of rows)
                organModel.append({organId: row.id, label: row.name, isSelected: row.selected})
        } else {
            for (let i = 0; i < rows.length; ++i) {
                organModel.setProperty(i, "label", rows[i].name)
                organModel.setProperty(i, "isSelected", rows[i].selected)
            }
        }
    }
    ListModel { id: organModel }
    onOpened: { if (controller && controller.hasTarget && !controller.ready && !controller.busy) controller.checkEnvironment() }
    onClosed: { details.close(); configuration.close() }
    Connections {
        target: dialog.controller
        function onChanged() {
            // "done" means validated masks have been imported into the target.
            if (dialog.visible && dialog.controller.state === "done")
                dialog.accept()
        }
    }
    contentItem: ColumnLayout {
        spacing: 10
        RowLayout {
            Layout.fillWidth: true
            Components.AppTextField {
                id: search
                objectName: "automaticSegmentationSearch"
                Layout.fillWidth: true
                placeholderText: qsTrId("autoSeg.search")
                enabled: !(dialog.controller?.busy ?? false)
            }
            Components.AppButton {
                text: qsTrId("autoSeg.all")
                compact: true
                enabled: !(dialog.controller?.busy ?? false)
                onClicked: dialog.controller?.selectAll(true)
            }
            Components.AppButton {
                text: qsTrId("autoSeg.none")
                compact: true
                enabled: !(dialog.controller?.busy ?? false)
                onClicked: dialog.controller?.selectAll(false)
            }
        }
        ListView {
            id: organs
            objectName: "automaticSegmentationOrgans"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 100
            clip: true
            model: organModel
            Basic.ScrollBar.vertical: Basic.ScrollBar { }
            delegate: Components.AppCheckBox {
                required property string organId
                required property string label
                required property bool isSelected
                width: organs.width - 14
                text: label
                checked: isSelected
                enabled: !(dialog.controller?.busy ?? false)
                onClicked: dialog.controller.selectOrgan(organId, checked)
            }
        }
        Components.AppProgressBar {
            Layout.fillWidth: true
            visible: feedback.showing || dialog.installing
            to: 100
            value: dialog.installing ? dialog.analysis.downloadPercent : 0
            indeterminate: visible && (!dialog.installing || dialog.analysis.downloadPercent < 0)
        }
        Text {
            objectName: "automaticSegmentationMessage"
            visible: !dialog.controller?.busy || feedback.showing
            Layout.fillWidth: true
            text: dialog.controller?.message ?? ""
            textFormat: Text.PlainText
            color: dialog.controller?.state === "error" ? Theme.dangerColor : Theme.textSecondary
            wrapMode: Text.Wrap
            font.pixelSize: 12
        }
        Text {
            Layout.fillWidth: true
            visible: dialog.analysis?.messageTool === "totalseg" && !dialog.controller?.ready
            text: dialog.analysis?.statusMessage ?? ""
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: Theme.textSecondary
        }
        Components.AppButton {
            objectName: "automaticSegmentationDetails"
            visible: (dialog.controller?.logs ?? "").length > 0
            text: qsTrId("autoSeg.details")
            compact: true
            onClicked: details.open()
        }
        RowLayout {
            Layout.fillWidth: true
            Components.AppButton {
                objectName: "autoSegAdvanced"
                text: qsTrId("autoSeg.advanced")
                enabled: !!dialog.settingsController && !dialog.analysis?.activeTool && !dialog.controller?.busy
                onClicked: configuration.open()
            }
            Components.AppButton {
                objectName: "automaticSegmentationInstall"
                visible: !!dialog.analysis && !dialog.controller?.ready
                enabled: dialog.installing || (!!dialog.controller?.aiEnabled && !dialog.controller.busy
                    && !dialog.analysis?.activeTool && dialog.installation !== "unsupported")
                text: qsTrId(dialog.installing ? "autoSeg.cancel" : dialog.installation === "unsupported" ? "ctAi.unsupported"
                    : dialog.installation === "ready" ? "ai.useInstalledTotal" : "ai.installTotal")
                onClicked: { if (dialog.analysis.activeTool) dialog.analysis.cancel(); else dialog.analysis.install("totalseg") }
            }
            Item { Layout.fillWidth: true }
            Components.AppButton {
                id: startButton
                objectName: "automaticSegmentationStart"
                text: dialog.controller?.busy ? qsTrId("autoSeg.cancel") : qsTrId("autoSeg.start")
                enabled: !!dialog.controller && (dialog.controller.busy || (dialog.controller.ready && dialog.controller.hasTarget))
                onClicked: { if (dialog.controller.busy) dialog.controller.cancel(); else dialog.controller.start() }
            }
        }
    }
    Components.AppDialog {
        id: configuration
        objectName: "autoSegConfiguration"
        parent: Basic.Overlay.overlay
        width: Math.min(460, (parent?.width ?? 500) - 32)
        height: Math.min(implicitHeight, (parent?.height ?? 600) - 32)
        x: ((parent?.width ?? width) - width) / 2
        y: ((parent?.height ?? height) - height) / 2
        title: qsTrId("ai.totalConfig")
        contentItem: Basic.ScrollView {
            id: optionsScroll
            clip: true
            contentWidth: availableWidth
            LocalSegmentationSettings {
                width: optionsScroll.availableWidth
                controller: dialog.controller
                settingsController: dialog.settingsController
                onManualRequested: { dialog.close(); dialog.manualRequested() }
            }
        }
    }
    Components.AppDialog {
        id: details
        objectName: "automaticSegmentationLogDialog"
        parent: Basic.Overlay.overlay
        width: Math.min(680, (parent?.width ?? 720) - 32)
        height: Math.min(500, (parent?.height ?? 540) - 32)
        x: ((parent?.width ?? width) - width)/2
        y: ((parent?.height ?? height) - height)/2
        title: qsTrId("autoSeg.log")
        contentItem: Basic.ScrollView {
            clip: true
            Basic.TextArea {
                text: dialog.controller?.logs ?? ""
                readOnly: true
                selectByMouse: true
                wrapMode: TextEdit.Wrap
                textFormat: TextEdit.PlainText
                color: Theme.textPrimary
                selectionColor: Theme.textSelectionBackground
                selectedTextColor: Theme.textSelectionForeground
                font.pixelSize: 11
            }
        }
    }
}
