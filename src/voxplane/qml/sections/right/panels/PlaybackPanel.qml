pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls.Basic as Basic
import QtQuick.Layouts
import "../../../components" as Components
import "../components" as Controls
import "../../../theme"

ColumnLayout {
    id: playbackPanel
    objectName: temporal ? "fourDPlaybackPanel" : "slicePlaybackPanel"
    property bool sliceMode: false
    readonly property bool temporal: !!tabController?.temporalPlayback && !sliceMode
    readonly property string playMode: temporal ? "phase" : "slice"
    readonly property bool running: !!tabController?.playing && tabController.playbackMode === playMode
    readonly property var cineInfo: tabController?.cine?.info ?? ({})
    readonly property bool isClip: !!cineInfo.number

    required property var tabController

    spacing: 8

    Components.PanelHeading {
        objectName: "playbackHeading"
        title: playbackPanel.isClip ? qsTrId("cine.title") : playbackPanel.temporal ? qsTrId("playback.fourD") : qsTrId("text.0313")
        explanation: playbackPanel.isClip ? qsTrId("cine.end") : playbackPanel.temporal ? "" : playbackPanel.sliceMode ? qsTrId("playback.currentPhaseHint") : qsTrId("playback.sliceHint")
    }

    ClipNavigator {
        Layout.fillWidth: true
        player: playbackPanel.tabController?.cine ?? null
    }
    Components.AppCheckBox {
        visible: !!playbackPanel.cineInfo.source
        objectName: "cineUseSource"
        Layout.fillWidth: true
        checked: !!playbackPanel.cineInfo.timed
        text: qsTrId("cine.useSource")
        onClicked: playbackPanel.tabController.cine.useSource(checked)
    }
    Text {
        objectName: "cineTiming"
        visible: playbackPanel.isClip
        Layout.fillWidth: true
        color: Theme.textSecondary
        font.pixelSize: 12
        wrapMode: Text.Wrap
        text: playbackPanel.cineInfo.spatial ? qsTrId("cine.spatial") : playbackPanel.cineInfo.timed
            ? (playbackPanel.cineInfo.source === "FrameTimeVector" ? qsTrId("cine.variable") : qsTrId("cine.fixed"))
            : (playbackPanel.cineInfo.source ? qsTrId("cine.manual") : qsTrId("cine.unknown"))
    }
    Text {
        objectName: "cineHint"
        visible: !!playbackPanel.cineInfo.recommended
        Layout.fillWidth: true
        color: Theme.textSecondary
        font.pixelSize: 12
        wrapMode: Text.Wrap
        text: visible ? qsTrId("cine.recommended").arg(playbackPanel.cineInfo.recommended ?? 0) : ""
    }

    Rectangle {
        Layout.fillWidth: true
        Layout.preferredHeight: Math.max(Theme.toolbarButtonHeight, rateLabel.implicitHeight) + 8
        radius: 8
        color: Theme.controlBackground
        border.width: 1
        border.color: fpsSlider.pressed
            ? Theme.selectionBorder
            : Theme.controlBorder

        Behavior on border.color {
            enabled: Theme.animateControls
            ColorAnimation { duration: 100 }
        }

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 9
            anchors.rightMargin: 5
            anchors.topMargin: 4
            anchors.bottomMargin: 4
            spacing: 7

            Text {
                id: rateLabel
                Layout.fillWidth: !!playbackPanel.cineInfo.timed
                Layout.minimumWidth: playbackPanel.cineInfo.timed ? 0 : implicitWidth
                text: playbackPanel.cineInfo.timed
                    ? (playbackPanel.cineInfo.intervalMs != null ? qsTrId("cine.next").arg(Math.round(playbackPanel.cineInfo.intervalMs * 100) / 100) : qsTrId("cine.last"))
                    : playbackPanel.temporal ? qsTrId("playback.phaseTarget") : qsTrId("playback.frameRate")
                color: Theme.textSecondary
                wrapMode: playbackPanel.cineInfo.timed ? Text.Wrap : Text.NoWrap
                font.pixelSize: 12
                font.weight: Font.DemiBold
            }

            Components.AppSlider {
                id: fpsSlider
                objectName: "fpsSlider"

                Layout.fillWidth: true
                Layout.preferredHeight: 30
                from: 1
                to: playbackPanel.isClip ? 60 : 15
                visible: !playbackPanel.cineInfo.timed
                stepSize: 1
                snapMode: Basic.Slider.SnapAlways
                value: playbackPanel.tabController
                    ? playbackPanel.tabController.fps
                    : 2

                onMoved: {
                    playbackPanel.tabController?.setFps(
                        Math.round(value)
                    )
                }

                Accessible.name: playbackPanel.temporal ? qsTrId("playback.phaseTargetAccessible") : qsTrId("playback.frameRate")
            }

            Text {
                objectName: "fpsValue"
                visible: !playbackPanel.cineInfo.timed
                Layout.preferredWidth: 48
                text: (playbackPanel.tabController?.fps ?? 2) + " FPS"
                color: Theme.textPrimary
                font.pixelSize: 14
                font.weight: Font.DemiBold
                horizontalAlignment: Text.AlignHCenter
            }

            Controls.ToolActionButton {
                objectName: "phasePlaybackButton"
                Layout.preferredWidth: 44
                checked: playbackPanel.running
                label: checked ? qsTrId("playback.stop") : playbackPanel.temporal ? qsTrId("playback.fourD") : qsTrId("text.0313")
                iconName: playbackPanel.temporal ? (checked ? "cine-4d-stop" : "cine-4d-play")
                    : (checked ? "cine-stop" : "cine-play")
                enabled: checked || (!playbackPanel.tabController?.playing && (playbackPanel.temporal ? !!playbackPanel.tabController?.phasePlaybackAvailable
                    : !!playbackPanel.tabController?.slicePlaybackAvailable))
                onClicked: playbackPanel.tabController?.togglePlaybackMode(playbackPanel.playMode)
            }
        }
    }

    Text {
        objectName: "cineError"
        visible: !!playbackPanel.cineInfo.failedFrame
        Layout.fillWidth: true
        color: Theme.warningColor
        font.pixelSize: 13
        wrapMode: Text.Wrap
        text: visible ? qsTrId("cine.decodeError").arg(playbackPanel.cineInfo.failedFrame ?? 0) : ""
    }
    Text {
        objectName: "cineActualRate"
        visible: playbackPanel.isClip && (playbackPanel.cineInfo.measuredFps ?? 0) > 0
        Layout.fillWidth: true
        text: qsTrId("cine.actual").arg((playbackPanel.cineInfo.measuredFps ?? 0).toFixed(1))
        color: Theme.textPrimary
        font.pixelSize: 12
        wrapMode: Text.Wrap
    }
    Rectangle {
        id: phaseCard
        visible: playbackPanel.temporal
        Layout.fillWidth: true
        implicitHeight: phaseControls.implicitHeight + 18
        Layout.minimumHeight: implicitHeight
        radius: Theme.controlRadius
        color: Theme.cardBackground
        border.width: 1
        border.color: Theme.borderDefault

        ColumnLayout {
            id: phaseControls
            anchors.fill: parent
            anchors.margins: 9
            spacing: 5

            RowLayout {
                Layout.fillWidth: true

                Text {
                    text: qsTrId("text.1070")
                    color: Theme.textSecondary
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                }

                Text {
                    id: phaseRate
                    objectName: "phaseUpdateRate"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    horizontalAlignment: Text.AlignHCenter
                    color: Theme.textSecondary
                    font.pixelSize: 12
                    minimumPixelSize: 10
                    fontSizeMode: Text.HorizontalFit
                    elide: Text.ElideRight
                    readonly property real rate: playbackPanel.tabController?.phaseUpdateRate ?? 0
                    visible: playbackPanel.running && rate > 0
                    text: visible ? qsTrId("playback.phaseRate").arg(rate.toLocaleString(Qt.locale(), "f", 1)) : ""
                    Accessible.description: qsTrId("playback.phaseRateHint")

                    HoverHandler { id: rateHover }
                    Components.AppToolTip {
                        requested: rateHover.hovered
                        text: qsTrId("playback.phaseRateHint")
                    }
                }

                Item { Layout.fillWidth: true; visible: !phaseRate.visible }

                Text {
                    id: phasePosition
                    objectName: "phasePositionLabel"
                    text: playbackPanel.tabController
                        ? (playbackPanel.tabController.currentPhaseIndex + 1)
                            + " / "
                            + playbackPanel.tabController.phaseCount
                        : "0 / 0"
                    color: Theme.textMuted
                    font.pixelSize: 11
                }
            }

            Components.AppSlider {
                id: phaseSlider
                implicitHeight: 24
                objectName: "phaseSlider"
                Accessible.name: qsTrId("text.1070")
                Accessible.description: qsTrId("playback.displayedPhase").arg(phasePosition.text)

                Layout.fillWidth: true
                from: 1
                to: Math.max(
                    1,
                    playbackPanel.tabController
                        ? playbackPanel.tabController.phaseCount
                        : 1
                )
                stepSize: 1
                snapMode: Basic.Slider.SnapAlways
                value: playbackPanel.tabController?.requestedPhaseNumber
                    || (playbackPanel.tabController?.currentPhaseIndex ?? 0) + 1

                onMoved: {
                    playbackPanel.tabController?.setPhaseIndex(
                        Math.round(value) - 1
                    )
                }

                Components.AppToolTip {
                    requested: phaseSlider.pressed && Math.round(phaseSlider.value) !== (playbackPanel.tabController?.currentPhaseIndex ?? 0) + 1
                    delay: 250
                    text: qsTrId("playback.phasePosition").arg(Math.round(parent.value))
                }
            }

            GridView {
                id: phaseGrid
                objectName: "phaseGrid"

                Layout.fillWidth: true
                Layout.preferredHeight: Math.max(1, Math.min(4, Math.ceil(count / columnCount))) * cellHeight
                Layout.minimumHeight: Layout.preferredHeight
                clip: true
                readonly property int columnCount: 5
                cellWidth: Math.max(0, width - 8) / columnCount
                cellHeight: 39
                model: playbackPanel.tabController
                    ? playbackPanel.tabController.phaseItems
                    : []

                delegate: Components.AppButton {
                    id: phaseButton

                    required property var modelData

                    objectName: "phaseButton-" + modelData.index
                    Accessible.name: qsTrId("playback.phasePosition").arg(modelData.index + 1)
                    Accessible.checkable: true
                    Accessible.checked: checked
                    width: phaseGrid.cellWidth - 4
                    height: phaseGrid.cellHeight - 4
                    checked: playbackPanel.tabController
                        && playbackPanel.tabController.currentPhaseIndex
                            === modelData.index

                    onClicked: {
                        playbackPanel.tabController?.setPhaseIndex(
                            modelData.index
                        )
                    }

                    contentItem: Text {
                        text: phaseButton.modelData.label
                        color: phaseButton.checked
                            ? Theme.textPrimary
                            : Theme.textMuted
                        font.pixelSize: 13
                        font.weight: phaseButton.checked
                            ? Font.DemiBold
                            : Font.Normal
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }

                    normalColor: Theme.panelBackgroundStrong
                    baseBorderWidth: 1
                    baseBorderColor: Theme.borderSubtle
                    Rectangle {
                        anchors.horizontalCenter: parent.horizontalCenter
                        anchors.top: parent.top
                        anchors.topMargin: 4
                        width: 6; height: 6; radius: 3
                        color: phaseButton.checked ? Theme.activeIndicator : Theme.textDisabled
                    }
                }

                Basic.ScrollBar.vertical: Components.AppScrollBar {
                    id: phaseScrollbar
                    policy: phaseGrid.contentHeight > phaseGrid.height
                        ? Basic.ScrollBar.AsNeeded
                        : Basic.ScrollBar.AlwaysOff
                }
            }

            Text {
                objectName: "phaseLoadError"
                readonly property int failedPhase: playbackPanel.tabController?.failedPhaseNumber ?? 0
                visible: failedPhase > 0
                Layout.fillWidth: true
                text: visible ? qsTrId("playback.phaseFailed").arg(failedPhase) : ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.warningColor
                font.pixelSize: 12
            }
        }
    }
}
