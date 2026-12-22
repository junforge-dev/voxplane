pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import "../../../components" as Components
import QtQuick.Controls.Basic as Basic
import "../../../theme"

Item {
    id: root
    property bool capturingPng: false
    opacity: capturingPng ? 0 : 1

    required property var viewportController
    readonly property int sliceCount: viewportController?.sliceCount ?? 0
    readonly property int sliceNumber: (viewportController?.sliceIndex ?? 0) + 1
    readonly property string betweenSlices: viewportController?.reconstructionPending
        ? "" : (viewportController?.interpolatedSliceNumber ?? "")
    readonly property string positionText: viewportController?.pendingSliceText
        || (betweenSlices ? qsTrId("slice.between").arg(betweenSlices).arg(sliceCount).arg(sliceNumber)
                          : qsTrId("slice.position").arg(sliceNumber).arg(sliceCount))

    function selectSlice(index) {
        if (!root.viewportController) return
        root.viewportController.workspaceTab?.activateViewport(root.viewportController.viewportId)
        root.viewportController.setSliceIndex(index)
    }

    function stepSlice(delta) {
        const view = root.viewportController
        if (!view) return
        if (!root.allowOrthogonal)
            return root.selectSlice(root.sliceNumber - 1 + delta)
        view.workspaceTab?.activateViewport(view.viewportId)
        view.stepSlices(delta)
    }

    implicitWidth: Math.max(32, maximumLabel.implicitWidth + 10)
    property bool allowOrthogonal: false
    visible: !!root.viewportController
        && (root.viewportController.viewportType === "stack" || root.allowOrthogonal)
        && root.sliceCount > 1

    Rectangle {
        anchors.fill: parent
        color: Theme.panelBackground
        radius: 4
    }

    Components.AppButton {
        id: jumpButton
        objectName: "sliceJumpButton"
        anchors.bottom: parent.bottom
        width: parent.width
        implicitHeight: 26
        minimumButtonWidth: 0
        leftPadding: 0
        rightPadding: 0
        text: root.betweenSlices ? "≈" + root.sliceNumber : String(root.sliceNumber)
        fontPixelSize: 11
        Accessible.name: qsTrId("slice.jump")
        Accessible.description: root.positionText
        onClicked: jumpPopup.open()
        Components.AppToolTip {
            requested: jumpButton.hovered
            text: root.betweenSlices ? root.positionText + "\n" + qsTrId("slice.jump") : qsTrId("slice.jump")
        }
    }
    Basic.Popup {
        id: jumpPopup
        objectName: "sliceJumpPopup"
        parent: Basic.Overlay.overlay
        popupType: Basic.Popup.Item
        width: Math.min(230, (parent?.width ?? 246) - 16)
        padding: 12
        focus: true
        Components.DialogKeys { popup: jumpPopup; defaultButton: applySlice }
        closePolicy: Basic.Popup.CloseOnEscape | Basic.Popup.CloseOnPressOutside
        property point buttonOrigin: Qt.point(0, 0)
        x: Math.max(8, Math.min(buttonOrigin.x, (parent?.width ?? 246) - width - 8))
        y: Math.max(8, Math.min(buttonOrigin.y - height - 4, (parent?.height ?? 0) - height - 8))
        onAboutToShow: {
            buttonOrigin = jumpButton.mapToItem(parent, 0, 0)
            sliceInput.text = String(root.sliceNumber)
            sliceInput.forceActiveFocus()
            sliceInput.selectAll()
        }
        function apply() {
            if (!sliceInput.acceptableInput) return
            root.selectSlice(Number(sliceInput.text) - 1)
            close()
        }
        background: Rectangle { color: Theme.elevatedBackground; radius: 6; border.color: Theme.borderStrong }
        contentItem: ColumnLayout {
            Text {
                Layout.fillWidth: true
                text: root.positionText
                color: Theme.textSecondary
                visible: !!root.betweenSlices
                wrapMode: Text.Wrap
            }
            Text { text: qsTrId("slice.jump") + " (1–" + root.sliceCount + ")"; color: Theme.textPrimary }
            Components.AppTextField {
                id: sliceInput
                objectName: "sliceNumberInput"
                Layout.fillWidth: true
                Accessible.name: qsTrId("slice.number")
                validator: IntValidator { bottom: 1; top: root.sliceCount }
            }
            Components.AppButton {
                id: applySlice
                objectName: "sliceJumpApply"
                Layout.fillWidth: true
                text: qsTrId("slice.jump")
                enabled: sliceInput.acceptableInput
                onClicked: jumpPopup.apply()
            }
        }
    }
    onVisibleChanged: if (!visible) jumpPopup.close()
    onViewportControllerChanged: jumpPopup.close()
    onSliceNumberChanged: jumpPopup.close()

    Text {
        id: minimumLabel
        objectName: "sliceMinimum"
        anchors.top: parent.top
        anchors.topMargin: 3
        anchors.horizontalCenter: parent.horizontalCenter
        height: 20
        text: "1"
        color: Theme.textSecondary
        font.pixelSize: 11
        verticalAlignment: Text.AlignVCenter
        TapHandler { onTapped: root.selectSlice(0) }
    }
    Text {
        id: maximumLabel
        objectName: "sliceMaximum"
        anchors.bottom: jumpButton.top
        anchors.bottomMargin: 3
        anchors.horizontalCenter: parent.horizontalCenter
        height: 20
        text: String(root.sliceCount)
        color: Theme.textSecondary
        font.pixelSize: 11
        verticalAlignment: Text.AlignVCenter
        TapHandler { onTapped: root.selectSlice(Math.max(0, root.sliceCount - 1)) }
    }

    Components.AppSlider {
        id: sliceControl
        objectName: "sliceControl"
        Accessible.onIncreaseAction: root.stepSlice(1)
        Accessible.onDecreaseAction: root.stepSlice(-1)
        Accessible.name: qsTrId("slice.number")
        Accessible.description: root.positionText

        anchors.top: minimumLabel.bottom
        anchors.bottom: maximumLabel.top
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.topMargin: 4
        anchors.bottomMargin: 4
        padding: 6
        leftPadding: 7
        rightPadding: 7

        orientation: Qt.Vertical
        // Rotate the visual control, not its range: accessibility must still
        // report minimum=1, maximum=count, with slice 1 at the top of the rail.
        rotation: 180
        from: 1
        to: Math.max(1, root.sliceCount)
        stepSize: 1
        snapMode: Basic.Slider.SnapAlways
        live: true
        // Depend on the installed range as well as the index: a middle slice
        // may arrive before the count, and Qt otherwise leaves it clamped to 1.
        value: Math.max(1, Math.min(to, root.sliceNumber))
        Keys.onUpPressed: root.stepSlice(-1)
        Keys.onDownPressed: root.stepSlice(1)
        onValueChanged: Qt.callLater(function() {
            // Accessible value setters do not emit moved(). Wait for range and
            // controller bindings to settle before forwarding an external value.
            if (sliceControl && root && !sliceControl.pressed && root.sliceCount > 0
                    && Math.round(sliceControl.value) !== Math.max(1, Math.min(root.sliceCount, root.sliceNumber)))
                root.selectSlice(Math.round(sliceControl.value) - 1)
        })

        onMoved: {
            if (!root.viewportController)
                return
            root.selectSlice(Math.round(sliceControl.value) - 1)
        }

        Components.AppToolTip {
            requested: sliceControl.hovered || sliceControl.pressed
            delay: 250
            text: (root.betweenSlices || Math.round(sliceControl.value)) + " / " + root.sliceCount
        }
    }
}
