pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as Basic
import "../../components" as Components
import "../../theme"

Components.AppDialog {
    id: dialog
    required property var controller
    property bool nativePopup: false
    readonly property var report: controller.report
    readonly property var preview: report.previewController
    readonly property var records: controller.rows
    readonly property var selected: controller.selectedIds
    readonly property var selectedKeys: new Set(selected)
    readonly property bool narrow: width < 740
    readonly property var listed: {
        const rows = records.filter(r => (series.currentIndex <= 0 || r.series === series.currentText)
            && (kind.currentIndex <= 0 || r.kind === kind.currentText)
            && (status.currentIndex <= 0 || r.status === status.currentText))
        if (sort.checked)
            rows.sort((a, b) => a.series.localeCompare(b.series) || a.kind.localeCompare(b.kind))
        return rows
    }
    readonly property var eligible: listed.filter(r => r.state === "ready")
    readonly property var masks: eligible.filter(r => r.canBatch)
    readonly property bool offersBatch: masks.length > 0
    readonly property bool onlyMasks: selected.length > 0
        && masks.filter(r => selectedKeys.has(r.key)).length === selected.length
    readonly property string batchHint: qsTrId(!selected.length ? "inventory.batchSelect"
        : onlyMasks ? "inventory.batchHint" : "inventory.batchOnly")
    objectName: "workspaceResultsDialog"
    parent: Basic.Overlay.overlay
    anchors.centerIn: parent
    popupType: nativePopup ? Basic.Popup.Window : Basic.Popup.Item
    width: Math.min(970, (parent?.width ?? 970) - 24)
    height: Math.min(750, (parent?.height ?? 750) - 24)
    title: qsTrId("inventory.title")
    titleIcon: "cpr-results"
    defaultButton: null

    function resetFilters() {
        series.currentIndex = kind.currentIndex = status.currentIndex = 0
    }
    function refresh() {
        controller.refresh(["study", "tab", "open", "workspace"][scope.currentIndex])
        resetFilters()
    }
    function selectEligible() {
        controller.select(eligible.map(r => r.key))
    }
    function handleSelectionShortcut(event) {
        if (!event.matches(StandardKey.SelectAll))
            return
        event.accepted = true
        if (dialog.activeFocus && list.visible && list.enabled && !event.isAutoRepeat
                && !scope.popup.visible && !series.popup.visible && !kind.popup.visible && !status.popup.visible)
            selectEligible()
    }
    onOpened: {
        scope.currentIndex = appController.workspaceController.activeViewport ? 0 : 3
        refresh()
        scope.forceActiveFocus()
    }
    onClosed: controller.release()

    component ResultChoice: Components.AppComboBox {
        // Handle Select All before ComboBox type-ahead can change the scope
        // or expand a filter to a translated option starting with "A".
        Keys.priority: Keys.BeforeItem
        Keys.onPressed: event => dialog.handleSelectionShortcut(event)
    }
    component Filter: ResultChoice {
        required property string field
        required property string caption
        Layout.fillWidth: true
        minimumPopupWidth: 195
        model: [caption].concat([...new Set(dialog.records.map(row => row[field]))])
        Accessible.name: caption
        // Never keep an invisible export target or silently reselect it on reset.
        onActivated: {
            const visibleKeys = new Set(dialog.listed.map(r => r.key))
            dialog.controller.select(dialog.selected.filter(key => visibleKeys.has(key)))
        }
    }
    component Label: Text {
        color: Theme.textSecondary
        font.pixelSize: 13
        textFormat: Text.PlainText
        elide: Text.ElideRight
    }

    contentItem: ColumnLayout {
        spacing: 10
        Keys.onPressed: event => dialog.handleSelectionShortcut(event)
        GridLayout {
            visible: !dialog.preview.ready
            enabled: !dialog.report.busy
            Layout.fillWidth: true
            columns: dialog.narrow ? 2 : 4
            columnSpacing: 8
            rowSpacing: 8
            ResultChoice {
                id: scope
                objectName: "workspaceResultsScope"
                Layout.fillWidth: true
                Layout.preferredWidth: 270
                minimumPopupWidth: 295
                Accessible.name: qsTrId("inventory.scope")
                model: [qsTrId("report.currentStudy"), qsTrId("report.currentTab"),
                        qsTrId("inventory.open"), qsTrId("inventory.workspace")]
                onActivated: dialog.refresh()
            }
            Filter {
                id: series
                objectName: "workspaceResultsSeries"
                caption: qsTrId("inventory.series")
                field: "series"
            }
            Filter {
                id: kind
                objectName: "workspaceResultsKind"
                caption: qsTrId("inventory.type")
                field: "kind"
            }
            Filter {
                id: status
                objectName: "workspaceResultsStatus"
                caption: qsTrId("inventory.status")
                field: "status"
            }
        }
        RowLayout {
            visible: !dialog.preview.ready
            enabled: !dialog.report.busy
            Layout.fillWidth: true
            Components.AppButton {
                objectName: "workspaceResultsSelectAll"
                text: qsTrId("inventory.select")
                enabled: dialog.eligible.length > 0
                compact: true
                onClicked: dialog.selectEligible()
            }
            Components.AppButton {
                objectName: "workspaceResultsSelectCT"
                visible: dialog.offersBatch && dialog.masks.length !== dialog.eligible.length
                text: qsTrId("inventory.selectCT")
                compact: true
                onClicked: dialog.controller.select(dialog.masks.map(r => r.key))
            }
            Components.AppButton {
                text: qsTrId("inventory.clear")
                compact: true
                enabled: dialog.selected.length > 0
                onClicked: dialog.controller.select([])
            }
            Item { Layout.fillWidth: true }
            Components.AppCheckBox {
                id: sort
                objectName: "workspaceResultsSort"
                text: qsTrId("inventory.sort")
            }
            Components.AppButton {
                objectName: "workspaceResultsRefresh"
                compact: true
                text: qsTrId("inventory.refresh")
                onClicked: dialog.refresh()
            }
        }
        ListView {
            id: list
            objectName: "workspaceResultsList"
            visible: !dialog.preview.ready
            enabled: !dialog.report.busy
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            spacing: 6
            model: dialog.listed
            boundsBehavior: Flickable.StopAtBounds
            Basic.ScrollBar.vertical: Components.AppScrollBar {}
            delegate: Rectangle {
                id: row
                required property var modelData
                readonly property bool selected: dialog.selectedKeys.has(modelData.key)
                property bool expanded: false
                width: list.width - 12
                height: layout.implicitHeight + 16
                radius: 5
                color: selected ? (rowHit.containsMouse ? Theme.selectionHover : Theme.selectionBackground)
                    : rowHit.containsMouse ? Theme.cardBackgroundHover : Theme.cardBackground
                border.color: selected ? Theme.selectionBorder : Theme.borderDefault
                // Behind the actual controls so Locate, Details and the checkbox get
                // their own click. Leave the checkbox as the single keyboard stop.
                MouseArea {
                    id: rowHit
                    anchors.fill: parent
                    enabled: check.enabled
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: {
                        check.forceActiveFocus(Qt.MouseFocusReason)
                        check.click()
                    }
                }
                ColumnLayout {
                    id: layout
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 8
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Components.AppCheckBox {
                            id: check
                            objectName: "workspaceResultSelect-" + row.modelData.key
                            checked: row.selected
                            enabled: row.modelData.state === "ready"
                            Accessible.name: row.modelData.title + " " + row.modelData.location
                            Accessible.description: row.modelData.value + " " + row.modelData.status
                            onToggled: dialog.controller.select(checked ? dialog.selected.concat([row.modelData.key])
                                : dialog.selected.filter(id => id !== row.modelData.key))
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            spacing: 4
                            Label {
                                objectName: "workspaceResultTitle-" + row.modelData.key
                                Layout.fillWidth: true
                                color: Theme.textPrimary
                                font.weight: Font.DemiBold
                                text: row.modelData.title
                            }
                            Label {
                                Layout.fillWidth: true
                                visible: !!text
                                text: row.modelData.value
                                color: Theme.textPrimary
                                wrapMode: Text.Wrap
                            }
                            Label {
                                Layout.fillWidth: true
                                font.pixelSize: 12
                                text: row.modelData.location
                                wrapMode: Text.Wrap
                            }
                        }
                        Label {
                            objectName: "workspaceResultStatus-" + row.modelData.key
                            text: row.modelData.status
                            color: row.modelData.state === "ready" ? Theme.primaryColor : Theme.textSecondary
                            Layout.maximumWidth: dialog.narrow ? 90 : 145
                            wrapMode: Text.Wrap
                        }
                        Components.AppButton {
                            objectName: "workspaceResultLocate-" + row.modelData.key
                            compact: true
                            readonly property bool missing: row.modelData.state === "missing"
                            text: missing ? qsTrId("inventory.relink") : qsTrId("inventory.locate")
                            hintText: missing ? qsTrId("inventory.relinkHelp") : row.modelData.location
                            enabled: !["ambiguous", "draft"].includes(row.modelData.state)
                            onClicked: {
                                if (missing) {
                                    dialog.close()
                                    appController.workspaceDocumentController.open()
                                } else if (dialog.controller.locate(row.modelData.key)) {
                                    dialog.close()
                                }
                            }
                        }
                        Components.AppButton {
                            objectName: "workspaceResultDetails-" + row.modelData.key
                            compact: true
                            iconName: row.expanded ? "chevron-up" : "chevron-down"
                            minimumButtonWidth: 30
                            Accessible.name: qsTrId("inventory.details")
                            hintText: Accessible.name
                            onClicked: row.expanded = !row.expanded
                        }
                    }
                    Label {
                        visible: row.expanded
                        Layout.fillWidth: true
                        Layout.leftMargin: 34
                        text: row.modelData.details
                        wrapMode: Text.WrapAnywhere
                        font.pixelSize: 12
                        Accessible.name: text
                    }
                }
            }
            ColumnLayout {
                anchors.centerIn: parent
                width: parent.width * .8
                visible: list.count === 0
                spacing: 12
                Label {
                    objectName: "workspaceResultsEmpty"
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignHCenter
                    text: qsTrId(dialog.records.length ? "inventory.noMatch" : scope.currentIndex === 3
                        ? "inventory.emptyWorkspace" : "inventory.noResults")
                    wrapMode: Text.Wrap
                }
                Components.AppButton {
                    objectName: "workspaceResultsExpandScope"
                    Layout.alignment: Qt.AlignHCenter
                    visible: dialog.records.length > 0 || scope.currentIndex !== 3
                    text: qsTrId(dialog.records.length ? "inventory.resetFilters" : "inventory.workspace")
                    onClicked: {
                        if (dialog.records.length) {
                            dialog.resetFilters()
                        } else {
                            scope.currentIndex = 3
                            dialog.refresh()
                        }
                    }
                }
            }
        }
        Basic.ScrollView {
            id: pages
            objectName: "workspaceResultPreviewPages"
            visible: dialog.preview.ready
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: availableWidth
            clip: true
            Column {
                width: pages.availableWidth
                spacing: 8
                Repeater {
                    model: dialog.preview.pages
                    delegate: Image {
                        required property string modelData
                        width: pages.availableWidth
                        height: width * sourceSize.height / Math.max(1, sourceSize.width)
                        source: modelData
                        fillMode: Image.PreserveAspectFit
                        cache: false
                    }
                }
            }
        }
        Label {
            objectName: "workspaceResultExclusions"
            Layout.fillWidth: true
            visible: !dialog.preview.ready && !!dialog.controller.exclusions
            text: qsTrId("inventory.excludeScope") + "   " + dialog.controller.exclusions
            wrapMode: Text.Wrap
        }
        Label {
            Layout.fillWidth: true
            visible: !dialog.preview.ready && dialog.offersBatch
            text: dialog.batchHint
            wrapMode: Text.Wrap
        }
        Label {
            objectName: "workspaceResultFeedback"
            Layout.fillWidth: true
            text: dialog.controller.error || dialog.preview.error || dialog.report.message || qsTrId("inventory.privacy")
            color: dialog.controller.error || dialog.preview.error || dialog.report.isError
                ? Theme.dangerColor : Theme.textSecondary
            wrapMode: Text.Wrap
            maximumLineCount: 3
        }
        GridLayout {
            Layout.fillWidth: true
            columns: dialog.narrow ? 3 : 6
            columnSpacing: 8
            rowSpacing: 8
            Label {
                objectName: "workspaceResultCount"
                text: qsTrId("inventory.selected") + " " + dialog.selected.length + " / " + dialog.listed.length
                color: Theme.textPrimary
            }
            Components.AppCheckBox {
                id: images
                visible: !dialog.preview.ready
                enabled: !dialog.report.busy
                objectName: "workspaceResultImages"
                text: qsTrId("inventory.pdfImages")
                Layout.columnSpan: dialog.narrow ? 2 : 1
            }
            Item { Layout.fillWidth: true; visible: !dialog.narrow }
            Components.AppButton {
                objectName: "workspaceResultsBatch"
                visible: !dialog.preview.ready && dialog.offersBatch
                enabled: dialog.onlyMasks && !dialog.report.busy && !appController.ctBatchController?.busy
                hintText: dialog.batchHint
                text: qsTrId("inventory.batch")
                onClicked: if (dialog.controller.requestBatch()) dialog.close()
            }
            Components.AppButton {
                objectName: "workspaceResultsCsv"
                text: qsTrId("inventory.csv")
                enabled: !dialog.report.busy && dialog.selected.length > 0
                onClicked: dialog.controller.saveCsv()
            }
            Components.AppButton {
                objectName: "workspaceResultsPreview"
                visible: !dialog.preview.ready
                enabled: !dialog.report.busy && dialog.selected.length > 0
                actionRole: "primary"
                text: qsTrId("inventory.preview")
                onClicked: dialog.controller.preview(images.checked)
            }
            Components.AppButton {
                visible: dialog.preview.ready
                enabled: !dialog.report.busy
                text: qsTrId("report.edit")
                onClicked: dialog.preview.clear()
            }
            Components.AppButton {
                visible: dialog.preview.ready
                objectName: "workspaceResultsSavePdf"
                enabled: !dialog.report.busy
                actionRole: "primary"
                text: qsTrId("report.savePdf")
                onClicked: if (dialog.preview.save()) dialog.close()
            }
        }
    }
}
