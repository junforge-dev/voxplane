pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Window

Item {
    id: root
    required property var controller
    property real screenScaleX: 1
    property real screenScaleY: 1
    readonly property var scalar: controller?.scalarDisplay ?? ({})
    readonly property bool available: !!scalar.source
    readonly property bool gpu: GraphicsInfo.api !== GraphicsInfo.Software && GraphicsInfo.api !== GraphicsInfo.Unknown
    // A packed 24-bit sample may cross a binary threshold. Narrow continuous
    // windows can also amplify texture or float32 rounding into visible bands.
    // Allow eight float32 steps at the source scale for packing, interpolation
    // and centering. Use original samples if that could span a display level.
    readonly property bool needsSourcePrecision: {
        if (!available || scalar.cpuOnly)
            return true
        const width = scalar.voiFunction === "LINEAR" ? scalar.width - 1 : scalar.width
        const scale = Math.max(Math.abs(scalar.minimum), Math.abs(scalar.minimum + scalar.span),
                               scalar.span, Math.abs(scalar.center))
        return width <= 0 || width / 255 <= scale * 8 / 8388608
    }
    readonly property bool useShader: available && gpu && !needsSourcePrecision && effect.status !== ShaderEffect.Error
    Image {
        id: texture
        source: root.useShader ? root.scalar.source : ""
        visible: false
        cache: false
        smooth: false
    }
    Image {
        id: lutTexture
        source: root.useShader ? root.scalar.lut : ""
        visible: false
        smooth: false
    }
    ShaderEffect {
        id: effect
        objectName: "scalarDisplayShader"
        anchors.fill: parent
        visible: root.useShader
        property var source: texture
        property var colorLut: lutTexture
        property vector4d dataRange: Qt.vector4d(root.scalar.minimum ?? 0,(root.scalar.span ?? 1)/16777215,
                                               root.scalar.center ?? 0,root.scalar.width ?? 1)
        property vector2d scalarGridSize: Qt.vector2d(root.width,root.height)
        property vector2d displaySize: Qt.vector2d(Math.max(1, root.width * root.screenScaleX * Screen.devicePixelRatio),
                                                   Math.max(1, root.height * root.screenScaleY * Screen.devicePixelRatio))
        property real inverted: root.scalar.inverted ? 1 : 0
        property int windowFunction: root.scalar.voiFunction === "LINEAR" ? 1
                                   : root.scalar.voiFunction === "SIGMOID" ? 2 : 0
        fragmentShader: "../../../shaders/scalar_display.frag.qsb"
        blending: false
    }
    Image {
        objectName: "scalarDisplayFallback"
        anchors.fill: parent
        visible: !root.useShader
        source: {
            if (root.useShader)
                return ""
            if (!root.available)
                return root.controller?.imageSource ?? ""
            // Image.sourceSize rounds to whole logical pixels before applying
            // the DPR. A second resize can lose a valid row next to padding.
            const w = Math.max(1, Math.min(4096, Math.round(root.width * root.screenScaleX * Screen.devicePixelRatio)))
            const h = Math.max(1, Math.min(4096, Math.round(root.height * root.screenScaleY * Screen.devicePixelRatio)))
            return root.scalar.cpu + "/raster/" + w + "x" + h
        }
        cache: false
        fillMode: Image.Stretch
        smooth: !root.available
    }
}
