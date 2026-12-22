pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as Basic
import QtQuick.Layouts
import "../components" as Components
import "../theme"

Components.AppDialog {
    id: dialog
    objectName: "ctBatchDialog"
    required property var controller
    readonly property var job: controller.stateSnapshot
    parent: Basic.Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(770, parent ? parent.width - 32 : 770)
    height: Math.min(640, parent ? parent.height - 32 : 640)
    title: qsTrId("batch.title")
    titleIcon: "cpr-results"
    subtitle: qsTrId("batch.subtitle")
    defaultButton: checkButton.enabled && job.status === "idle" ? checkButton : null

    component Label: Text {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        color: Theme.textSecondary
        font.pixelSize: 13
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        Accessible.name: text
    }

    component Choice: RowLayout {
        id: choice
        required property string label
        required property string path
        property string description: ""
        required property string buttonId
        property bool nextStep: false
        signal choose()
        Layout.fillWidth: true
        spacing: 12
        Components.AppButton {
            objectName: choice.buttonId
            Layout.preferredWidth: 165
            enabled: !dialog.job.busy
            actionRole: choice.nextStep ? "primary" : "neutral"
            text: choice.label
            onClicked: choice.choose()
        }
        Label {
            objectName: choice.buttonId + "Value"
            text: choice.description || choice.path || "—"
            color: Theme.textMuted
            wrapMode: Text.NoWrap
            maximumLineCount: 1
            elide: Text.ElideMiddle
            Components.AppToolTip {
                text: choice.path
                requested: hover.hovered && (parent.truncated || !!choice.description)
            }
            HoverHandler { id: hover }
        }
    }

    contentItem: ColumnLayout {
        spacing: 10
        Flickable {
            id: scroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            clip: true
            contentWidth: width
            contentHeight: body.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            Basic.ScrollBar.vertical: Components.AppScrollBar {}
            ColumnLayout {
                id: body
                width: scroll.width - 12
                spacing: 10
                Choice {
                    label: qsTrId("batch.manifest")
                    path: dialog.job.manifest
                    description: dialog.job.workspaceCopy ? qsTrId("batch.workspaceCopy") : ""
                    buttonId: "batchManifest"
                    nextStep: !dialog.job.manifest
                    onChoose: dialog.controller.chooseManifest()
                }
                Choice {
                    label: qsTrId("batch.output")
                    path: dialog.job.output
                    buttonId: "batchOutput"
                    nextStep: !dialog.job.output && dialog.job.ready > 0 && !dialog.job.toolMissing
                    onChoose: dialog.controller.chooseOutput()
                }
                Label {
                    objectName: "batchGettingStarted"
                    visible: !dialog.job.manifest && !dialog.job.busy
                    text: qsTrId("batch.gettingStarted")
                    color: Theme.textPrimary
                }
                Label {
                    color: Theme.textMuted
                    text: qsTrId("batch.privacy")
                    font.pixelSize: 12
                }
                RowLayout {
                    visible: dialog.job.hasCopies
                    Layout.fillWidth: true
                    spacing: 10
                    Components.AppLinkButton {
                        objectName: "batchCopies"
                        text: qsTrId("batch.copies")
                        enabled: !dialog.job.busy
                        onClicked: dialog.controller.manageCopies()
                    }
                    Label {
                        color: Theme.textMuted
                        text: qsTrId("batch.cleanup")
                        font.pixelSize: 12
                    }
                }
                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.dividerColor }
                Label {
                    font.weight: Font.DemiBold
                    color: Theme.textPrimary
                    text: qsTrId("batch.metrics")
                }
                Components.AppCheckBox {
                    objectName: "batchFeatures"
                    Layout.fillWidth: true
                    text: qsTrId("batch.features") + (dialog.job.version ? " · v" + dialog.job.version : "")
                    checked: dialog.job.features
                    enabled: !dialog.job.busy
                    onClicked: dialog.controller.setFeatures(checked)
                }
                Label {
                    visible: dialog.job.features
                    text: dialog.job.featureList ?? ""
                    color: Theme.textMuted
                    font.pixelSize: 12
                }
                Label {
                    visible: dialog.job.toolMissing ?? false
                    color: Theme.dangerColor
                    text: qsTrId("batch.error.tool")
                }
                Label {
                    objectName: "batchCounts"
                    visible: dialog.job.ready !== undefined
                    text: visible ? I18n.format(qsTrId("batch.counts"), dialog.job) : ""
                    font.weight: Font.DemiBold
                    color: Theme.textPrimary
                }
                Label {
                    visible: (dialog.job.invalidFeatures ?? 0) > 0
                    text: I18n.format(qsTrId("batch.invalidFeatures"), dialog.job)
                    color: Theme.dangerColor
                }
                Rectangle {
                    objectName: "batchPreview"
                    visible: !!dialog.job.sample?.study_id
                    Layout.fillWidth: true
                    implicitHeight: preview.implicitHeight + 24
                    radius: Theme.controlRadius
                    color: Theme.controlBackground
                    ColumnLayout {
                        id: preview
                        anchors.fill: parent
                        anchors.margins: 12
                        spacing: 10
                        Label {
                            objectName: "batchSample"
                            text: I18n.format(qsTrId("batch.sample"), dialog.job.sample ?? {})
                            font.weight: Font.DemiBold
                            color: Theme.textPrimary
                        }
                        GridLayout {
                            Layout.fillWidth: true
                            columns: dialog.width < 570 ? 2 : 4
                            columnSpacing: 12
                            rowSpacing: 8
                            Repeater {
                                model: ["voxel_count", "volume_cm3", "mean_hu", "sd_hu"]
                                ColumnLayout {
                                    id: metric
                                    required property string modelData
                                    Layout.fillWidth: true
                                    Layout.preferredWidth: 1
                                    spacing: 4
                                    Label {
                                        text: qsTrId("batch." + metric.modelData)
                                        color: Theme.textMuted
                                        font.pixelSize: 12
                                    }
                                    Label {
                                        objectName: "batchSample_" + metric.modelData
                                        color: Theme.textPrimary
                                        font.pixelSize: 16
                                        font.weight: Font.DemiBold
                                        text: Number((dialog.job.sample ?? {})[metric.modelData] ?? 0).toLocaleString(
                                            Qt.locale(), "f", metric.modelData === "voxel_count" ? 0 : 4)
                                    }
                                }
                            }
                        }
                    }
                }
                ListView {
                    id: issues
                    objectName: "batchIssues"
                    visible: count > 0
                    Layout.fillWidth: true
                    Layout.preferredHeight: Math.min(112, contentHeight)
                    model: dialog.job.issues ?? []
                    clip: true
                    boundsBehavior: Flickable.StopAtBounds
                    Basic.ScrollBar.vertical: Components.AppScrollBar {}
                    delegate: Label {
                        required property var modelData
                        width: issues.width - 12
                        bottomPadding: 5
                        color: Theme.dangerColor
                        text: I18n.format(qsTrId("batch.issue"), {
                            line: modelData.line, study: modelData.study_id || "—",
                            reason: qsTrId("batch.error." + modelData.reason)
                        })
                    }
                }
            }
        }
        Components.AppProgressBar {
            Layout.fillWidth: true
            visible: dialog.job.busy
            indeterminate: !dialog.job.running && !dialog.job.checking
            to: dialog.job.running ? dialog.job.tasks ?? 1 : dialog.job.checking ?? 1
            value: dialog.job.running ? dialog.job.done ?? 0 : dialog.job.checked ?? 0
        }
        Label {
            objectName: "batchStatus"
            color: dialog.job.error ? Theme.dangerColor : Theme.textPrimary
            text: {
                const s = dialog.job
                if (s.error === "worker") return qsTrId("errors.workerStart")
                if (s.error === "memory") return qsTrId("errors.outOfMemory")
                if (s.error) return qsTrId("batch.error." + s.error)
                if (s.status === "complete") return I18n.format(qsTrId("batch.complete"), s)
                if (s.running) return qsTrId("batch." + s.status) + " · "
                    + I18n.format(qsTrId("batch.progress"), Object.assign(
                        {completedCases: 0, done: 0, reused: 0}, s))
                if (s.status === "ready" && !s.ready) return qsTrId("batch.empty")
                if (s.status === "idle" && s.manifest) return qsTrId("batch.recheck")
                if (s.status === "ready" && s.toolMissing) return qsTrId("batch.needTool")
                if (s.status === "ready" && !s.output) return qsTrId("batch.needOutput")
                return qsTrId("batch." + s.status)
            }
        }
        Label {
            objectName: "batchDestination"
            visible: !!dialog.job.folder
            text: dialog.job.folder ?? ""
            color: Theme.textMuted
            elide: Text.ElideMiddle
            wrapMode: Text.NoWrap
            maximumLineCount: 1
        }
    }

    footer: Components.AppDialogFooter {
        leading: [
            Components.AppButton {
                objectName: "batchRecover"
                visible: dialog.job.canRecover && !dialog.job.folder
                text: qsTrId("batch.recover")
                onClicked: dialog.controller.recover()
            },
            Components.AppButton {
                objectName: "batchReveal"
                visible: !!dialog.job.folder
                text: qsTrId("batch.reveal")
                actionRole: "primary"
                onClicked: dialog.controller.reveal(false)
            },
            Components.AppButton {
                objectName: "batchLocal"
                visible: !!dialog.job.folder
                text: qsTrId("batch.local")
                onClicked: dialog.controller.reveal(true)
            }
        ]
        Components.AppButton {
            id: checkButton
            objectName: "batchPreflight"
            visible: !dialog.job.busy
            enabled: dialog.job.canCheck
            actionRole: enabled && dialog.job.status === "idle" ? "primary" : "neutral"
            text: qsTrId(dialog.job.status === "ready" ? "batch.checkAgain" : "batch.check")
            onClicked: dialog.controller.preflight()
        }
        Components.AppButton {
            objectName: "batchRetry"
            visible: dialog.job.canRetry
            text: qsTrId("batch.retry")
            onClicked: dialog.controller.retry()
        }
        Components.AppButton {
            objectName: "batchRun"
            visible: !dialog.job.busy
            enabled: dialog.job.canRun
            text: qsTrId(dialog.job.folder ? "batch.runAgain" : dialog.job.status === "cancelled"
                && dialog.job.canRun ? "batch.resume" : "batch.start")
            actionRole: dialog.job.folder ? "neutral" : "primary"
            onClicked: dialog.controller.start()
        }
        Components.AppButton {
            objectName: "batchPause"
            visible: dialog.job.running
            enabled: dialog.job.status !== "cancelling"
            text: qsTrId(dialog.job.pauseRequested ? "batch.resume" : "batch.pause")
            onClicked: dialog.controller.togglePause()
        }
        Components.AppButton {
            objectName: "batchCancel"
            visible: dialog.job.busy
            enabled: dialog.job.status !== "cancelling"
            text: qsTrId("text.0539")
            actionRole: "danger"
            onClicked: dialog.controller.cancel()
        }
    }
}
