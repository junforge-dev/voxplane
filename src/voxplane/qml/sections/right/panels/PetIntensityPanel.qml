pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as Basic
import "../../../components" as Components
import "../../../theme"

ColumnLayout {
    id: petPanel
    objectName: "petIntensityPanel"

    required property var viewportController
    spacing: 12
    Components.DelayedActivity {
        id: unitFeedback
        active: petPanel.visible && (petPanel.viewportController?.petUnitPending ?? false)
        activityKey: petPanel.viewportController
    }

    function discardDraft() {
        displayUpperInput.sync()
        controlUpperInput.sync()
    }

    function formatValue(value) {
        if (!Number.isFinite(value))
            return "--"
        // Match the editable upper-limit fields, including fractional custom values.
        return Number(value).toFixed(3).replace(/\.?0+$/, "")
    }

    // Reuse the heading while waiting. A delayed label must not move the inputs.
    Item {
        Layout.fillWidth: true
        implicitHeight: Math.max(rangeTitle.implicitHeight, unitMessage.implicitHeight)

        Text {
            id: rangeTitle
            width: parent.width
            visible: !unitFeedback.showing
            wrapMode: Text.WordWrap
            text: qsTrId("text.1146")
            color: Theme.textPrimary
            font.pixelSize: 14
            font.weight: Font.DemiBold
        }
        Text {
            id: unitMessage
            objectName: "petUnitFeedback"
            anchors.verticalCenter: parent.verticalCenter
            width: parent.width
            visible: unitFeedback.showing
            wrapMode: Text.WordWrap
            text: qsTrId("text.1147")
            color: Theme.textPrimary
            font.pixelSize: 13
        }
    }

    Rectangle {
        enabled: !unitFeedback.active
        opacity: enabled ? 1 : 0.65
        Layout.fillWidth: true
        Layout.preferredHeight: rangeContent.implicitHeight + 24
        color: Theme.cardBackground
        border.color: Theme.borderSubtle
        radius: 8

        ColumnLayout {
            id: rangeContent
            anchors.fill: parent
            anchors.margins: 12
            spacing: 10

            RowLayout {
                Layout.fillWidth: true

                Text {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    text: qsTrId("text.1148")
                    color: Theme.textMuted
                    font.pixelSize: 12
                }

                Components.AppNumberField {
                    editContext: [petPanel.viewportController, petPanel.viewportController?.petActiveUnitLabel ?? "", petPanel.viewportController?.loadState ?? "ready"]
                    id: displayUpperInput
                    objectName: "petDisplayUpperInput"
                    Layout.preferredWidth: 92; implicitHeight: 32
                    horizontalAlignment: Text.AlignRight
                    minimum: petPanel.viewportController ? petPanel.viewportController.petMinimumUpper : 0.001
                    maximum: 1e12; decimals: 3
                    numberValue: petPanel.viewportController ? petPanel.viewportController.petDisplayUpper : 0
                    onEdited: value => petPanel.viewportController.setPetDisplayUpper(value)
                }

            }

            Basic.Slider {
                id: displayUpperSlider
                objectName: "petDisplayUpperSlider"
                Layout.fillWidth: true
                from: petPanel.viewportController
                    ? petPanel.viewportController.petMinimumUpper
                    : 0.001
                to: Math.max(
                    from,
                    petPanel.viewportController
                        ? petPanel.viewportController.petControlUpper
                        : 1
                )
                value: petPanel.viewportController
                    ? petPanel.viewportController.petDisplayUpper
                    : 0
                onMoved: petPanel.viewportController.setPetDisplayUpper(value)

                background: Rectangle {
                    x: displayUpperSlider.leftPadding
                    y: displayUpperSlider.topPadding
                        + displayUpperSlider.availableHeight / 2 - height / 2
                    width: displayUpperSlider.availableWidth
                    height: 14
                    radius: 5
                    border.color: Theme.borderStrong
                    gradient: Gradient {
                        orientation: Gradient.Horizontal
                        GradientStop { position: 0; color: Theme.intensityBlack }
                        GradientStop { position: 1; color: Theme.intensityWhite }
                    }
                }

                handle: Rectangle {
                    x: displayUpperSlider.leftPadding
                        + displayUpperSlider.visualPosition
                        * (displayUpperSlider.availableWidth - width)
                    y: displayUpperSlider.topPadding
                        + displayUpperSlider.availableHeight / 2 - height / 2
                    width: 16
                    height: 26
                    radius: 6
                    color: Theme.primaryColor
                    border.color: Theme.controlBackground
                    Rectangle {
                        anchors.fill: parent
                        anchors.margins: -3
                        radius: 8
                        visible: displayUpperSlider.visualFocus
                        color: "transparent"
                        border.width: 2
                        border.color: Theme.focusBorder
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true

                Text {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    text: qsTrId("text.1149")
                    color: Theme.textMuted
                    font.pixelSize: 12
                }

                Components.AppNumberField {
                    editContext: [petPanel.viewportController, petPanel.viewportController?.petActiveUnitLabel ?? "", petPanel.viewportController?.loadState ?? "ready"]
                    id: controlUpperInput
                    objectName: "petControlUpperInput"
                    // Partial digits must not repeatedly clamp the PET display
                    // upper limit while editing the slider's allowed range.
                    commitOnFinish: true
                    Layout.preferredWidth: 92
                    implicitHeight: 32
                    horizontalAlignment: Text.AlignRight
                    numberValue: petPanel.viewportController ? petPanel.viewportController.petControlUpper : 0
                    color: Theme.textPrimary
                    font.pixelSize: 12
                    font.weight: Font.DemiBold
                    minimum: 0.001; maximum: 1e12; decimals: 3
                    onEdited: value => petPanel.viewportController.setPetControlUpper(value)
                }
            }

            GridLayout {
                Layout.fillWidth: true
                id: presetGrid
                readonly property var values: petPanel.viewportController?.petControlUpperOptions ?? []
                readonly property int labelSize: 13
                // Budget for the bold checked state without making column
                // widths depend on which preset is currently selected.
                readonly property int buttonWidth: {
                    let widest = 40
                    for (const value of values) {
                        const text = petPanel.formatValue(Number(value))
                        widest = Math.max(widest, Math.ceil(presetFont.advanceWidth(text)) + 14)
                    }
                    return widest
                }
                columns: {
                    const n = Math.max(1, values.length)
                    const fit = Math.max(1, Math.floor((width + columnSpacing) / (buttonWidth + columnSpacing)))
                    return Math.ceil(n / Math.ceil(n / fit))
                }
                columnSpacing: 6
                rowSpacing: 6
                uniformCellWidths: true

                FontMetrics {
                    id: presetFont
                    font.pixelSize: presetGrid.labelSize
                    font.weight: Font.DemiBold
                }

                Repeater {
                    model: presetGrid.values

                    delegate: Components.AppButton {
                        required property var modelData
                        required property int index
                        objectName: "petControlPreset-" + index
                        Layout.fillWidth: true
                        fontPixelSize: presetGrid.labelSize
                        compact: true
                        checkable: true
                        checked: petPanel.viewportController !== null && Math.abs(
                            Number(modelData)
                            - petPanel.viewportController.petControlUpper
                        ) < 0.000001
                        text: petPanel.formatValue(Number(modelData))
                        onClicked: petPanel.viewportController.setPetControlUpper(
                            Number(modelData)
                        )
                    }
                }
            }
        }
    }

    Rectangle {
        Layout.fillWidth: true
        Layout.preferredHeight: unitContent.implicitHeight + 24
        color: Theme.cardBackground
        border.color: Theme.borderSubtle
        radius: 8

        ColumnLayout {
            id: unitContent
            anchors.fill: parent
            anchors.margins: 12
            spacing: 10

            RowLayout {
                Layout.fillWidth: true

                Text {
                    Layout.fillWidth: true
                    text: qsTrId("text.1150")
                    color: Theme.textMuted
                    font.pixelSize: 12
                }

                Text {
                    Layout.maximumWidth: unitContent.width * 0.72
                    wrapMode: Text.Wrap
                    horizontalAlignment: Text.AlignRight
                    text: petPanel.viewportController
                        ? petPanel.viewportController.petActiveUnitLabel
                        : ""
                    color: Theme.textPrimary
                    font.pixelSize: 12
                    font.weight: Font.DemiBold
                }
            }

            GridLayout {
                Layout.fillWidth: true
                columns: petPanel.width < 260 ? 1 : 2
                columnSpacing: 8
                rowSpacing: 8

                Repeater {
                    model: petPanel.viewportController
                        ? petPanel.viewportController.petUnitOptions
                        : []

                    delegate: Components.AppButton {
                        required property var modelData
                        objectName: "petUnit-" + modelData.unitId
                        id: unitButton
                        Layout.fillWidth: true
                        // The selected unit belongs to the last image, not the last click.
                        checked: modelData.active
                        Accessible.checkable: true
                        Accessible.checked: checked
                        enabled: modelData.enabled
                        text: modelData.label
                        fontPixelSize: 11
                        onClicked: petPanel.viewportController.setPetUnit(
                            modelData.unitId
                        )
                        Components.AppToolTip {
                            requested: unitButton.hovered
                                && unitButton.modelData.warning !== ""
                            delay: 350
                            text: unitButton.modelData.warning
                        }
                    }
                }
            }
        }
    }

}
