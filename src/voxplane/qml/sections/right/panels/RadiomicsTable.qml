pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as Basic
import QtQuick.Layouts
import "../../../theme"

Rectangle {
    id: table
    objectName: "radiomicsTable"
    required property var features
    readonly property bool showKey: width >= 570
    readonly property int gutter: 14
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
        required property string keyText
        required property string valueText
        required property string unitText
        property string featureKey: ""
        spacing: 10
        Cell { heading: cells.heading; Layout.fillWidth: true; Layout.minimumWidth: 0; text: cells.feature }
        Cell {
            heading: cells.heading
            visible: table.showKey
            Layout.preferredWidth: Math.floor(table.width * 0.35)
            text: cells.keyText
            font.pixelSize: cells.heading ? 13 : 12
            color: Theme.textSecondary
        }
        Cell {
            heading: cells.heading
            objectName: cells.heading ? "radiomicsValueHeading" : "radiomicsValue_" + cells.featureKey
            Layout.preferredWidth: table.width < 480 ? 92 : 118
            horizontalAlignment: Text.AlignRight
            text: cells.valueText
        }
        Cell {
            heading: cells.heading
            objectName: cells.heading ? "radiomicsUnitHeading" : "radiomicsUnit_" + cells.featureKey
            Layout.preferredWidth: 44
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
                anchors.leftMargin: 10
                anchors.rightMargin: table.gutter + 10
                heading: true
                feature: qsTrId("ctAi.table.feature")
                keyText: qsTrId("ctAi.table.key")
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
                        x: 10
                        text: qsTrId("ctAi.table." + row.group)
                        font.pixelSize: 12
                        font.weight: Font.DemiBold
                        color: Theme.textPrimary
                    }
                }
                Item {
                    width: parent.width
                    height: 28
                    Cells {
                        id: dataCells
                        anchors.fill: parent
                        anchors.leftMargin: 10
                        anchors.rightMargin: table.gutter + 10
                        heading: false
                        featureKey: row.modelData.name
                        feature: qsTrId("ctAi.feature." + featureKey.split("_").pop())
                        keyText: featureKey
                        valueText: Number(row.modelData.value).toLocaleString(Qt.locale(), "g", 7)
                        unitText: row.modelData.unit === "1" ? "—" : row.modelData.unit
                        Accessible.role: Accessible.Row
                        Accessible.name: [feature, keyText, valueText, unitText].join(" · ")
                    }
                    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.borderSubtle }
                }
            }
        }
    }
}
