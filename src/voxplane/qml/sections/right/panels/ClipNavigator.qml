pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import "../../../components" as Components
import "../../../theme"

ColumnLayout {
    id: root
    required property var player
    readonly property var info: player?.info ?? ({})
    visible: !!info.number
    spacing: 5

    Text {
        objectName: "cinePosition"
        Layout.fillWidth: true
        text: root.info.number ? I18n.format(qsTrId("cine.position"), {
            clip: root.info.number, clips: root.info.count, frame: root.info.frame, frames: root.info.frameCount
        }) + (root.info.timeMs != null ? " · " + Math.round(root.info.timeMs * 10) / 10 + " ms" : "") : ""
        wrapMode: Text.Wrap
        color: Theme.textPrimary
        font.pixelSize: 13
        font.weight: Font.DemiBold
    }
    RowLayout {
        Layout.fillWidth: true
        visible: (root.info.count ?? 0) > 1
        Components.AppButton {
            objectName: "cinePreviousClip"
            Layout.fillWidth: true
            Layout.preferredWidth: 1
            enabled: (root.info.number ?? 0) > 1
            text: qsTrId("cine.previous")
            compact: true
            onClicked: root.player.selectClip(root.info.number - 1)
        }
        Components.AppButton {
            objectName: "cineNextClip"
            Layout.fillWidth: true
            Layout.preferredWidth: 1
            enabled: (root.info.number ?? 0) < (root.info.count ?? 0)
            text: qsTrId("cine.nextClip")
            compact: true
            onClicked: root.player.selectClip(root.info.number + 1)
        }
    }
}
