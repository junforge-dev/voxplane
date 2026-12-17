pragma ComponentBehavior: Bound
import QtQuick
import "../theme"

AppButton {
    id: swatch
    required property color swatchColor
    property bool circular: false
    Accessible.checkable: true
    Accessible.checked: checked
    hintText: Accessible.name
    minimumButtonWidth: 0
    leftPadding: 0
    rightPadding: 0
    topPadding: 0
    bottomPadding: 0

    // Preserve the actual sample on hover and keep focus separate from selection.
    background: Rectangle {
        color: Theme.elevatedBackground
        radius: swatch.circular ? width / 2 : 4
        border.width: swatch.visualFocus ? 2 : 0
        border.color: Theme.focusBorder
        Rectangle {
            anchors.fill: parent
            anchors.margins: swatch.visualFocus ? 4 : 0
            radius: swatch.circular ? width / 2 : 3
            color: swatch.swatchColor
            border.width: swatch.down || swatch.hovered ? 2 : 1
            border.color: swatch.down ? Theme.textPrimary
                : swatch.hovered ? Theme.controlHoverBorder : Theme.borderStrong
        }
    }
    contentItem: Item {
        AppIcon {
            anchors.centerIn: parent
            visible: swatch.checked
            iconName: "check"
            iconSize: 14
            iconColor: Theme.contrastTextColor(swatch.swatchColor)
        }
    }
}
