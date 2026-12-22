pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import "../../../components" as Components
import "../../../theme"

ColumnLayout {
    id: panel
    objectName: "petRegistrationPanel"
    required property var controller
    readonly property bool ready: controller?.ready === true
    readonly property bool registrationActive: controller?.registrationActive === true
    spacing: 12
    readonly property string parameterContext: JSON.stringify([controller?.registrationParameters ?? [],
        registrationActive, ready])
    onParameterContextChanged: discardDraft()
    function discardDraft() {
        for (let i = 0; i < parameters.count; ++i) parameters.itemAt(i)?.input.sync()
    }
    readonly property bool draftValid: {
        if (parameters.count !== 6) return false
        for (let i = 0; i < parameters.count; ++i) {
            const input = parameters.itemAt(i)?.input
            if (!input || !input.acceptableInput || !input.text.trim() || !Number.isFinite(Number(input.text))) return false
        }
        return true
    }
    function applyDraft() {
        if (!panel.ready || !panel.registrationActive || !panel.draftValid) return
        const values = Array(6)
        for (let i = 0; i < parameters.count; ++i) {
            const row = parameters.itemAt(i), input = row.input
            if (!input.acceptableInput || !input.text.trim() || !Number.isFinite(Number(input.text))) return
            values[row.modelData.parameter] = Number(input.text)
        }
        panel.controller.setRegistrationParameters(values)
        discardDraft()
    }
    onControllerChanged: discardDraft()
    onVisibleChanged: if (!visible) discardDraft()
    Components.PanelHeading {
        objectName: "PetRegistrationPanelHeading"
        title: qsTrId("text.1054")
        explanation: qsTrId("text.1058")
    }
    Text {
        Layout.fillWidth: true
        text: qsTrId("text.1055")
        color: Theme.textMuted
        wrapMode: Text.Wrap
        font.pixelSize: 12
    }
        Text {
            objectName: "petRegistrationStatus"
            Layout.fillWidth: true
            readonly property string status: panel.controller?.registrationStatus ?? ""
            text: status || qsTrId("pet.registrationOriginal")
            color: status ? Theme.textPrimary : Theme.textMuted
            wrapMode: Text.Wrap
            font.pixelSize: 12
        }
        Components.AppButton {
            objectName: "togglePetRegistration"
            Layout.fillWidth: true
            enabled: panel.ready
            text: panel.registrationActive ? qsTrId("text.1056") : qsTrId("text.1057")
            onClicked: panel.controller?.setRegistrationActive(!panel.registrationActive)
        }

        GridLayout {
            Layout.fillWidth: true
            columns: 2
            enabled: panel.ready && panel.registrationActive
            Repeater {
                id: parameters
                model: [
                    {label: qsTrId("text.1059"), parameter: 0}, {label: qsTrId("text.1060"), parameter: 3},
                    {label: qsTrId("text.1061"), parameter: 1}, {label: qsTrId("text.1062"), parameter: 4},
                    {label: qsTrId("text.1063"), parameter: 2}, {label: qsTrId("text.1064"), parameter: 5}
                ]
                delegate: ColumnLayout {
                    id: parameterRow
                    required property var modelData
                    readonly property alias input: parameterInput
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    Layout.preferredWidth: 1
                    Layout.alignment: Qt.AlignTop
                    Text { text: parameterRow.modelData.label; color: Theme.textMuted; font.pixelSize: 11 }
                    Components.AppNumberField {
                        id: parameterInput
                        editContext: [panel.controller, panel.registrationActive]
                        commitOnFinish: false
                        objectName: "registrationParameter-" + parameterRow.modelData.parameter
                        Layout.fillWidth: true
                        color: Theme.textPrimary
                        numberValue: panel.controller?.registrationParameters?.[parameterRow.modelData.parameter] ?? 0
                        minimum: -10000
                        maximum: 10000
                        decimals: 2
                        Accessible.description: acceptableInput ? qsTrId("numeric.applyHint") : qsTrId("registration.invalidParameter")
                        onAccepted: panel.applyDraft()
                        Keys.onEscapePressed: panel.discardDraft()
                    }
                    Text {
                        objectName: "registrationParameterError-" + parameterRow.modelData.parameter
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        visible: parameterInput.enabled && !parameterInput.acceptableInput
                        text: qsTrId("registration.invalidParameter")
                        color: Theme.dangerColor
                        wrapMode: Text.Wrap
                        font.pixelSize: 11
                    }
                }
            }
        }
        Text {
            Layout.fillWidth: true
            text: qsTrId("numeric.applyHint")
            color: Theme.textMuted; font.pixelSize: 11; wrapMode: Text.Wrap
        }
        Components.AppButton {
            objectName: "applyRegistrationParameters"
            Layout.fillWidth: true
            text: qsTrId("text.1090")
            enabled: panel.ready && panel.registrationActive && panel.draftValid
            onClicked: panel.applyDraft()
        }
        Components.AppButton {
            Layout.fillWidth: true
            text: qsTrId("text.1065")
            enabled: panel.ready
            onClicked: panel.controller?.centerAlign()
        }
        RowLayout {
            Layout.fillWidth: true
            id: registrationFiles
            readonly property bool checking: panel.controller?.registrationFileBusy === true
            enabled: panel.controller?.outputReady === true && !checking
            Components.AppButton { objectName: "loadPetRegistration"; visible: !registrationFiles.checking; Layout.fillWidth: true; text: qsTrId("text.1066"); onClicked: panel.controller?.loadRegistration() }
            Components.AppButton { objectName: "savePetRegistration"; visible: !registrationFiles.checking; Layout.fillWidth: true; text: qsTrId("text.1067"); onClicked: panel.controller?.saveRegistration() }
            Components.AppButton { objectName: "checkingPetRegistration"; visible: registrationFiles.checking; Layout.fillWidth: true; text: qsTrId("pet.registrationChecking") }
        }


}
