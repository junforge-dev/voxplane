pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as Basic
import QtQuick.Layouts
import QtQuick.Window
import "../../../components/ScrollFocus.js" as ScrollFocus
import "../../../components" as Components
import "../../../theme"

ColumnLayout {
    id: panel
    objectName: "ctTaskPanel"
    required property var analysis
    required property var tab
    required property var settings
    readonly property bool aiEnabled: settings?.values.services.aiEnabled ?? false
    readonly property var catalog: analysis?.taskCatalog ?? []
    // Results are scoped to the source and phase currently displayed.
    readonly property var context: [analysis?.revision, tab?.analysisSourceRevision, tab?.voiController?.phaseIndex, tab?.voiController?.selectedId,
                                    tab?.activeViewport?.imageSource]
    readonly property var states: {
        const dep = [context, analysis?.activeTool, analysis?.statusMessage]
        return analysis && tab ? analysis.taskStates(tab) : ({})
    }
    readonly property var resultTasks: {
        if (aiEnabled) return catalog
        if (playingPhases) return []
        const dep = context
        return catalog.filter(t => tab && analysis.runsFor(tab, t.id).length > 0)
    }
    onResultTasksChanged: {
        if (!playingPhases && !resultTasks.some(t => t.id === task)) task = resultTasks[0]?.id ?? ""
    }
    property string returnTask: ""
    onReturnTaskChanged: if (returnTask) task = returnTask
    property var selected: []
    property string task: returnTask || resultTasks[0]?.id || ""
    // Only a stopped phase has a reviewable result. Do not rebuild the history
    // and candidate controls on every playback tick.
    readonly property var runs: {
        if (playingPhases) return []
        const dep = context
        return task && tab ? analysis.runsFor(tab, task) : []
    }
    readonly property var report: {
        if (playingPhases) return ({})
        const dep = context
        return task && tab ? analysis.resultFor(tab, task) : ({})
    }
    readonly property var rows: report.lesions ?? report.candidates ?? []
    function chooseLesion(index) {
        if (index < 0 || index >= rows.length) return
        scroll.holdReviewPosition()
        analysis.locateLesion(tab, task, index)
    }
    readonly property int lesionIndex: report.lesionIndex ?? 0
    readonly property var lesion: rows[lesionIndex] ?? ({})
    readonly property var renalMask: task === "renalCysts" && lesion.id
        ? (tab?.voiController?.items ?? []).find(r => r.id === lesion.id) : null
    readonly property bool missingMask: task === "renalCysts" && !!lesion.id && !renalMask
    property string notice: ""
    readonly property string activeTool: analysis?.activeTool ?? ""
    readonly property bool busy: activeTool !== ""
    // Installation checks touch the filesystem. Refresh on preparation changes and
    // opt-in, independently of viewport, phase and progress notifications.
    readonly property var installations: {
        const dependency = analysis?.preparingPackage
        const state = {}
        if (aiEnabled)
            for (const entry of catalog) state[entry.tool] = analysis.installationState(entry.tool)
        return state
    }
    readonly property bool playingPhases: !!tab?.playing && tab.playbackMode === "phase"
    readonly property var failedTasks: !aiEnabled || playingPhases ? []
        : catalog.filter(t => states[t.id]?.state === "failed" && states[t.id].message)
    readonly property bool ownsJob: busy && !playingPhases
        && Object.values(states).some(s => ["queued", "installing", "running"].includes(s.state))
    readonly property bool canStart: {
        const dep = [context, tab?.voiController?.selected, tab?.activeViewport?.loadState]
        return !busy && !playingPhases && !appController.localSegmentationController?.busy && !!tab && analysis.canAnalyzeNow(tab)
    }
    readonly property var retryTasks: selected.filter(id => ["failed", "cancelled"].includes(states[id]?.state))
    readonly property var nextTasks: retryTasks.length ? retryTasks : selected
    readonly property bool rerun: selected.length > 0 && selected.every(id => states[id]?.state === "completed")
    readonly property var pendingModels: catalog.filter(t => nextTasks.includes(t.id) && installations[t.tool] !== "ready")
    function runCaption(run) {
        const stamp = new Date(run.completed)
        const time = isNaN(stamp.getTime()) ? run.completed : Qt.formatDateTime(stamp, "yyyy-MM-dd HH:mm:ss")
        return [time, run.id.slice(0, 8)].filter(Boolean).join(" · ")
    }
    signal backRequested()
    signal editRequested()
    signal radiomicsRequested()
    // A rerun can select a different result between pointer press and release.
    // Only change this token when the target changes, not on progress updates.
    readonly property string runKey: report.runId ?? (report.completed ? "legacy:" + report.series + ":" + report.phase : "")
    readonly property var reviewTarget: [tab, task, runKey, lesionIndex]
    onReviewTargetChanged: {
        notice = ""
        for (const control of [runPicker, lesionPicker, reviewPicker])
            if (control?.popup.visible) control.popup.close()
    }
    spacing: 6

    // Reserve the same line height for Latin and taller fallback glyphs.
    FontMetrics { id: noteMetrics; font: sourceLabel.font }
    readonly property int noteHeight: Math.ceil(Math.max(noteMetrics.height, sourceLabel.font.pixelSize * 1.5))

    component Note: Text {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        color: Theme.textSecondary
        font.pixelSize: 12
    }
    component ReviewNote: Note {
        // Keep the buttons below the text in place without measuring every
        // stored result. Longer translations may still grow to show all values.
        required property int reservedLines
        Layout.preferredHeight: Math.max(implicitHeight, reservedLines * panel.noteHeight)
    }
    component HistoryPicker: Components.AppComboBox {
        id: picker
        Layout.fillWidth: true
        minimumPopupWidth: 300
        popup.x: picker.width - picker.popup.width
        // Reserve space for the longest choice, so changing tasks or runs
        // never pushes the next review control out from under the pointer.
        FontMetrics { id: metrics; font: picker.font }
        readonly property bool needsTwoLines: model?.some(title => metrics.advanceWidth(title) > availableWidth) ?? false
        Layout.preferredHeight: needsTwoLines ? Math.max(implicitHeight, 2 * Math.ceil(metrics.height) + 8) : implicitHeight
        contentItem: Text {
            text: picker.displayText
            textFormat: Text.PlainText
            color: picker.enabled ? Theme.textPrimary : Theme.textDisabled
            font: picker.font
            verticalAlignment: Text.AlignVCenter
            wrapMode: Text.Wrap
            maximumLineCount: 2
            elide: Text.ElideRight
        }
    }
    component Button: Components.AppButton {
        compact: true
        Layout.fillWidth: true
    }
    component LesionButton: Button {
        property var targetAtPress
        signal apply()
        onPressed: targetAtPress = panel.reviewTarget
        onClicked: if (targetAtPress === panel.reviewTarget) apply()
    }
    RowLayout {
        Layout.fillWidth: true
        Note { text: qsTrId("ctAi.workspace"); color: Theme.textPrimary; font.bold: true; font.pixelSize: 15 }
        Components.AppButton {
            objectName: "ctAiBack"
            compact: true
            text: qsTrId("ctAi.back")
            onClicked: panel.backRequested()
        }
    }
    Flickable {
        id: scroll
        objectName: "ctAiTaskScroll"
        Layout.fillWidth: true
        Layout.minimumHeight: 0
        Layout.fillHeight: true
        clip: true
        contentWidth: width
        // Removing a warning or switching to an empty run can shorten the
        // scroll range during the click. Preserve only the offset in use.
        property real reviewOffset: 0
        function holdReviewPosition() { reviewOffset = Math.max(0, contentY) }
        contentHeight: Math.max(body.implicitHeight, reviewOffset > 0 ? height + reviewOffset : 0)
        onContentYChanged: if (contentY < reviewOffset) reviewOffset = Math.max(0, contentY)
        onHeightChanged: reviewOffset = 0
        onWidthChanged: reviewOffset = 0
        readonly property int reviewPhase: panel.tab?.voiController?.phaseIndex ?? -1
        onReviewPhaseChanged: reviewOffset = 0
        Connections {
            target: panel
            function onTabChanged() { scroll.reviewOffset = 0 }
            function onTaskChanged() { scroll.reviewOffset = 0 }
        }
        boundsBehavior: Flickable.StopAtBounds
        Basic.ScrollBar.vertical: Components.AppScrollBar {}
        Connections {
            target: panel.Window.window
            function onActiveFocusItemChanged() {
                ScrollFocus.revealFocused(scroll, panel.Window.window?.activeFocusItem)
            }
        }
        ColumnLayout {
            id: body
            width: Math.max(0, scroll.width - 9)
            spacing: 6
            Note {
                id: sourceLabel
                objectName: "ctAiSource"
                // Keep the source row while a 4D phase is only partially rendered.
                // Never show a previous phase as the current analysis target.
                visible: panel.playingPhases || panel.aiEnabled || panel.resultTasks.length > 0
                Layout.preferredHeight: panel.noteHeight
                verticalAlignment: Text.AlignVCenter
                wrapMode: Text.NoWrap
                elide: Text.ElideMiddle
                property int identityRevision: 0
                Connections {
                    target: appController.workspaceController
                    function onTabPresentationChanged() { sourceLabel.identityRevision++ }
                }
                text: {
                    if (panel.playingPhases) return qsTrId("tools.pauseFirst")
                    const dep = [panel.context, identityRevision]
                    return (panel.tab && panel.analysis.sourceTitle(panel.tab)) || qsTrId("ctAi.waitingForImages")
                }
                HoverHandler { id: sourceHover }
                Components.AppToolTip {
                    objectName: "ctAiSourceTip"
                    requested: sourceLabel.truncated && sourceHover.hovered
                    text: sourceLabel.text
                }
            }
            Note {
                objectName: "ctAiOptInHelp"
                visible: !panel.aiEnabled
                text: qsTrId("ctAi.optInHelp")
            }
            Button {
                objectName: "ctAiEnable"
                visible: !panel.aiEnabled
                text: qsTrId("ctAi.enable")
                onClicked: panel.settings.setValue("services", "aiEnabled", true)
            }
            Repeater {
                model: panel.aiEnabled ? panel.catalog : []
                delegate: ColumnLayout {
                    id: card
                    required property var modelData
                    readonly property var status: panel.playingPhases ? ({}) : panel.states[modelData.id] ?? ({})
                    readonly property string installation: panel.installations[modelData.tool] ?? ""
                    Layout.fillWidth: true
                    spacing: 1
                    Components.AppCheckBox {
                        id: taskChoice
                        objectName: "ctAiTask_" + card.modelData.id
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        wrapLabel: true
                        enabled: !panel.busy && card.installation !== "unsupported"
                        text: qsTrId(card.modelData.titleId)
                        Accessible.description: qsTrId(card.modelData.descriptionId)
                        Components.AppToolTip {
                            // Closing a separate popup window can restore focus to the
                            // previous task while Tab is already moving to the next one.
                            popupType: Basic.Popup.Item
                            requested: taskChoice.hovered || taskChoice.visualFocus
                            text: taskChoice.Accessible.description
                        }
                        checked: panel.selected.includes(card.modelData.id)
                        onClicked: {
                            if (checked) {
                                panel.selected = [...panel.selected, card.modelData.id]
                                panel.task = card.modelData.id
                            } else panel.selected = panel.selected.filter(id => id !== card.modelData.id)
                        }
                    }
                    Note {
                        id: taskStatus
                        objectName: "ctAiState_" + card.modelData.id
                        Layout.leftMargin: 4
                        maximumLineCount: 1
                        elide: Text.ElideRight
                        text: [card.status.state ? qsTrId("ctAi.state." + card.status.state)
                                   : qsTrId(card.installation === "ready" ? "ctAi.installed"
                                       : card.installation === "unsupported" ? "ctAi.unsupported" : "ai.notInstalled"),
                               card.status.state === "failed" ? card.status.message : ""].filter(Boolean).join(" · ")
                        HoverHandler { id: stateHover }
                        Components.AppToolTip {
                            requested: taskStatus.truncated && stateHover.hovered
                            text: taskStatus.text
                        }
                    }
                }
            }
            Note { visible: panel.resultTasks.length > 0; text: qsTrId("ctAi.results"); font.bold: true; color: Theme.textPrimary }
            HistoryPicker {
                objectName: "ctAiResultsTask"
                visible: panel.resultTasks.length > 0
                Accessible.name: qsTrId("ctAi.results")
                model: panel.resultTasks.map(t => qsTrId(t.titleId))
                currentIndex: panel.resultTasks.findIndex(t => t.id === panel.task)
                onActivated: i => panel.task = panel.resultTasks[i].id
            }
            HistoryPicker {
                id: runPicker
                objectName: "ctAiRuns"
                visible: panel.runs.length > 0
                Accessible.name: qsTrId("ctAi.savedRun")
                model: panel.runs.map(r => panel.runCaption(r))
                currentIndex: Math.max(0, panel.runs.findIndex(r => r.id === (panel.report.runId ?? "legacy")))
                onActivated: i => {
                    scroll.holdReviewPosition()
                    panel.notice = ""
                    panel.analysis.selectRun(panel.tab, panel.task, panel.runs[i].id)
                }
            }
            ReviewNote {
                objectName: "ctAiResultSummary"
                visible: !panel.playingPhases && panel.resultTasks.length > 0
                reservedLines: panel.runs.length > 1 ? 2 : 1
                text: panel.report.completed ? [qsTrId("ctAi.model." + panel.task), panel.report.bundle_version ?? panel.report.version,
                    panel.report.device, qsTrId("ctAi.lesionCount").replace("{count}", String(panel.rows.length))].filter(Boolean).join(" · ")
                    : qsTrId("ctAi.noRuns")
            }
            ColumnLayout {
                visible: panel.rows.length > 0
                Layout.fillWidth: true
                spacing: 5
                Components.AppComboBox {
                    id: lesionPicker
                    objectName: "ctAnalysisRows"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    model: panel.rows.map((r, i) => "#" + (r.number ?? i + 1)
                        + (r.side ? " · " + qsTrId("ctAi.side." + r.side) : "")
                        + (r.score !== undefined ? " · " + qsTrId("ctAi.score") + " " + Number(r.score).toFixed(3) : ""))
                    currentIndex: panel.lesionIndex
                    onActivated: i => panel.chooseLesion(i)
                }
                ReviewNote {
                    objectName: "ctAiLesionGeometry"
                    // Renal findings include a translated qualifier and a volume alongside LPS.
                    reservedLines: panel.rows.length > 1 || panel.runs.length > 1
                        ? (panel.task === "renalCysts" ? 3 : 2) : 1
                    readonly property var center: panel.lesion.center_lps_mm ?? []
                    readonly property string geometry: [center.length === 3
                        ? "LPS (mm)  " + center.map(v => Number(v).toFixed(1)).join(", ") : "",
                        panel.lesion.volume_ml !== undefined ? Number(panel.lesion.volume_ml).toPrecision(3) + " mL" : ""]
                        .filter(Boolean).join(" · ")
                    text: panel.task === "renalCysts" && geometry
                        ? qsTrId("ctAi.originalEstimate").replace("{geometry}", geometry) : geometry
                    visible: !!text
                }
                RowLayout {
                    Layout.fillWidth: true
                    // A single finding still needs the same row when another
                    // run has several. Both buttons are disabled in that case.
                    visible: panel.runs.some(run => run.findingCount > 1)
                    LesionButton {
                        objectName: "ctAiPrevious"
                        text: qsTrId("ctAi.previous")
                        enabled: panel.lesionIndex > 0
                        onApply: panel.chooseLesion(panel.lesionIndex - 1)
                    }
                    LesionButton {
                        objectName: "ctAiNext"
                        text: qsTrId("ctAi.next")
                        enabled: panel.lesionIndex + 1 < panel.rows.length
                        onApply: panel.chooseLesion(panel.lesionIndex + 1)
                    }
                }
                Components.AppCheckBox {
                    objectName: "ctAiShowMask"
                    // Removing a mask leaves its finding and review in place.
                    visible: panel.task === "renalCysts"
                    enabled: !!panel.renalMask
                    Layout.fillWidth: true
                    text: qsTrId("ctAi.showMask")
                    checked: !!panel.renalMask?.visible && !!panel.tab?.voiController?.enabled
                    property var targetAtPress
                    onPressed: targetAtPress = panel.reviewTarget
                    nextCheckState: () => targetAtPress !== panel.reviewTarget ? checkState
                        : checked ? Qt.Unchecked : Qt.Checked
                    onClicked: if (targetAtPress === panel.reviewTarget)
                        panel.analysis.setLesionVisible(panel.tab, panel.task, panel.lesionIndex, checked)
                }
                Components.AppComboBox {
                    id: reviewPicker
                    objectName: "ctAiReview"
                    Layout.fillWidth: true
                    readonly property var choices: ["pending", "accepted", "dismissed"]
                    model: choices.map(s => qsTrId("ctAi." + s))
                    currentIndex: choices.indexOf(panel.lesion.review ?? "pending")
                    onActivated: i => panel.analysis.reviewLesion(panel.tab, panel.task, panel.lesionIndex, choices[i])
                }
                RowLayout {
                    Layout.fillWidth: true
                    LesionButton {
                        objectName: "ctAiLocate"
                        text: qsTrId("ctAi.locate")
                        onApply: panel.analysis.locateLesion(panel.tab, panel.task, panel.lesionIndex)
                    }
                    LesionButton {
                        objectName: "ctAiEditCandidate"
                        enabled: !panel.missingMask
                        text: qsTrId("ctAi.drawLesion")
                        onApply: {
                            if (panel.analysis.editLesion(panel.tab, panel.task, panel.lesionIndex)) panel.editRequested()
                            else panel.notice = qsTrId("ctAi.waitForSlice")
                        }
                    }
                }
                LesionButton {
                    objectName: "ctAiLesionRadiomics"
                    enabled: !panel.missingMask
                    text: qsTrId("ctAi.radiomics")
                    onApply: {
                        if (panel.analysis.selectLesionMask(panel.tab, panel.task, panel.lesionIndex)) panel.radiomicsRequested()
                        else panel.notice = qsTrId(panel.analysis.canAnalyzeNow(panel.tab) ? "ctAi.editMaskFirst" : "ctAi.waitForSlice")
                    }
                }
                LesionButton {
                    objectName: "ctAiHideBox"
                    visible: panel.task === "nodules"
                    text: qsTrId("ctAi.hideBox")
                    onApply: panel.analysis.hideBox(panel.tab)
                }
                Note {
                    objectName: "ctAiLesionNotice"
                    visible: !!text
                    text: panel.missingMask ? qsTrId("ctAi.missingRenalMask") : panel.notice
                }
            }
            // A later task can replace the footer message. Keep complete
            // diagnostics in the scrollable area, below all interactive rows.
            Note {
                objectName: "ctAiFailureDetails"
                visible: !!text
                text: panel.failedTasks.map(t => qsTrId(t.titleId) + " · " + panel.states[t.id].message).join("\n")
            }
        }
    }
    // Progress belongs with the action. Inserting status rows between the
    // task list and the result pickers moves those pickers under the pointer.
    Note {
        id: statusLabel
        objectName: "ctAnalysisStatus"
        readonly property bool ownsMessage: {
            const dep = [panel.context, panel.analysis?.messageTool, panel.analysis?.statusMessage]
            return !panel.playingPhases && panel.catalog.some(t => panel.analysis.ownsMessage(panel.tab, t.id))
        }
        visible: !!text && !panel.failedTasks.some(t => panel.states[t.id].message === statusLabel.text)
        text: ownsMessage ? panel.analysis.statusMessage : panel.busy ? qsTrId("ctAi.otherJob") : ""
        // A shorter message would enlarge the Flickable and clamp its bottom
        // offset, moving the previous run's review buttons under the pointer.
        Layout.minimumHeight: panel.ownsJob ? maximumLineCount * panel.noteHeight : 0
        maximumLineCount: 2
        elide: Text.ElideRight
        HoverHandler { id: statusHover }
        Components.AppToolTip {
            requested: statusLabel.truncated && statusHover.hovered
            text: statusLabel.text
        }
    }
    Components.AppProgressBar {
        objectName: "ctAiProgress"
        visible: panel.ownsJob
        Layout.fillWidth: true
        to: 100
        value: panel.analysis?.downloadPercent ?? -1
        indeterminate: visible && panel.analysis.downloadPercent < 0
    }
    // Keep the action and any installation requirements in view when the
    // result list grows or the reader scrolls through a previous run.
    Note {
        // Keeping zero visible avoids resizing the review area on the first selection.
        visible: panel.aiEnabled && !job.visible
        text: qsTrId("ctAi.selectionCount").replace("{count}", String(panel.selected.length))
    }
    Note {
        visible: panel.aiEnabled && !job.visible && panel.pendingModels.length > 0
        objectName: "ctAiDownloadSummary"
        text: panel.pendingModels.map(t => qsTrId("ctAi.model." + t.id) + " · " + qsTrId("ctAi.space").replace("{size}",
            String(panel.analysis.requirements(t.tool).min_free_gib ?? ""))).join("\n")
    }
    Components.AnalysisJobRow {
        id: job
        inPanel: true
        analysis: panel.analysis
        visible: panel.busy && !analysis.installationTool
        hasLocalCancel: panel.ownsJob
    }
    Button {
        objectName: "ctAiAnalyze"
        hintText: panel.ownsJob ? job.title : ""
        Accessible.description: hintText
        visible: panel.aiEnabled || panel.ownsJob
        enabled: panel.busy ? panel.ownsJob : panel.canStart && panel.selected.length > 0
        actionRole: "primary"
        text: panel.ownsJob ? qsTrId("autoSeg.cancel") : qsTrId(panel.retryTasks.length ? "ctAi.retry" : panel.rerun ? "ctAi.rerun"
            : panel.pendingModels.length > 0 ? "ctAi.installRun" : "ctAi.run")
        onClicked: {
            panel.notice = ""
            if (panel.ownsJob) panel.analysis.cancel()
            else if (panel.aiEnabled) panel.analysis.runTasks(panel.tab, panel.nextTasks)
        }
    }
}
