pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import "../../components" as Components
import "../../theme"

Rectangle {
    id: root
    objectName: "workspaceLoadingState"
    property bool loading: true
    property bool allowClose: true
    property bool allowRetry: false
    signal retryRequested()
    property int alternateClip: 0
    signal alternateRequested()
    property string message: qsTrId("text.0895")
    property var activityKey: null
    signal closeRequested()
    color: Theme.workspaceBackground
    Accessible.name: !loading || feedback.showing ? message : ""
    Components.DelayedActivity {
        id: feedback
        active: root.visible && root.loading
        activityKey: root.activityKey
    }

    // Block the unfinished image, while the tab strip and sidebar stay usable.
    MouseArea { anchors.fill: parent; acceptedButtons: Qt.AllButtons; onWheel: wheel => wheel.accepted = true }
    ColumnLayout {
        visible: !root.loading || feedback.showing
        anchors.centerIn: parent
        width: Math.min(360, Math.max(0, parent.width - 40))
        spacing: 14
        Components.AppBusyIndicator {
            objectName: "workspaceBusyIndicator"
            Layout.alignment: Qt.AlignHCenter
            running: root.loading && root.visible
            visible: root.loading
            implicitWidth: 36
            implicitHeight: 36
        }
        Text {
            objectName: "workspaceLoadingMessage"
            Layout.fillWidth: true
            text: root.message
            color: root.loading ? Theme.textSecondary : Theme.dangerColor
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap
            font.pixelSize: 13
        }
        RowLayout {
            Layout.alignment: Qt.AlignHCenter
            spacing: 10
            Components.AppButton {
                objectName: "retryLinkedVolume"
                visible: root.allowClose && !root.loading && root.allowRetry
                text: qsTrId("text.0009")
                onClicked: root.retryRequested()
            }
            Components.AppButton {
                objectName: "recoverOtherClip"
                visible: root.allowClose && !root.loading && root.alternateClip > 0
                text: qsTrId("cine.tryClip").arg(root.alternateClip)
                onClicked: root.alternateRequested()
            }
            Components.AppButton {
                objectName: "cancelWorkspaceLoad"
                visible: root.allowClose
                text: root.loading ? qsTrId("text.0896") : qsTrId("text.0897")
                normalColor: "transparent"
                onClicked: root.closeRequested()
            }
        }
    }
}
