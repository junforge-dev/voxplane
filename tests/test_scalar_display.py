import numpy as np
import pytest
from PySide6.QtCore import QSize
from voxplane.model import WindowLevel
from voxplane.core.scalar_display import ScalarDisplayFrame, pack_scalar, unpack_scalar, resample_display


def test_opengl_variants_preserve_qml_uniform_names():
    """A GLSL built-in such as imageSize gets renamed silently by the translator."""
    import re
    from pathlib import Path
    from PySide6.QtGui import QShader

    qml = Path(__file__).resolve().parents[1] / "src/voxplane/qml"
    component = (qml / "sections/center/viewportArea/ScalarImage.qml").read_text(encoding="utf-8")
    effect = component.split("ShaderEffect {", 1)[1].split("fragmentShader:", 1)[0]
    names = set(re.findall(r"\bproperty\s+\w+\s+(\w+):", effect))
    shader = QShader.fromSerialized((qml / "shaders/scalar_display.frag.qsb").read_bytes())
    variants = [key for key in shader.availableShaders() if key.source() == QShader.Source.GlslShader]
    assert names and variants
    for key in variants:
        source = bytes(shader.shader(key).shader()).decode("utf-8")
        declarations = set(re.findall(r"\b(\w+)\s*;", source))
        assert not (names - declarations), (key.sourceVersion().version(), names - declarations)


def test_scalar_interpolation_precedes_window_clipping():
    frame = ScalarDisplayFrame(np.array([[-50.,-302.],[-50.,-302.]],dtype=np.float32),WindowLevel(-30,200))
    image = resample_display(frame, 3, 3)
    assert image[1,1] == 0  # gray-first interpolation would incorrectly produce 51
    assert image[1,0] == 102
    np.testing.assert_array_equal(frame.pixels, [[-50,-302],[-50,-302]])


@pytest.mark.parametrize("function,width,expected", [
    ("LINEAR", 1., [0, 0, 255, 255, 255]),
    ("SIGMOID", 100., [4, 30, 127, 224, 250]),
    ("LINEAR_EXACT", 100., [0, 0, 127, 255, 255]),
])
def test_scalar_voi_on_uniform_source_samples(function, width, expected):
    values = np.array([[-100., -50., 0., 50., 100.]], dtype=np.float32)
    frame = ScalarDisplayFrame(values, WindowLevel(0., width), voi_lut_function=function)
    np.testing.assert_array_equal(resample_display(frame, 5, 1)[0], expected)


def test_resampling_does_not_speckle_a_constant_plane_at_the_binary_threshold():
    frame = ScalarDisplayFrame(np.full((7, 5), -30.5, np.float32), WindowLevel(-30., 1.),
                               voi_lut_function="LINEAR")
    assert not resample_display(frame, 111, 87).any()


def test_packed_texture_precision_padding_and_byte_boundaries():
    rng = np.random.default_rng(5)
    p = rng.uniform(-1024,60000,(160,200)).astype(np.float32)
    p[0,0]=np.nan
    encoded, lower, span = pack_scalar(p)
    decoded = unpack_scalar(encoded,lower,span)
    assert np.isnan(decoded[0,0])
    np.testing.assert_allclose(decoded[np.isfinite(p)],p[np.isfinite(p)],atol=.004,rtol=0)
    # Grayscale mapping and LUT follow the same scalar path in software fallback.
    f=ScalarDisplayFrame(p,WindowLevel(0,350),True,'hotIron')
    result = resample_display(f,241,189)
    assert result.shape == (189,241,3)


def test_provider_uses_scalar_sampling_and_cleans_up():
    from voxplane.ui.dicom_image_provider import DicomImageProvider
    from dataclasses import replace
    p = DicomImageProvider()
    values = np.array([[-50.,-302.],[-50.,-302.]],dtype=np.float32)
    frame = ScalarDisplayFrame(values,WindowLevel(-30,200))
    p.set_array('v',np.zeros((2,2),dtype=np.uint8))
    p.set_scalar('v',frame)
    assert not p.requestImage('v/1',QSize(),QSize(0,0)).isNull()
    image = p.requestImage('v:scalar-cpu/1',QSize(),QSize(3,3))
    assert image.pixelColor(1,1).red() == 0
    assert image.pixelColor(0,1).red() == 102
    texture = p.requestImage('v:scalar/1',QSize(),QSize())
    p.set_scalar('v',replace(frame,inverted=True))
    assert p.requestImage('v:scalar/2',QSize(),QSize()).cacheKey() == texture.cacheKey()
    assert p.requestImage('v:scalar-cpu/2',QSize(),QSize(3,3)).pixelColor(1,1).red() == 255
    # Qt's integer logical size can round a 511-pixel target up to 512.
    hint = QSize()
    sized = p.requestImage('v:scalar-cpu/2/raster/511x343', hint, QSize(512, 344))
    assert hint == sized.size() == QSize(511, 343)
    for invalid in ("0x1", "4097x23", "2x-3", "3x", "bad", "20x14x2"):
        assert p.requestImage(f'v:scalar-cpu/2/raster/{invalid}', QSize(), QSize()).isNull()
    p.remove_image('v')
    assert not p._scalar_frames and not p._images


