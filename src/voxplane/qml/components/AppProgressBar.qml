pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as Basic
import "../theme"

Basic.ProgressBar {
    id: control
    implicitWidth: 200
    implicitHeight: 6
    padding: 0
    background: Rectangle {
        color: Theme.controlBackground
        radius: height / 2
    }
    contentItem: Item {
        id: track
        clip: true
        scale: control.mirrored ? -1 : 1

        Rectangle {
            visible: !control.indeterminate
            width: track.width * control.position
            height: track.height
            radius: height / 2
            color: Theme.primaryColor
        }
        Rectangle {
            id: pulse
            visible: control.indeterminate
            width: track.width * 0.28
            height: track.height
            radius: height / 2
            color: Theme.primaryColor
            XAnimator on x {
                running: control.visible && control.indeterminate
                from: -pulse.width
                to: track.width
                // Animator jobs capture their endpoints when started. Follow a resized panel.
                onToChanged: if (running) restart()
                duration: 1400
                loops: Animation.Infinite
            }
        }
    }
}
