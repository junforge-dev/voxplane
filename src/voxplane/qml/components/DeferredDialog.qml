import QtQuick

// Keep a single popup per owner, created synchronously on its first request.
// The popup supplies its own overlay parent. The loader occupies no layout space.
Loader {
    active: false
    visible: false
    readonly property bool showing: item?.visible ?? false

    function ensureLoaded() {
        active = true
        return item
    }

    function open() { ensureLoaded().open() }
    function close() { item?.close() }
}
