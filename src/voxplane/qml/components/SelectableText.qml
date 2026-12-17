pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as Basic
import "../theme"
TextEdit {
    id: textBlock
    readOnly: true
    selectByMouse: true
    persistentSelection: true
    textFormat: TextEdit.PlainText
    wrapMode: TextEdit.Wrap
    color: Theme.textSecondary
    selectionColor: Theme.textSelectionBackground
    selectedTextColor: Theme.textSelectionForeground
    padding: 0
    activeFocusOnTab: true
    TapHandler {
        acceptedButtons: Qt.RightButton
        onTapped: point => selectionMenu.popup(point.position)
    }
    component TextAction: Basic.MenuItem {
        id: action
        implicitHeight: 32
        leftPadding: 10
        rightPadding: 10
        contentItem: Text {
            text: action.text
            color: action.enabled ? Theme.textPrimary : Theme.textDisabled
            font.pixelSize: Theme.bodyFontSize
            verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle {
            radius: 4
            color: action.enabled && action.highlighted ? Theme.selectionBackground : "transparent"
            border.width: action.enabled && action.highlighted ? 1 : 0
            border.color: Theme.selectionBorder
        }
    }
    Basic.Menu {
        id: selectionMenu
        padding: 5
        background: Rectangle {
            implicitWidth: 160
            radius: Theme.controlRadius
            color: Theme.panelBackground
            border.color: Theme.inputBorder
        }
        readonly property PopupScope shortcutScope: PopupScope { popup: selectionMenu }
        TextAction {
            objectName: "selectionCopy"
            text: qsTrId("text.1034")
            enabled: textBlock.selectedText.length > 0
            onTriggered: textBlock.copy()
        }
        TextAction {
            objectName: "selectionAll"
            text: qsTrId("selection.all")
            onTriggered: textBlock.selectAll()
        }
    }
}
