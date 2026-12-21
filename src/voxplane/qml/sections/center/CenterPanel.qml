pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import 'viewportArea' as ViewportSection
import "../../theme"
import "../../components" as Components

Rectangle {
    id: centerPanel

    required property var workspaceController
    required property var panelController
    property var pacsController: null
    property var documentController: null
    property var settingsController: null
    // Loader recreates utility pages on every tab switch. Keep UI navigation
    // local to this window and out of the preference/workspace documents.
    readonly property var settingsNavigation: ({ positions: {}, query: "" })
    required property var viewportController
    required property var currentTabAllViewports
    property bool canMaximizeViewport: false
    property bool viewportMaximized: false
    signal toggleViewportMaximize()
    property string toolsPanelBackLabel: ""
    property bool toolsPanelVisible: false
    property bool toolsPanelCollapsed: false
    property bool canToggleToolsPanel: true
    signal toggleToolsPanel()
    readonly property var windowManager: workspaceController.windowManager ?? null

    readonly property var opening: workspaceController.activeLoadState
    readonly property int tabStripHeight: 40
    readonly property bool imageWorkspace: ["2d", "compare2d", "comparempr", "mpr", "cpr", "4d", "petctfusion"].includes(workspaceController.activeTabType)

    readonly property Item tabExportItem: workspaceLoader.item
    readonly property Item exportItem: workspaceLoader.item
        ? (workspaceLoader.item.activeExportItem !== undefined ? workspaceLoader.item.activeExportItem() : workspaceLoader.item) : null

    readonly property bool hasTabs:
        workspaceController.tabs.length > 0

    readonly property bool showTabStrip: hasTabs || (documentController?.closedTabCount ?? 0) > 0
        || (windowManager?.dragging ?? false)

    color: Theme.workspaceBackground
    radius: 8
    clip: true

    ColumnLayout {
        anchors.fill: parent
        spacing: 0
        visible: centerPanel.showTabStrip

        RowLayout {
            id: tabRow
            // Keep the three most common reading tabs reachable on a narrow screen.
            readonly property bool compactActions: centerPanel.width < 800
                && centerPanel.workspaceController.tabs.length >= 3
            spacing: compactActions ? 3 : 5
            Layout.fillWidth: true
            Layout.preferredHeight: 36
            Layout.minimumHeight: 36
            Layout.maximumHeight: 36
            // 标签栏与诊断视口属于不同层级，保留明确的背景间隔，
            // 避免两个 active 状态在交界处拼成同一条边框。
            Layout.bottomMargin: centerPanel.tabStripHeight - 36
            TabBarSection {
                Layout.fillWidth: true
                Layout.fillHeight: true
                workspaceController: centerPanel.workspaceController
                documentController: centerPanel.documentController
            }
            Components.AppButton {
                objectName: "openWorkspaceResults"
                visible: typeof appController !== "undefined" && !!appController.workspaceResults
                enabled: !(centerPanel.documentController?.restoring ?? false)
                compact: true
                minimumButtonWidth: 32
                Layout.preferredHeight: 32
                iconName: "cpr-results"
                text: tabRow.compactActions ? "" : qsTrId("inventory.entry")
                Accessible.name: qsTrId("inventory.title")
                hintText: Accessible.name
                onClicked: resultsDialog.active = true
            }
            Components.AppButton {
                id: maximizeButton
                objectName: "toggleViewportMaximize"
                visible: centerPanel.canMaximizeViewport
                Layout.preferredWidth: 36
                Layout.preferredHeight: 32
                minimumButtonWidth: 32
                compact: true
                iconName: "fullscreen"
                checked: centerPanel.viewportMaximized
                Accessible.name: qsTrId(centerPanel.viewportMaximized ? "reading.restoreViewport" : "reading.maximizeViewport")
                Accessible.description: Accessible.name + " (" + (typeof appController !== "undefined"
                    ? appController.shortcutController?.fixedBindings.find(item => item.action === "maximizeViewport")?.display ?? "" : "") + ")"
                onClicked: centerPanel.toggleViewportMaximize()
                Components.AppToolTip {
                    requested: maximizeButton.hovered || maximizeButton.visualFocus
                    text: maximizeButton.Accessible.description
                }
            }
            Components.AppButton {
                id: toolsPanelToggle
                objectName: "toggleRightPanel"
                visible: centerPanel.toolsPanelVisible
                enabled: centerPanel.canToggleToolsPanel
                Layout.preferredWidth: 32
                Layout.preferredHeight: 32
                minimumButtonWidth: 32
                compact: true
                iconName: centerPanel.toolsPanelCollapsed ? "chevron-left" : "chevron-right"
                Accessible.name: centerPanel.toolsPanelBackLabel || qsTrId(centerPanel.toolsPanelCollapsed ? "tools.expand" : "tools.collapse")
                Accessible.description: enabled ? Accessible.name : qsTrId("layout.expandNeedsSpace")
                onClicked: centerPanel.toggleToolsPanel()
                Components.AppToolTip {
                    requested: toolsPanelToggle.hovered || toolsPanelToggle.visualFocus
                    text: toolsPanelToggle.Accessible.description
                }
            }
            Components.AppButton {
                objectName: "showMainWindow"
                visible: centerPanel.workspaceController.detached === true
                Layout.preferredWidth: 36
                Layout.preferredHeight: 32
                compact: true
                iconName: "workspace"
                Accessible.name: qsTrId("tabs.showMain")
                onClicked: centerPanel.windowManager.showMainWindow()
                Components.AppToolTip { requested: (parent?.hovered ?? false); text: qsTrId("tabs.showMain") }
            }
        }

        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Loader {
                id: workspaceLoader
                objectName: "workspaceLoader"
                anchors.fill: parent
                asynchronous: true
                active: false
                property var loadedTab: null
                // Restore the model of each tab, but only mount the selected
                // page. This also avoids flashing intermediate studies.
                readonly property bool deferred: centerPanel.documentController?.deferWorkspacePage ?? false
                onDeferredChanged: if (!deferred && !active) Qt.callLater(loadCurrentTab)
                // An embedded VTK window can appear above an opaque QML cover.
                visible: status === Loader.Ready && !(centerPanel.opening?.snapshotPending
                    && ["3d", "mpr"].includes(centerPanel.workspaceController.activeTabType))
                onStatusChanged: {
                    const nativePresentation = centerPanel.workspaceController.activeTabType === "3d"
                        && centerPanel.viewportController?.loadState === "ready"
                    if (loadedTab && loadedTab === centerPanel.workspaceController.activeTab
                            && (status === Loader.Error || (status === Loader.Ready && !nativePresentation)))
                        centerPanel.windowManager?.pageReady(centerPanel.workspaceController.windowId,
                            centerPanel.workspaceController.activeTabId, status === Loader.Ready)
                }
                function openCurrentTab() {
                    // Cancel the previous incubation before selecting another component.
                    // Binding sourceComponent directly to activeTabType can briefly start
                    // loading the next page during the same active-tab signal delivery.
                    active = false
                    sourceComponent = null
                    source = ""
                    loadedTab = null
                    Qt.callLater(loadCurrentTab)
                }
                function loadCurrentTab() {
                    if (!centerPanel.hasTabs || deferred)
                        return
                    loadedTab = centerPanel.workspaceController.activeTab
                    const type = centerPanel.workspaceController.activeTabType
                    // Switching a partly built viewport can rebuild a Repeater
                    // during cancellation and crash Qt. Complete the page shell
                    // here. DICOM reads, reslicing and reconstruction stay on workers.
                    asynchronous = type === "pacs"
                    // URL sources defer compilation of utility pages and their
                    // dependencies until that page is actually opened.
                    if (type === "settings") {
                        setSource(Qt.resolvedUrl("../settings/SettingsPage.qml"), {
                            navigation: centerPanel.settingsNavigation,
                            pacsController: Qt.binding(() => centerPanel.pacsController),
                            settingsController: Qt.binding(() => centerPanel.settingsController),
                            workspaceController: Qt.binding(() => centerPanel.workspaceController)
                        })
                    } else if (type === "pacs") {
                        setSource(Qt.resolvedUrl("../pacs/PacsBrowser.qml"), {
                            pacsController: Qt.binding(() => centerPanel.pacsController),
                            workspaceController: Qt.binding(() => centerPanel.workspaceController)
                        })
                    } else if (type === "cpr") {
                        setSource(Qt.resolvedUrl("viewportArea/CprPage.qml"), {
                            controller: centerPanel.workspaceController.activeTab
                        })
                    } else if (type === "manual") {
                        setSource(Qt.resolvedUrl("../manual/OperationManual.qml"), {
                            controller: Qt.binding(() => centerPanel.workspaceController.manualController),
                            active: Qt.binding(() => centerPanel.workspaceController.activeTabType === "manual"
                                && workspaceLoader.status === Loader.Ready)
                        })
                    } else if (["compare2d", "mpr", "4d", "petctfusion"].includes(type)) {
                        // The retiring page must not rebuild its Repeater from
                        // the next tab's models while Loader is cancelling its
                        // incubation. Capture this page's owner and viewport set
                        // as initial properties; only its own selection stays live.
                        const tab = loadedTab
                        setSource(Qt.resolvedUrl("viewportArea/ViewportLayout.qml"), {
                            viewportController: Qt.binding(() => tab.activeViewport),
                            hasTabs: true,
                            tabType: type,
                            currentTabAllViewports: centerPanel.currentTabAllViewports.filter(
                                view => view?.setViewportSize !== undefined)
                        })
                    } else if (type === "montage" || type === "3d") {
                        // A window changes its active viewport before retiring
                        // this page. Follow only the page's original tab.
                        const tab = loadedTab
                        const page = type === "3d" ? "VolumeViewport.qml" : "MontageViewport.qml"
                        setSource(Qt.resolvedUrl("viewportArea/" + page), {
                            viewportController: Qt.binding(() => tab.activeViewport)
                        })
                    } else if (type === "tag" || type === "comparempr") {
                        sourceComponent = type === "tag" ? tagComponent : compareMprComponent
                    } else {
                        // A detached 2D grid can outlive this Loader's selection.
                        // Keep its live cell model attached to the tab that created it.
                        setSource(Qt.resolvedUrl("viewportArea/TwoDViewportLayout.qml"), {
                            tabController: loadedTab
                        })
                    }
                    active = true
                }
                Component.onCompleted: openCurrentTab()
                Connections {
                    target: workspaceLoader.item
                    ignoreUnknownSignals: true
                    function onViewportActivated(viewportId) {
                        const tab = workspaceLoader.loadedTab
                        if (tab && tab === centerPanel.workspaceController.activeTab)
                            tab.activateViewport(viewportId)
                    }
                    function onPresentationReady(success) {
                        const workspace = centerPanel.workspaceController
                        if (!workspaceLoader.loadedTab || workspaceLoader.loadedTab !== workspace.activeTab)
                            return
                        const manager = centerPanel.windowManager
                        const windowId = workspace.windowId
                        const tabId = workspace.activeTabId
                        Qt.callLater(() => manager?.pageReady(windowId, tabId, success))
                    }
                }
                Connections {
                    target: centerPanel.workspaceController
                    function onActiveTabChanged() { workspaceLoader.openCurrentTab() }
                }
            }
            WorkspaceLoadingState {
                anchors.fill: parent
                activityKey: centerPanel.workspaceController.activeTabId
                recovery: allowClose && workspaceLoader.status === Loader.Ready
                    && centerPanel.opening?.status === "error" ? centerPanel.opening.recovery : ({})
                onAlternateRequested: target => centerPanel.opening?.openAlternateImage(target)
                onSeriesRequested: uid => centerPanel.opening?.openAlternateSeries(uid)
                allowRetry: workspaceLoader.status === Loader.Ready
                    && centerPanel.workspaceController.activeTabType === "3d"
                    && (centerPanel.workspaceController.activeViewport?.canRetryFusion
                        ?? centerPanel.workspaceController.activeViewport?.canRetryVolume ?? false)
                onRetryRequested: centerPanel.workspaceController.retryActiveTab()
                allowClose: !(centerPanel.documentController?.restoring ?? false)
                visible: centerPanel.hasTabs && (workspaceLoader.status !== Loader.Ready
                    || centerPanel.opening?.status === "loading" || centerPanel.opening?.status === "error")
                loading: workspaceLoader.status !== Loader.Error && centerPanel.opening?.status !== "error"
                message: workspaceLoader.status === Loader.Error ? qsTrId("text.0898")
                    : centerPanel.opening?.status === "error" ? centerPanel.opening.errorMessage
                    : workspaceLoader.status !== Loader.Ready ? qsTrId("text.0895")
                    : (centerPanel.opening?.message ?? qsTrId("text.0439"))
                onCloseRequested: centerPanel.workspaceController.closeTab(centerPanel.workspaceController.activeTabId)
            }
        }

    }

    Component {
        id: tagComponent
        TagPanel {
            active: workspaceLoader.status === Loader.Ready
            tagController: workspaceLoader.loadedTab
                ? workspaceLoader.loadedTab.tagController
                : null
        }
    }

    Component {
        id: compareMprComponent
        ViewportSection.CompareMprViewportLayout { tabController: workspaceLoader.loadedTab }
    }

    Loader {
        id: resultsDialog
        active: false
        sourceComponent: WorkspaceResultsDialog {
            controller: appController.workspaceResults
            nativePopup: centerPanel.workspaceController.activeTabType === "3d"
                || centerPanel.workspaceController.activeTab?.mprLayout?.layout === "quad"
            onClosed: resultsDialog.active = false
        }
        onLoaded: item.open()
    }

    WorkspaceEmptyState {
        anchors.fill: parent
        anchors.topMargin: centerPanel.showTabStrip ? centerPanel.tabStripHeight : 0
        visible: !centerPanel.hasTabs
        documentController: centerPanel.documentController
        panelController: centerPanel.panelController
        pacsController: centerPanel.pacsController
        workspaceController: centerPanel.workspaceController
    }
}
