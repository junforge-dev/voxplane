pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as Basic
import QtQuick.Layouts
import "../../components" as Components
import "../../theme"

Item {
    id: page
    required property var settingsController
    required property string category
    required property string title
    property string resetHint: ""
    property string shortcutFilter: ""
    readonly property var resetButton: content.item?.focusedResetButton ?? categoryReset
    property var positions: ({})
    property string pendingControl: ""
    property string scrollCategory: ""
    readonly property string scopeText: ({
        appearance: qsTrId("settings.scope.appearance"),
        initialDisplay: qsTrId("settings.scope.next"),
        window: qsTrId("settings.scope.window"),
        colormap: qsTrId("settings.scope.palette"),
        privacy: qsTrId("settings.scope.privacy"),
        export: qsTrId("settings.scope.nextExport"),
        report: qsTrId("settings.scope.nextExport"),
        services: qsTrId("settings.scope.calculate"),
        workspace: qsTrId("settings.scope.workspace"),
        ai: qsTrId("settings.scope.ai")
    })[category] ?? qsTrId("settings.scope.immediate")

    onCategoryChanged: {
        pendingControl = ""
        resetDialog.close()
    }

    function findControl(item, name) {
        if (!item) return null
        if (item.objectName === name) return item
        for (const child of item.children) {
            const result = findControl(child, name)
            if (result) return result
        }
        return null
    }

    function revealControl(name) {
        pendingControl = name
        if (category === "colormap" && content.item)
            content.item.modality = name.split("-")[1]
        const control = findControl(content.item, name)
        for (let p = control?.parent; p && p !== content; p = p.parent)
            if (p instanceof SettingsSection) p.expand()
        restore.restart()
    }

    // Wait for the new Loader and any expanded section to have real bounds.
    Timer {
        id: restore
        interval: 35
        onTriggered: {
            const flick = scroll.contentItem
            const control = page.pendingControl ? page.findControl(content.item, page.pendingControl) : null
            const y = control ? control.mapToItem(flick.contentItem, 0, 0).y - (flick.height - control.height) / 2
                              : page.positions[page.category] ?? 0
            flick.contentY = Math.max(0, Math.min(y, flick.contentHeight - flick.height))
            page.scrollCategory = page.category
            if (control?.visible) control.forceActiveFocus(Qt.TabFocusReason)
            page.pendingControl = ""
        }
    }
    Connections {
        target: scroll.contentItem
        function onContentYChanged() {
            if (page.visible && page.scrollCategory === page.category && !restore.running)
                page.positions[page.category] = Math.max(0, scroll.contentItem.contentY)
        }
    }
    function requestReset(section, title) {
        resetDialog.section = section
        resetDialog.sectionTitle = title
        resetDialog.open()
    }
    function resetImpact(section) {
        const summaries = {
            initialDisplay: qsTrId("initialDisplay.reset"),
            screenshot: qsTrId("settings.reset.screenshot"), report: qsTrId("settings.reset.report"),
            appearance: qsTrId("settings.reset.appearance"), input: qsTrId("settings.reset.input"),
            shortcuts: qsTrId("settings.reset.shortcuts"),
            privacy: qsTrId("settings.reset.privacy"), workspace: qsTrId("settings.reset.workspace"),
            updates: qsTrId("settings.reset.updates"), export: qsTrId("settings.reset.export"),
            colormap: qsTrId("settings.reset.colormap"), crosshair: qsTrId("settings.reset.crosshair"),
            corners: qsTrId("settings.reset.corners"), scale: qsTrId("settings.reset.scale"),
            measurement: qsTrId("settings.reset.measurement"), roi: qsTrId("settings.reset.roi"),
            services: qsTrId("settings.reset.services"), ai: qsTrId("settings.reset.ai")
        }
        return section === "window" ? I18n.format(qsTrId("settings.reset.window"), {
            count: page.settingsController.values.window.custom.length
        }) : summaries[section] ?? ""
    }
    Components.AppDialog {
        id: resetDialog
        defaultButton: confirmReset
        escapeButton: cancelReset
        objectName: "settingsResetDialog"
        property string section: ""
        property string sectionTitle: ""
        parent: Basic.Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(500, (parent?.width ?? 532) - 32)
        title: I18n.format(qsTrId("settings.reset.title"), {section: sectionTitle})
        contentItem: Text {
            objectName: "settingsResetImpact"
            text: page.resetImpact(resetDialog.section) + "\n\n" + qsTrId("settings.reset.scope")
            textFormat: Text.PlainText
            color: Theme.textSecondary
            font.pixelSize: 13
            wrapMode: Text.Wrap
        }
        footer: Components.AppDialogFooter {
            Components.AppButton {
                id: cancelReset
                objectName: "cancelSettingsReset"
                text: qsTrId("text.0539")
                onClicked: resetDialog.reject()
            }
            Components.AppButton {
                id: confirmReset
                objectName: "confirmSettingsReset"
                text: qsTrId("settings.reset.confirm")
                actionRole: "primary"
                onClicked: {
                    if (page.settingsController.resetSection(resetDialog.section)) resetDialog.accept()
                    else resetDialog.reject()
                }
            }
        }
        onOpened: contentItem.forceActiveFocus()
    }
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 16
        spacing: 10
        RowLayout {
            Layout.fillWidth: true
            Text {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: page.title
                wrapMode: Text.Wrap
                color: Theme.textPrimary
                font.pixelSize: 18
                font.bold: true
            }
            Components.AppButton {
                id: categoryReset
                objectName: "resetDisplaySettings"
                shortcutTitle: qsTrId("text.0843")
                captionKey: page.resetButton === categoryReset ? page.resetHint : ""
                compact: true; normalColor: "transparent"; baseBorderWidth: 1
                onClicked: page.requestReset(page.category === "export" ? "screenshot" : page.category, page.title)
            }
        }
        Text {
            objectName: "settingsScope"
            Layout.fillWidth: true
            text: page.scopeText
            color: Theme.textSecondary
            wrapMode: Text.Wrap
            font.pixelSize: 12
        }
        Text {
            objectName: "settingsError"
            Layout.fillWidth: true
            visible: text.length > 0 && !(page.settingsController.savePending && text === qsTrId("text.0523"))
            text: page.settingsController.message
            color: page.settingsController.messageIsError ? Theme.dangerColor : Theme.textSecondary
            wrapMode: Text.Wrap
        }
        Basic.ScrollView {
            id: scroll
            objectName: "displaySettingsScroll"
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: availableWidth
            rightPadding: 12
            clip: true
            Basic.ScrollBar.horizontal.policy: Basic.ScrollBar.AlwaysOff
            Basic.ScrollBar.vertical: Components.AppScrollBar {}
            Loader {
                id: content
                objectName: "settingsCategoryContent"
                onLoaded: {
                    restore.stop()
                    page.scrollCategory = ""
                    scroll.contentItem.contentY = 0
                    if (page.positions[page.category] > 0) restore.restart()
                    else page.scrollCategory = page.category
                }
                width: Math.min(scroll.availableWidth, ["export", "report", "initialDisplay"].includes(page.category) ? 1500 : ["window", "services", "ai"].includes(page.category) ? 760 : 1000)
                sourceComponent: ({initialDisplay: initialDisplayPage, input: inputPage, privacy: privacyPage, colormap: colorsPage, window: windowsPage, crosshair: crosshairPage,
                    corners: cornersPage, scale: scalePage, measurement: measurementPage, roi: roiPage,
                    export: exportPage, report: reportPage, workspace: workspacePage, appearance: appearancePage, services: servicesPage, ai: aiPage, updates: updatesPage})[page.category]
            }
        }
    }
    Component {
        id: inputPage
        InputSettingsPage {
            shortcutFilter: page.shortcutFilter
            settingsController: page.settingsController
            resetHint: page.resetHint
            onResetShortcutsRequested: page.requestReset("shortcuts", qsTrId("input.shortcuts"))
        }
    }
    Component { id: initialDisplayPage; InitialDisplaySettings { settingsController: page.settingsController } }
    Component { id: privacyPage; PrivacySettingsPage { settingsController: page.settingsController } }
    Component { id: colorsPage; ColorMapsPage { settingsController: page.settingsController } }
    Component {
        id: windowsPage
        WindowTemplatesPage {
            settingsController: page.settingsController
            onRevealEditor: item => {
                const flick = scroll.contentItem
                const top = item.mapToItem(flick.contentItem, 0, 0).y
                flick.contentY = Math.max(0, Math.min(top, flick.contentHeight - flick.height))
            }
        }
    }
    Component { id: crosshairPage; CrosshairSettingsPage { settingsController: page.settingsController } }
    Component { id: cornersPage; CornerSettingsPage { settingsController: page.settingsController } }
    Component { id: scalePage; ScaleSettingsPage { settingsController: page.settingsController } }
    Component { id: measurementPage; MeasurementSettingsPage { settingsController: page.settingsController } }
    Component { id: servicesPage; ServiceToolsSettingsPage { settingsController: page.settingsController } }
    Component { id: aiPage; AiSettingsPage { settingsController: page.settingsController } }
    Component { id: roiPage; RoiSettingsPage { settingsController: page.settingsController } }
    Component { id: reportPage; ReportSettingsPage { settingsController: page.settingsController; settingsScroll: scroll.contentItem } }
    Component { id: exportPage; ExportSettingsPage { settingsController: page.settingsController; settingsScroll: scroll.contentItem } }
    Component { id: workspacePage; WorkspaceSettingsPage { settingsController: page.settingsController } }
    Component { id: appearancePage; AppearanceSettingsPage { settingsController: page.settingsController } }
    Component { id: updatesPage; UpdateSettingsPage { settingsController: page.settingsController } }
}
