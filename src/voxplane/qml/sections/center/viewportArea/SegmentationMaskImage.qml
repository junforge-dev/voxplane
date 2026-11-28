import QtQuick

// Keep the displayed texture intact while the next preview is decoded. Only
// swap the two layers when the requested image is ready; never fade masks.
Item {
    id: root
    property var mask: null
    property var stagedMask: null
    property int front: 0
    property bool initialized: false
    readonly property bool maskReady: (front === 0 ? first.status : second.status) === Image.Ready

    function stage() {
        if (!initialized) return
        const source = mask?.source ?? ""
        const current = front === 0 ? first : second
        const alreadyShown = current.source.toString() === source && current.status === Image.Ready
        const sameTarget = stagedMask?.frame === mask?.frame && stagedMask?.id === mask?.id
        if (!alreadyShown && (!sameTarget || !source)) {
            // A delegate can be reused for another slice, phase or segment.
            // Never carry its previous contour onto the new anatomy.
            first.source = ""
            second.source = ""
        }
        stagedMask = mask
        if (!source || alreadyShown) return
        const next = front === 0 ? second : first
        next.source = source
        swapIfReady(next)
    }
    function swapIfReady(next) {
        if (next.status === Image.Ready && next.source.toString() === mask?.source)
            front = next === first ? 0 : 1
    }
    onMaskChanged: stage()
    Component.onCompleted: { initialized = true; stage() }
    Image {
        id: first
        anchors.fill: parent
        visible: root.front === 0
        asynchronous: false
        retainWhileLoading: true
        smooth: false
        cache: false
        onStatusChanged: root.swapIfReady(first)
    }
    Image {
        id: second
        anchors.fill: parent
        visible: root.front === 1
        asynchronous: false
        retainWhileLoading: true
        smooth: false
        cache: false
        onStatusChanged: root.swapIfReady(second)
    }
}