@pytest.mark.parametrize("zoom", [32, 48])
def test_rendered_scalar_image_matches_reference(qt_app, tmp_path, zoom):
    """Exercise the real QML component on either RHI or software, including padding/LUT."""
    from pathlib import Path
    from PySide6.QtCore import QUrl, QObject, Qt
    from PySide6.QtQuick import QQuickView
    from PySide6.QtTest import QTest
    from PySide6.QtGui import QImage
    from shiboken6 import delete
    from voxplane.ui.dicom_image_provider import DicomImageProvider
    component = Path('src/voxplane/qml/sections/center/viewportArea').resolve().as_uri()
    qml = tmp_path/'ScalarRender.qml'
    qml.write_text('''import QtQuick
import "'''+component+'''"
Item {
    id: root; required property int zoom; width: 3 * zoom; height: 2 * zoom
    property size grid: Qt.size(3, 2)
    property real imageScale: zoom
    property point offset: Qt.point(0, 0)
    property var descriptor: ({})
    QtObject { id: data; property var scalarDisplay: root.descriptor; property string imageSource: "" }
    ScalarImage { id: image; objectName: "scalarImage"; width: root.grid.width; height: root.grid.height
        x: root.offset.x; y: root.offset.y; scale: root.imageScale; transformOrigin: Item.TopLeft
        controller: data; screenScaleX: root.imageScale; screenScaleY: root.imageScale }
}''')
    rendered_sizes = []
    class RecordingProvider(DicomImageProvider):
        def requestImage(self, image_id, size, requested_size):
            result = super().requestImage(image_id, size, requested_size)
            if ':scalar-cpu/' in image_id:
                rendered_sizes.append((result.width(), result.height()))
            return result
    provider = RecordingProvider()
    view = QQuickView()
    # A decorated Windows window has a minimum title-bar width (>96 px).
    # Keep this pixel comparison at the component's exact 96x64 canvas size.
    view.setFlags(Qt.Window | Qt.FramelessWindowHint)
    view.engine().addImageProvider('dicom', provider)
    view.setInitialProperties({"zoom": zoom})
    view.setSource(QUrl.fromLocalFile(str(qml)))
    assert view.status() == QQuickView.Ready, view.errors()
    from voxplane.ui.window_geometry import requested_test_screen
    screen = requested_test_screen()
    if screen:
        view.setScreen(screen)
        box = view.frameGeometry()
        view.setFramePosition(screen.availableGeometry().center() - (box.center() - box.topLeft()))
    view.show()
    # The first texel sits exactly on the DICOM W=1 threshold.
    p = np.array([[-30.5,-999.,1000.],[50.,-80.,np.nan]],np.float32)
    try:
        windows = [
            ('LINEAR_EXACT', 200, False, 'grayscale'),
            ('LINEAR', 1, False, 'grayscale'),
            ('LINEAR', 50, True, 'grayscale'),
            ('SIGMOID', 200, False, 'hotIron'),
        ]
        for revision, (function, width, inverted, palette) in enumerate(windows):
            encoded, minimum, span = pack_scalar(p)
            frame=ScalarDisplayFrame(p,WindowLevel(-30,width),inverted,palette,encoded,minimum,span,function)
            provider.set_scalar('render',frame)
            view.rootObject().setProperty('descriptor',dict(source=f'image://dicom/render:scalar/{revision}',
                cpu=f'image://dicom/render:scalar-cpu/{revision}',lut=f'image://dicom/render:lut/{palette}',
                minimum=minimum,span=span,center=-30,width=width,inverted=inverted,voiFunction=function))
            QTest.qWait(100)
            image=view.grabWindow().convertToFormat(QImage.Format_RGB888)
            assert not image.isNull()
            assert (image.width(), image.height()) == (round(3*zoom*view.devicePixelRatio()), round(2*zoom*view.devicePixelRatio()))
            array=np.frombuffer(image.constBits(),np.uint8).reshape(image.height(),image.bytesPerLine())[:,:image.width()*3].reshape(image.height(),image.width(),3)
            expected=resample_display(frame,image.width(),image.height())
            if expected.ndim == 2: expected=np.repeat(expected[:,:,None],3,axis=2)
            np.testing.assert_allclose(array,expected,atol=1,rtol=0)
            root=view.rootObject().findChild(QObject,'scalarImage')
            fallback=view.rootObject().findChild(QObject,'scalarDisplayFallback')
            import os
            if os.environ.get('QSG_RHI_BACKEND') in ('metal', 'd3d11', 'opengl'):
                if os.environ.get('QSG_RHI_BACKEND') == 'd3d11':
                    assert view.rendererInterface().graphicsApi().name == 'Direct3D11'
                assert root.property('useShader') == (function != 'LINEAR' or width > 1)
            if root.property('useShader'):
                assert not fallback.property('source').toString()
            else:
                assert rendered_sizes[-1] == (image.width(), image.height())

        # The first two columns form a plateau. Quantizing 19.75 against the
        # other column's large range can turn mid-gray into white. Reuse the
        # source when switching between normal and narrow windows.
        plateau = np.array([[19.75, 19.75, -1024.], [19.75, 19.75, 3071.]], np.float32)
        encoded, minimum, span = pack_scalar(plateau)
        for revision, (function, center, width, narrow) in enumerate((
            ("LINEAR_EXACT", 19.75, 256., False),
            ("LINEAR_EXACT", 19.75, .00001, True),
            ("LINEAR", 20.25, 1.001, True),
            ("SIGMOID", 19.75, .00001, True),
            ("LINEAR_EXACT", 19.75, 256., False),
        )):
            provider.set_scalar("render", ScalarDisplayFrame(
                plateau, WindowLevel(center, width), encoded=encoded, minimum=minimum,
                span=span, voi_lut_function=function))
            view.rootObject().setProperty("descriptor", dict(
                source="image://dicom/render:scalar/plateau",
                cpu=f"image://dicom/render:scalar-cpu/window-{revision}",
                lut="image://dicom/render:lut/grayscale", minimum=minimum, span=span,
                center=center, width=width, inverted=False, voiFunction=function))
            QTest.qWait(100)
            assert root.property("needsSourcePrecision") == narrow
            if root.property("gpu"):
                assert root.property("useShader") != narrow
            image = view.grabWindow().convertToFormat(QImage.Format_RGB888)
            assert not image.isNull()
            row = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
            # All interpolation neighbours here have exactly the window midpoint.
            np.testing.assert_array_equal(row[:, :3 * (image.width() // 2)], 127)

        # Keep the window small and inspect a crop in physical device pixels.
        # The same source edge must survive the texture coordinate round trip.
        from PySide6.QtCore import QPointF
        dpr = view.devicePixelRatio()
        for n, rows, size, index, level, center, width, target in (
            (500, 96, 500, 134, 112, 40, 400, 173),
            (513, 96, 513, 338, 112, 40, 400, 173),
            (4095, 96, 4095, 2050, 112, 40, 400, 173),
            (512, 512, 700, 208, 3070, 3070.5, 2, 127),
        ):
            source = np.full((rows, n), level, np.float32)
            source[0, :2] = [-1024, 3071]
            row = 24 if n == size else index
            if n == size:
                source[:, index+1:] = np.nan
            else:
                # Pixel 208 maps to 152 + 1/350. The missing corner's
                # weight is below the padding cutoff, so its value must not
                # darken an otherwise constant neighbourhood.
                source[153, 153] = np.nan
            encoded, minimum, span = pack_scalar(source)
            frame = ScalarDisplayFrame(source, WindowLevel(center, width), False, 'grayscale',
                                       encoded, minimum, span, 'LINEAR')
            height = rows * size // n
            assert resample_display(frame, size, height)[row, index] == target
            provider.set_scalar('render', frame)
            view.rootObject().setProperty('grid', QSize(n, rows))
            view.rootObject().setProperty('imageScale', size / (n * dpr))
            view.rootObject().setProperty('offset', QPointF((24 - index) / dpr, (24 - row) / dpr))
            view.rootObject().setProperty('descriptor', dict(source=f'image://dicom/render:scalar/{n}',
                cpu=f'image://dicom/render:scalar-cpu/{n}', lut='image://dicom/render:lut/grayscale',
                minimum=minimum, span=span, center=center, width=width, inverted=False, voiFunction='LINEAR'))
            QTest.qWait(100)
            if root.property('gpu'):
                assert root.property('useShader')
            else:
                assert rendered_sizes[-1] == (size, height)
            image = view.grabWindow()
            assert not image.isNull()
            assert abs(image.pixelColor(24, 24).red() - target) <= 1
            if n == size:
                assert image.pixelColor(25, 24).red() == 0
    finally:
        view.close(); delete(view); qt_app.processEvents()


from test_dicom_tags import qt_app
