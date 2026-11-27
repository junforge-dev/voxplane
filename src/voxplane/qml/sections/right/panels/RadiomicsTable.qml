pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as Basic
import QtQuick.Layouts
import "../../../theme"
import "../../../components" as Components

Rectangle {
    id: table
    objectName: "radiomicsTable"
    required property var features
    readonly property int gutter: 9
    color: Theme.panelBackground
    border.color: Theme.borderDefault
    radius: 4
    clip: true

    component Cell: Text {
        required property bool heading
        textFormat: Text.PlainText
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        font.pixelSize: 13
        font.weight: heading ? Font.DemiBold : Font.Normal
        color: heading ? Theme.textSecondary : Theme.textPrimary
    }

    component Cells: RowLayout {
        id: cells
        required property bool heading
        required property string feature
        required property string valueText
        required property string unitText
        property string featureKey: ""
        spacing: 5
        Cell {
            heading: cells.heading
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            text: cells.feature
            wrapMode: Text.Wrap
        }
        Cell {
            heading: cells.heading
            objectName: cells.heading ? "radiomicsValueHeading" : "radiomicsValue_" + cells.featureKey
            Layout.preferredWidth: Math.min(92, Math.max(67, table.width * 0.27))
            horizontalAlignment: Text.AlignRight
            text: cells.valueText
        }
        Cell {
            heading: cells.heading
            objectName: cells.heading ? "radiomicsUnitHeading" : "radiomicsUnit_" + cells.featureKey
            Layout.preferredWidth: 35
            text: cells.unitText
        }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 1
        spacing: 0
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 30
            color: Theme.panelBackgroundStrong
            Cells {
                anchors.fill: parent
                anchors.leftMargin: 6
                anchors.rightMargin: table.gutter + 3
                heading: true
                feature: qsTrId("ctAi.table.feature")
                valueText: qsTrId("ctAi.table.value")
                unitText: qsTrId("ctAi.table.unit")
            }
        }
        ListView {
            id: list
            objectName: table.visible ? "ctAnalysisRows" : "ctRadiomicsRows"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            model: table.features
            Basic.ScrollBar.vertical: Basic.ScrollBar {
                policy: list.contentHeight > list.height ? Basic.ScrollBar.AlwaysOn : Basic.ScrollBar.AlwaysOff
            }
            delegate: Column {
                id: row
                required property int index
                required property var modelData
                readonly property string group: modelData.name.split("_")[1]
                readonly property bool firstInGroup: index === 0 || table.features[index-1]?.name.split("_")[1] !== group
                width: list.width
                Rectangle {
                    visible: row.firstInGroup
                    width: parent.width
                    height: visible ? 25 : 0
                    color: Theme.panelBackgroundSoft
                    Rectangle { width: 3; height: parent.height; color: Theme.primaryColor }
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        id: groupHeading
                        x: 10
                        width: Math.max(0, parent.width - x - table.gutter)
                        text: qsTrId("ctAi.table." + row.group)
                        elide: Text.ElideRight
                        activeFocusOnTab: truncated
                        Accessible.name: text
                        HoverHandler { id: groupHover }
                        Components.AppToolTip {
                            requested: groupHeading.truncated && (groupHover.hovered || groupHeading.activeFocus)
                            text: groupHeading.text
                        }
                        font.pixelSize: 12
                        font.weight: Font.DemiBold
                        color: Theme.textPrimary
                    }
                }
                Item {
                    width: parent.width
                    id: featureRow
                    objectName: "radiomicsRow_" + row.modelData.name
                    readonly property string help: qsTrId("ctAi.help." + row.modelData.name.split("_").pop())
                    height: Math.max(28, dataCells.implicitHeight + 6)
                    activeFocusOnTab: true
                    onActiveFocusChanged: if (activeFocus)
                        list.positionViewAtIndex(row.index, row.height > list.height ? ListView.End : ListView.Contain)
                    Accessible.role: Accessible.Row
                    Accessible.name: [dataCells.feature, dataCells.valueText, dataCells.unitText].join(" · ")
                    Accessible.description: help
                    HoverHandler { id: hover; cursorShape: Qt.WhatsThisCursor }
                    Components.AppToolTip {
                        objectName: "radiomicsHelp_" + row.modelData.name
                        requested: hover.hovered || featureRow.activeFocus
                        text: dataCells.feature + "\n" + String(row.modelData.value)
                            + (row.modelData.unit === "1" ? "" : " " + row.modelData.unit) + "\n" + featureRow.help
                    }
                    Cells {
                        id: dataCells
                        anchors.fill: parent
                        anchors.leftMargin: 6
                        anchors.rightMargin: table.gutter + 3
                        heading: false
                        featureKey: row.modelData.name
                        feature: qsTrId("ctAi.feature." + featureKey.split("_").pop())
                        valueText: Number(row.modelData.value).toLocaleString(Qt.locale(), "g", 7)
                        unitText: row.modelData.unit === "1" ? "—" : row.modelData.unit
                    }
                    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.borderSubtle }
                }
            }
        }
    }
}
