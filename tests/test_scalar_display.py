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


def test_ct_slice_extrema_do_not_change_a_uniform_patch(scene, tmp_path):
    """The range changes as the source slice changes. The center is always 112 HU."""
    from PySide6.QtCore import QPointF
    from pydicom import uid
    from basic_images import image, open_images
    from test_dicom_tags import wait_until
    from test_multiframe_review import select
    from test_tag_qml import descendants, find

    window, app, warnings = scene
    slices = []
    study, series, reference = (uid.generate_uid() for _ in range(3))
    for index, high in enumerate((3521, 3522, 3523)):
        pixels = np.full((64, 64), 112 + 1024, dtype='<u2')
        pixels[0, :2] = [high + 1024, 0]
        pixels[17:24, 17:24] = 1024 + 32 * (index + 1)
        ds = image(uid.CTImageStorage, "CT", pixels)
        ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.FrameOfReferenceUID = study, series, reference
        ds.InstanceNumber = index + 1
        ds.ImageType = ["ORIGINAL", "PRIMARY", "AXIAL"]
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.ImagePositionPatient = [0, 0, index]
        ds.PixelSpacing, ds.SliceThickness = [1, 1], 1
        ds.RescaleIntercept, ds.RescaleSlope, ds.RescaleType = -1024, 1, "HU"
        ds.WindowCenter, ds.WindowWidth, ds.VOILUTFunction = 128, 256, "LINEAR"
        slices.append(ds)
    view = open_images(app, tmp_path / "ct", *slices)
    cell = find(window, "imageViewport-" + view.viewportId)
    layer = next(i for i in descendants(cell) if i.objectName() == "dicomPixelLayer")

    def readback():
        # Verify a unique marker and the constant patch in the same exposure.
        image = window.grabWindow()
        assert not image.isNull()
        positions = [layer.mapToScene(QPointF(x, x)) for x in (20.5, 32.5)]
        return [image.pixelColor((p * image.devicePixelRatio()).toPoint()).getRgb()[:3] for p in positions]

    for index in (0, 1, 2, 1):
        select(view, index)
        assert view._modality_pixel[0, 0] == 3521 + index
        assert view._modality_pixel[32, 32] == 112 and view._frame_meta.pixel_value_meta.unit == "HU"
        scalar = view._scalar_frame
        if scalar.encoded is not None:
            np.testing.assert_array_equal(
                unpack_scalar(scalar.encoded, scalar.minimum, scalar.span), view._modality_pixel)
        marker = (32 * (index + 1),) * 3
        wait_until(lambda: readback()[0] == marker)
        assert readback() == [marker, (112,) * 3]
    assert not warnings, warnings


def _check_fractional_boundaries(view, provider, root, zoom):
    """Read actual pixels, including both sides of the identity-window threshold."""
    from PySide6.QtTest import QTest

    levels = np.array([[111.9998, 112, 112.0002],
                       [111.99997, 112, 112.00003]], dtype=np.float32)
    view.rootObject().setProperty("grid", QSize(24, 16))
    view.rootObject().setProperty("imageScale", zoom / 8)
    for lo, hi in [(0, 255), (-1024, 3522)]:
        pixels = levels.repeat(8, axis=0).repeat(8, axis=1)
        pixels[0, :3] = [lo, hi, np.nan]
        encoded, minimum, span = pack_scalar(pixels, integer_grid=True)
        for inverted in (False, True):
            frame = ScalarDisplayFrame(pixels, WindowLevel(128, 256), inverted, 'grayscale',
                                       encoded, minimum, span, 'LINEAR')
            provider.set_scalar("render", frame)
            view.rootObject().setProperty("descriptor", dict(
                source=f"image://dicom/render:scalar/range-{hi}",
                cpu=f"image://dicom/render:scalar-cpu/range-{hi}-{inverted}",
                lut="image://dicom/render:lut/grayscale", minimum=minimum, span=span,
                center=128, width=256, inverted=inverted, voiFunction="LINEAR"))
            QTest.qWait(100)
            if root.property("gpu"):
                assert root.property("useShader")
            image = view.grabWindow()
            assert not image.isNull()
            for y, x in np.ndindex(levels.shape):
                value = float(levels[y, x])
                expected = int(255 - value if inverted else value)
                color = image.pixelColor(int((x + .5) * image.width() / 3),
                                         int((y + .5) * image.height() / 2))
                assert color.getRgb()[:3] == (expected,) * 3, (hi, value, inverted, color)


def _check_16_bit_ramps(view, provider, root):
    """One physical pixel per code. Check the entire raster, including row boundaries."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QImage
    from PySide6.QtQuick import QQuickView
    from PySide6.QtTest import QTest
    from test_dicom_tags import wait_until

    dpr = view.devicePixelRatio()
    logical = max(256, int(np.ceil(256 / dpr)))
    side = round(logical * dpr)
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.resize(logical, logical)
    view.rootObject().setProperty("offset", QPointF(0, 0))
    view.rootObject().setProperty("grid", QSize(side, side))
    view.rootObject().setProperty("imageScale", logical / side)
    wait_until(lambda: view.isExposed() and view.rootObject().width() == logical)
    ticks = []
    connection = view.frameSwapped.connect(lambda: ticks.append(1))
    try:
        for low in (-32768, 0, -1024):
            values = (np.arange(side * side).reshape(side, side) % 65536) + low
            samples = values.astype("f4")
            encoded, minimum, span = pack_scalar(samples, integer_grid=True)
            for fn, wc, ww, invert in (("LINEAR", 128, 256, False),
                                       ("LINEAR", 40, 400, True),
                                       ("LINEAR_EXACT", low + 32768, 65535, False)):
                frame = ScalarDisplayFrame(samples, WindowLevel(wc, ww), invert, "grayscale",
                                           encoded, minimum, span, fn)
                provider.set_scalar("render", frame)
                revision = f"ramp-{low}-{ww}"
                count = len(ticks)
                view.rootObject().setProperty("descriptor", dict(
                    source=f"image://dicom/render:scalar/{revision}",
                    cpu=f"image://dicom/render:scalar-cpu/{revision}",
                    lut="image://dicom/render:lut/grayscale",
                    minimum=minimum, span=span, center=wc, width=ww, inverted=invert, voiFunction=fn))
                view.update()
                wait_until(lambda: len(ticks) > count)
                if root.property("gpu"):
                    assert root.property("useShader")
                image = view.grabWindow().convertToFormat(QImage.Format_RGB888)
                assert image.size() == QSize(side, side)
                buf = np.frombuffer(image.constBits(), np.uint8).reshape(side, image.bytesPerLine())
                # Exact integer arithmetic, independent of either display implementation.
                linear = int(fn == "LINEAR")
                width = ww - linear
                delta = (2 * (values - wc) + linear) * (-1 if invert else 1)
                expected = np.clip((width + delta) * 255 // (2 * width), 0, 255)
                np.testing.assert_array_equal(buf[:, :3 * side], np.repeat(expected, 3, axis=1))
    finally:
        view.frameSwapped.disconnect(connection)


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

        _check_fractional_boundaries(view, provider, root, zoom)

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
        if zoom == 32:
            _check_16_bit_ramps(view, provider, root)
    finally:
        view.close(); delete(view); qt_app.processEvents()


from test_dicom_tags import qt_app
from test_pacs_qml import scene
