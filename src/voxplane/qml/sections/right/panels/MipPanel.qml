pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls.Basic as Basic
import QtQuick.Layouts
import "../../../theme"
import "../../../components" as Components

ColumnLayout {
    id: mipPanel
    objectName: "mipPanel"

    required property var toolController
    readonly property bool projectionEnabled: !!toolController?.mprProjectionEnabled
    spacing: 14

    RowLayout {
        Layout.fillWidth: true
        Layout.preferredHeight: 34

        Text {
            Layout.fillWidth: true
            text: qsTrId("text.1071")
            color: Theme.textSecondary
            font.pixelSize: 13
            font.weight: Font.DemiBold
            font.letterSpacing: 2.5
        }

        Basic.Switch {
            id: enabledSwitch
            objectName: "mipEnabledSwitch"

            implicitWidth: 44
            implicitHeight: 24
            checked: mipPanel.toolController
                ? mipPanel.toolController.mprProjectionEnabled
                : false
            onClicked: {
                mipPanel.toolController?.setMprProjectionEnabled(checked)
            }

            indicator: Rectangle {
                implicitWidth: 44
                implicitHeight: 24
                radius: 12
                color: enabledSwitch.checked
                    ? Theme.primaryButtonBackground
                    : Theme.controlBackground
                border.color: enabledSwitch.checked
                    ? Theme.primaryButtonBorder
                    : Theme.inputBorder
                border.width: 1

                Rectangle {
                    x: enabledSwitch.checked
                        ? parent.width - width - 3
                        : 3
                    anchors.verticalCenter: parent.verticalCenter
                    width: 18
                    height: 18
                    radius: 9
                    color: enabledSwitch.checked
                        ? Theme.textOnPrimary
                        : Theme.textMuted

                    Behavior on x {
                        NumberAnimation {
                            duration: 120
                            easing.type: Easing.OutCubic
                        }
                    }
                }
            }

            background: Rectangle {
                anchors.fill: parent
                anchors.margins: -3
                radius: height / 2
                color: "transparent"
                border.width: enabledSwitch.visualFocus ? 2 : 0
                border.color: Theme.focusBorder
            }
            contentItem: Item {}
        }
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 6
        enabled: mipPanel.projectionEnabled

        Repeater {
            model: [
                { value: "mip", label: "MIP" },
                { value: "minip", label: "MinIP" },
                { value: "mean", label: "Mean" },
                { value: "sum", label: "Sum" }
            ]

            delegate: Components.AppButton {
                id: modeButton
                required property var modelData

                objectName: "mipMode-" + modelData.value
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                implicitHeight: 36
                checkable: true
                checked: mipPanel.toolController
                    ? mipPanel.toolController.mprProjectionMode
                        === modelData.value
                    : false

                contentItem: Text {
                    text: modeButton.modelData.label
                    color: !modeButton.enabled ? Theme.textDisabled
                        : modeButton.checked ? Theme.primaryColor : Theme.textSecondary
                    font.pixelSize: 12
                    font.weight: modeButton.checked
                        ? Font.DemiBold
                        : Font.Medium
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    elide: Text.ElideRight
                }

                normalColor: "transparent"
                activeColor: Theme.primarySoft
                baseBorderWidth: 1
                baseBorderColor: Theme.controlBorder
                cornerRadius: 8

                onClicked: {
                    mipPanel.toolController?.setMprProjectionMode(
                        modelData.value
                    )
                }
            }
        }
    }

    Rectangle {
        Layout.fillWidth: true
        Layout.preferredHeight: 1
        color: Theme.dividerColor
    }

    Repeater {
        model: [
            { plane: "axial", label: qsTrId("plane.axial") },
            { plane: "coronal", label: qsTrId("plane.coronal") },
            { plane: "sagittal", label: qsTrId("plane.sagittal") }
        ]

        delegate: ColumnLayout {
            id: axisSection
            required property var modelData

            Layout.fillWidth: true
            Layout.preferredHeight: 104
            spacing: 8
            enabled: mipPanel.projectionEnabled
            // Keep the delegate (including any pending edit) alive on theme changes.
            readonly property color axisColor: !enabled ? Theme.textDisabled
                : modelData.plane === "axial" ? Theme.axisAxialLabel
                : modelData.plane === "coronal" ? Theme.axisCoronalLabel
                : Theme.axisSagittalLabel

            RowLayout {
                Layout.fillWidth: true

                Text {
                    Layout.fillWidth: true
                    text: axisSection.modelData.label
                    color: axisSection.axisColor
                    font.pixelSize: 15
                    font.weight: Font.DemiBold
                    font.letterSpacing: 0.4
                }

                Rectangle {
                    Layout.preferredWidth: 88
                    Layout.preferredHeight: 32
                    color: thicknessInput.enabled ? Theme.controlBackground : Theme.controlDisabled
                    border.color: !thicknessInput.enabled ? Theme.controlBorder
                        : thicknessInput.activeFocus ? Theme.focusBorder : Theme.inputBorder
                    border.width: thicknessInput.activeFocus ? 2 : 1
                    radius: 16

                    Components.AppNumberField {
                        editContext: mipPanel.toolController
                        id: thicknessInput
                        objectName: "mipThicknessInput-" + axisSection.modelData.plane
                        anchors.fill: parent
                        leftPadding: 10; rightPadding: 27
                        horizontalAlignment: Text.AlignHCenter
                        minimum: 0; maximum: 100; decimals: 0
                        numberValue: thicknessSlider.value
                        onEdited: value => mipPanel.toolController?.setMprThickness(axisSection.modelData.plane, value)
                        background: Item {}
                    }

                    Text {
                        anchors.right: parent.right
                        anchors.rightMargin: 10
                        anchors.verticalCenter: parent.verticalCenter
                        text: "mm"
                        color: axisSection.enabled ? Theme.textMuted : Theme.textDisabled
                        font.pixelSize: 10
                        font.weight: Font.DemiBold
                        font.letterSpacing: 1
                    }
                }
            }

            Components.AppSlider {
                id: thicknessSlider
                accentColor: axisSection.axisColor
                objectName: "mipThickness-" + axisSection.modelData.plane

                Layout.fillWidth: true
                implicitHeight: 22
                from: 0
                to: 100
                stepSize: 1
                live: true
                value: mipPanel.toolController
                    ? Number(
                        mipPanel.toolController.mprThicknesses[
                            axisSection.modelData.plane
                        ] ?? 0
                    )
                    : 0

                onMoved: {
                    thicknessInput.text = String(Math.round(value))
                    mipPanel.toolController?.setMprThickness(
                        axisSection.modelData.plane,
                        value
                    )
                }

                background: Item {
                    x: thicknessSlider.leftPadding
                    y: thicknessSlider.topPadding
                        + thicknessSlider.availableHeight / 2 - height / 2
                    width: thicknessSlider.availableWidth
                    height: 7

                    Rectangle {
                        anchors.fill: parent
                        radius: 3.5
                        color: "transparent"
                        border.color: thicknessSlider.enabled ? Theme.sliderTrack : Theme.controlBorder
                        border.width: 1
                    }

                    Rectangle {
                        width: thicknessSlider.visualPosition * parent.width
                        height: parent.height
                        radius: 3.5
                        color: axisSection.axisColor
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true

                Text {
                    Layout.fillWidth: true
                    text: "0 mm"
                    color: axisSection.enabled ? Theme.textSubtle : Theme.textDisabled
                    font.pixelSize: 10
                }

                Text {
                    text: "100 mm"
                    color: axisSection.enabled ? Theme.textSubtle : Theme.textDisabled
                    font.pixelSize: 10
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 1
                color: Theme.dividerColor
                opacity: 0.7
            }
        }
    }

    Item {
        Layout.fillHeight: true
    }
}
