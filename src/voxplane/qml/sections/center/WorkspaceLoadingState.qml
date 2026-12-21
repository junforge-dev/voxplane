pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as Basic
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
    property var recovery: ({})
    signal alternateRequested(int target)
    signal seriesRequested(string uid)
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
        width: Math.min(380, Math.max(0, parent.width - 40))
        spacing: 12
        Components.AppBusyIndicator {
            objectName: "workspaceBusyIndicator"
            Layout.alignment: Qt.AlignHCenter
            running: root.loading && root.visible
            visible: root.loading
            implicitWidth: 36
            implicitHeight: 36
        }
        Text {
            objectName: "failedSourcePosition"
            Layout.fillWidth: true
            visible: !!root.recovery.failed
            text: (root.recovery.isClip ? qsTrId("cine.failedClip") : qsTrId("viewer.failedImage"))
                .arg(root.recovery.failed ?? 0)
            color: Theme.textPrimary
            horizontalAlignment: Text.AlignHCenter
            font.pixelSize: 16
            font.weight: Font.DemiBold
        }
        Text {
            objectName: "workspaceLoadingMessage"
            Layout.fillWidth: true
            text: root.message
            textFormat: Text.PlainText
            color: root.loading ? Theme.textSecondary : Theme.dangerColor
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap
            font.pixelSize: 13
        }
        Components.AppButton {
            objectName: "retryLinkedVolume"
            visible: root.allowClose && !root.loading && root.allowRetry
            Layout.alignment: Qt.AlignHCenter
            actionRole: "primary"
            text: qsTrId("text.0009")
            onClicked: root.retryRequested()
        }
        Components.AppButton {
            objectName: root.recovery.isClip ? "recoverOtherClip" : "recoverOtherImage"
            visible: !!root.recovery.number
            Layout.alignment: Qt.AlignHCenter
            actionRole: "primary"
            text: (root.recovery.isClip ? qsTrId("cine.tryClip") : qsTrId("viewer.tryImage"))
                .arg(root.recovery.number ?? 0)
            onClicked: root.alternateRequested(root.recovery.target)
        }
        Text {
            visible: alternatives.visible
            Layout.alignment: Qt.AlignHCenter
            text: qsTrId("viewer.sameStudy")
            color: Theme.textSecondary
            font.pixelSize: 13
        }
        ListView {
            id: alternatives
            objectName: "recoverySeriesList"
            visible: count > 0
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(count, 3) * (Theme.controlHeight + spacing) - spacing
            spacing: 6
            clip: true
            model: root.recovery.series ?? []
            boundsBehavior: Flickable.StopAtBounds
            Basic.ScrollBar.vertical: Components.AppScrollBar {}
            delegate: Components.AppButton {
                required property var modelData
                required property int index
                objectName: "recoverOtherSeries-" + index
                width: alternatives.width - 12
                text: qsTrId("viewer.trySeries").arg(modelData.number ?? "—").arg(modelData.modality)
                onClicked: root.seriesRequested(modelData.uid)
            }
        }
        Components.AppButton {
            objectName: "cancelWorkspaceLoad"
            Layout.alignment: Qt.AlignHCenter
            visible: root.allowClose
            text: root.loading ? qsTrId("text.0896") : qsTrId("text.0897")
            normalColor: "transparent"
            onClicked: root.closeRequested()
        }
    }
}
