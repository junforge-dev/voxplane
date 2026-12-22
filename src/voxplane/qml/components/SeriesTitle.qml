pragma ComponentBehavior: Bound

import QtQuick

Text {
    id: title
    required property string sourceLabel
    property string groupName: ""
    property string groupHint: ""
    textFormat: Text.PlainText
    elide: Text.ElideRight
    FontMetrics { id: metrics; font: title.font }
    // A partly visible number can be mistaken for a different acquisition.
    text: {
        if (!groupName) return sourceLabel
        if (groupHint) {
            if (metrics.advanceWidth(groupHint + " · …") <= width)
                return groupHint + " · " + sourceLabel
            const compact = groupHint.split(" · ").join("·")
            if (Math.ceil(metrics.advanceWidth(compact)) <= width) return compact
        }
        return groupName + " · " + sourceLabel
    }
}
