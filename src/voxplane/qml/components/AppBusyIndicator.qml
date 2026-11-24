pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as Basic
import "../theme"

Basic.BusyIndicator {
    id: control
    implicitWidth: 48
    implicitHeight: 48
    padding: 0
    contentItem: Item {
        Item {
            id: ring
            anchors.centerIn: parent
            width: Math.min(control.availableWidth, control.availableHeight) * 0.85
            height: width
            visible: control.running
            Repeater {
                model: ring.visible ? 8 : 0
                Rectangle {
                    required property int index
                    readonly property real angle: index * Math.PI / 4
                    width: ring.width * 0.18
                    height: width
                    radius: width / 2
                    x: (ring.width - width) / 2 * (1 + Math.cos(angle))
                    y: (ring.height - height) / 2 * (1 + Math.sin(angle))
                    color: Theme.primaryColor
                    opacity: (index + 2) / 9
                    antialiasing: true
                }
            }
            RotationAnimator on rotation {
                running: ring.visible
                from: 0
                to: 360
                duration: 1000
                loops: Animation.Infinite
            }
        }
    }
}
