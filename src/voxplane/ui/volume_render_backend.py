"""VTK objects live exclusively on the GUI thread of the native 3D widget."""
from voxplane.i18n import message as _msg
from contextlib import contextmanager
from dataclasses import replace
import logging
import math
import numpy as np
from vtkmodules.util.misc import calldata_type
from vtkmodules.util.numpy_support import numpy_to_vtk
from vtkmodules.vtkCommonCore import (
    vtkInformationVector, vtkUnsignedCharArray, vtkPoints, vtkOutputWindow, VTK_STRING, VTK_FLOAT,
)
from vtkmodules.vtkCommonMath import vtkMatrix4x4
from vtkmodules.vtkCommonDataModel import vtkImageData, vtkPolyData, vtkCellArray
from vtkmodules.vtkFiltersSources import vtkCubeSource
from vtkmodules.vtkRenderingCore import (
    vtkRenderer, vtkVolume, vtkVolumeProperty, vtkColorTransferFunction,
    vtkActor, vtkPolyDataMapper, vtkPropAssembly,
    vtkActor2D, vtkPolyDataMapper2D, vtkCoordinate,
)
from vtkmodules.vtkCommonDataModel import vtkPiecewiseFunction
from vtkmodules.vtkRenderingOpenGL2 import vtkOpenGLRenderWindow, vtkTextureObject
from vtkmodules.vtkRenderingVolumeOpenGL2 import vtkOpenGLGPUVolumeRayCastMapper
from vtkmodules.vtkRenderingAnnotation import vtkAnnotatedCubeActor
from vtkmodules.vtkInteractionWidgets import vtkOrientationMarkerWidget
# Object-factory registration and font rendering; also visible to PyInstaller.
import vtkmodules.vtkRenderingFreeType  # noqa: F401
import vtkmodules.vtkInteractionStyle  # noqa: F401

from voxplane.core.volume_view import camera_parameters
from voxplane.core.volume_render_data import (
    PreparedVolumeData, prepare_volume_data, validate_render_grid, volume_data_key,
)
from voxplane.model.volume_models import VOLUME_DIRECTIONS, VolumeBlendMode, VolumeDisplayState
from voxplane.volume_presets import VOLUME_PRESET_BY_ID
from .volume_ray import guard_volume_rays
from .volume_texture import (
    DisplayTexture, display_steps, fit_texture, masked_depth_preview, preview_ray_step, projection_window,
    prepare_edit_mask, supported_texture_edge, texture_shape,
)

logger = logging.getLogger(__name__)


def create_orientation_marker():
    """Color cube cells, not just vtkAnnotatedCubeActor's face text properties."""
    source = vtkCubeSource()
    source.Update()
    polydata = source.GetOutput()
    colors = vtkUnsignedCharArray()
    colors.SetNumberOfComponents(3)
    colors.SetName("FaceColors")
    for index in range(polydata.GetNumberOfCells()):
        points = polydata.GetCell(index).GetPoints()
        normal = np.mean([points.GetPoint(i) for i in range(points.GetNumberOfPoints())], axis=0)
        direction = max(VOLUME_DIRECTIONS, key=lambda d: np.dot(d.normal, normal))
        colors.InsertNextTuple3(*(int(direction.color[i:i+2], 16) for i in (1, 3, 5)))
    polydata.GetCellData().SetScalars(colors)
    mapper = vtkPolyDataMapper()
    mapper.SetInputData(polydata)
    mapper.SetScalarModeToUseCellData()
    mapper.SetColorModeToDirectScalars()
    surface = vtkActor()
    surface.SetMapper(mapper)
    surface.GetProperty().LightingOff()
    labels = vtkAnnotatedCubeActor()
    # The separate outline actor rasterizes edge-on side letters as white
    # strokes beyond the cube. Keep only the flat, filled face glyphs.
    labels.SetTextEdgesVisibility(False)
    labels.GetCubeProperty().SetOpacity(0)
    for axis, positive, negative in (("X", "L", "R"), ("Y", "P", "A"), ("Z", "S", "I")):
        for side, face in (("Plus", positive), ("Minus", negative)):
            getattr(labels, f"Set{axis}{side}FaceText")(face)
            prop = getattr(labels, f"Get{axis}{side}FaceProperty")()
            prop.SetColor(1, 1, 1)
            prop.LightingOff()
    labels.GetTextEdgesProperty().SetColor(1, 1, 1)
    labels.GetTextEdgesProperty().LightingOff()
    assembly = vtkPropAssembly()
    assembly.AddPart(surface)
    assembly.AddPart(labels)
    return assembly, labels, surface


def create_transfer_functions(preset, window, opacity_scale=1.0):
    if not np.isfinite(window.width) or not np.isfinite(window.center) or window.width <= 0:
        raise ValueError(_msg('text.0014'))
    low = float(window.center)-window.width/2
    colors = vtkColorTransferFunction()
    for position, red, green, blue in preset.colors:
        colors.AddRGBPoint(low+window.width*position, red, green, blue)
    opacity = vtkPiecewiseFunction()
    for position, alpha in preset.opacity:
        opacity.AddPoint(low+window.width*position, alpha*opacity_scale)
    return colors, opacity


def volume_to_vtk(volume, prepared=None, *, scalar_name=None):
    geometry = volume.geometry
    prepared = prepared if prepared is not None else prepare_volume_data(volume)
    pixels = prepared.pixels
    spacing = (geometry.column_spacing, geometry.row_spacing, geometry.slice_spacing)
    image = vtkImageData()
    steps = display_steps(volume.modality_pixels.shape, pixels.shape)
    image.SetDimensions(*pixels.shape[::-1])
    image.SetSpacing(*(np.asarray(spacing) * steps))
    image.SetOrigin(*geometry.origin_patient)
    directions = np.column_stack((geometry.column_index_direction_patient,
                                  geometry.row_index_direction_patient,
                                  geometry.slice_index_direction_patient))
    image.SetDirectionMatrix(directions.ravel().tolist())
    # C-order data already has x (column) varying fastest. No transpose/quantization.
    scalars = numpy_to_vtk(pixels.reshape(-1), deep=False)
    if scalar_name is not None:
        scalars.SetName(scalar_name)
    if isinstance(prepared, DisplayTexture) and prepared.finite_range is not None:
        # Match the single-component GetFiniteRange cache, avoiding a second
        # scan of the texture on the GUI thread. Modified() invalidates it.
        ranges = vtkInformationVector()
        ranges.SetNumberOfInformationObjects(1)
        ranges.GetInformationObject(0).Set(scalars.COMPONENT_RANGE(), prepared.finite_range, 2)
        scalars.GetInformation().Set(scalars.PER_FINITE_COMPONENT(), ranges)
    image.GetPointData().SetScalars(scalars)
    return image, pixels


def _prepare_texture(volume, padding, limit):
    pixels = volume.modality_pixels
    if volume.representative_instance_meta.mr_parameters is not None:
        padding = "mr"
    shape = texture_shape(pixels.shape, limit)
    native = shape == pixels.shape
    depth_only = not native and shape[1:] == pixels.shape[1:]
    window_source = pixels if padding == "ct" else None
    if (pixels.dtype == np.float32 and pixels.flags.c_contiguous and pixels.size
            and (native or depth_only or padding == "ct")):
        validate_render_grid(volume.geometry, pixels.shape)
        if np.isfinite(pixels.flat[0]):
            texture = DisplayTexture(pixels)
            if texture.finite_range is not None:
                if native:
                    return texture
                source = PreparedVolumeData(pixels, valid_range=texture.finite_range)
                return fit_texture(source, limit, window_source=window_source)
        if depth_only:
            source = masked_depth_preview(volume, padding, shape)
            return fit_texture(source, limit, window_source=window_source)
    return fit_texture(prepare_volume_data(volume, padding, masked=True), limit,
                       window_source=window_source)


class VolumeRenderBackend:
    # Quantitative, unshaded PET keeps its physical image-grid convention.
    use_index_grid = True
    padding = "ct"
    _texture_limit = None
    _texture_probe_complete = False
    # Pay for a separate surface activation only if a full-grid copy could be large.
    _PROBE_MIN_BYTES = 256 * 1024 * 1024
    _ASYNC_MASK_VOXELS = 16 * 1024 * 1024
    _preview_grids = ()
    _lossy_history = False
    _preview_overlay = None

    def __init__(self, widget):
        self.widget = widget
        self.window = widget.GetRenderWindow()
        self.window.SetMultiSamples(0)
        self.renderer = vtkRenderer()
        self.renderer.SetBackground(2/255, 7/255, 14/255)
        self.window.AddRenderer(self.renderer)
        # A binary GPU mask excludes voxels in composite, MIP and additive
        # rendering without substituting an intensity that windowing can reveal.
        self.mapper = vtkOpenGLGPUVolumeRayCastMapper()
        self.mapper.SetBlendModeToComposite()
        # Keep the same ray step while dragging and after release. VTK's
        # interactive adjustment otherwise trades sampling quality for its
        # requested frame rate, which makes the volume visibly blur and then
        # snap back when interaction stops.
        self.mapper.SetAutoAdjustSampleDistances(False)
        self.mapper.SetLockSampleDistanceToInputSpacing(False)
        self.mapper.SetImageSampleDistance(1.0)
        self.mapper.SetMaskTypeToBinary()
        self.actor = vtkVolume()
        guard_volume_rays(self.actor)
        self.actor.SetMapper(self.mapper)
        self.properties = vtkVolumeProperty()
        self.properties.SetInterpolationTypeToLinear()
        self.properties.ShadeOn()
        self.properties.SetAmbient(0.3)
        self.properties.SetDiffuse(0.7)
        self.properties.SetSpecular(0.15)
        self.actor.SetProperty(self.properties)
        self.renderer.AddVolume(self.actor)
        self.selection_data = vtkPolyData()
        selection_mapper = vtkPolyDataMapper2D()
        selection_mapper.SetInputData(self.selection_data)
        coordinate = vtkCoordinate()
        coordinate.SetCoordinateSystemToNormalizedViewport()
        selection_mapper.SetTransformCoordinate(coordinate)
        self.selection_actor = vtkActor2D()
        self.selection_actor.SetMapper(selection_mapper)
        self.selection_actor.GetProperty().SetColor(1, 0.8, 0.2)
        self.selection_actor.GetProperty().SetLineWidth(2)
        self.selection_actor.SetVisibility(False)
        self.renderer.AddViewProp(self.selection_actor)
        self.renderer.GetActiveCamera().ParallelProjectionOn()
        self.orientation_actor, self.cube, self.cube_surface = create_orientation_marker()
        self.marker = vtkOrientationMarkerWidget()
        self.marker.SetOrientationMarker(self.orientation_actor)
        self.marker.SetInteractor(self.window.GetInteractor())
        self.marker.SetCurrentRenderer(self.renderer)
        # Antialias the small orientation overlay without changing volume
        # sampling or enabling MSAA on the GPU volume render window.
        self.marker.GetRenderer().UseFXAAOn()
        self._initialized = False
        self.volume = None
        self._image = None
        self._pixels = None
        self._full_texture_key = None
        self._texture_caps = {}
        self._sample_distance = None
        self._applied_display = None
        self._mask_source = None
        self._mask_image = self._mask_pixels = None
        self._error = False
        self._error_details = []
        self._observers = [(obj, obj.AddObserver("ErrorEvent", self._on_error))
                           for obj in (self.window, self.mapper)]

    @calldata_type(VTK_STRING)
    def _on_error(self, obj, event, detail=None):
        self._error = True
        if detail:
            text = str(detail).strip()
            self._error_details.append(text)
            logger.error("VTK %s: %s", event, text)

    def _check_render_errors(self):
        if self._error:
            detail = self._error_details[-1][:1500] if self._error_details else ""
            raise RuntimeError(_msg('text.0019') + ("\n" + detail if detail else ""))

    def _read_texture_limit(self):
        if not isinstance(self.window, vtkOpenGLRenderWindow):
            return None
        # The interactor is ready but the first Render has not happened yet.
        # Query this native context, not the one used by the Qt Quick scene.
        if not self.window.IsCurrent():
            self.window.Initialize()
            self.window.MakeCurrent()
        return vtkTextureObject.GetMaximumTextureSize3D(self.window)

    def _update_texture_limit(self, volume=None):
        if self._texture_limit is not None:
            return False
        limit = self._read_texture_limit()
        if limit is None or limit < 2:
            return False
        source = self.volume if volume is None else volume
        previous = self.preparation_key(source)
        self._texture_limit = limit
        return self.preparation_key(source) != previous

    def _can_allocate_texture(self, shape):
        # Match vtkVolumeTexture's proxy check for a single float32 scalar.
        # Run only on the GUI thread with this view's initialized GL context.
        if not self.window.IsCurrent():
            self.window.MakeCurrent()
        probe = vtkTextureObject()
        probe.SetContext(self.window)
        try:
            probe.SetInternalFormat(0x822E)  # GL_R32F
            probe.SetFormat(0x1903)  # GL_RED
            return probe.AllocateProxyTexture3D(*shape[::-1], 1, VTK_FLOAT)
        finally:
            probe.ReleaseGraphicsResources(self.window)

    def _texture_sources(self, volume=None):
        return (self.volume if volume is None else volume,)

    def needs_texture_probe(self, volume):
        return (not self._texture_probe_complete and self._texture_limit is None
                and any(v.modality_pixels.nbytes >= self._PROBE_MIN_BYTES for v in self._texture_sources(volume)))

    def probe_texture_capacity(self, volume):
        """Query the exposed native surface before allocating a large padded copy."""
        with self._track_render_errors():
            self._ensure_texture_capacity(volume)

    def _ensure_texture_capacity(self, volume=None):
        if not self._initialized:
            self._initialize_graphics()
        if self._texture_probe_complete:
            return self._check_texture_capacity(volume)
        # The interactor can survive a failed first query. Retry on this
        # context without trusting a partial CT/PET result or initializing
        # the widget twice. An unknown limit without a VTK error is valid.
        try:
            grid_changed = self._update_texture_limit(volume)
            self._check_render_errors()
            reduced = self._check_texture_capacity(volume)
        except Exception:
            self._texture_limit = None
            self._texture_caps = {}
            raise
        self._texture_probe_complete = True
        return grid_changed or reduced

    def _check_texture_capacity(self, volume=None):
        # The device's per-axis maximum alone cannot guarantee that the
        # complete texture fits. Test once per shape and per native context.
        if self._texture_limit is None:
            return False
        changed = False
        for source in self._texture_sources(volume):
            shape = texture_shape(source.modality_pixels.shape, self._texture_limit)
            if shape in self._texture_caps:
                continue
            edge = supported_texture_edge(shape, self._can_allocate_texture)
            self._check_render_errors()
            if edge is None:
                raise RuntimeError(_msg('text.0019'))
            if edge < max(shape):
                logger.info("3D texture capacity reduced %s to %s", shape, texture_shape(shape, edge))
                changed = True
            self._texture_caps[shape] = edge
        return changed

    def texture_limit_for(self, volume):
        shape = texture_shape(volume.modality_pixels.shape, self._texture_limit)
        return self._texture_caps.get(shape, self._texture_limit)

    def _texture_key(self, volume):
        return volume_data_key(volume), texture_shape(volume.modality_pixels.shape, self.texture_limit_for(volume))

    def preparation_key(self, volume):
        return self._texture_key(volume)

    def preparation_request(self, volume):
        # On the first draw the GPU limit may only become known after VTK has
        # received a validated full grid. Reuse it without retaining a second
        # full padding replacement. A crop belongs to the current view only.
        limit = self.texture_limit_for(volume)
        if (limit is not None and self.volume is volume
                and self._full_texture_key == volume_data_key(volume)
                and max(self._pixels.shape) > limit):
            native = PreparedVolumeData(self._pixels, mask_pixels=self._source_validity_pixels)
            return fit_texture, (native, limit)
        return _prepare_texture, (volume, self.padding, limit)

    def _set_source_notices(self, grids, *sources):
        # Bind the notice to the installed textures, not to a pending load.
        self._preview_grids = grids
        self._lossy_history = any(source.representative_instance_meta.lossy_history for source in sources)

    def set_volume(self, volume, prepared=None):
        if prepared is None:
            prepare, args = self.preparation_request(volume)
            prepared = prepare(*args)
        image, pixels = volume_to_vtk(volume, prepared)
        geometry = volume.geometry
        # Use the same GPU geometry convention as Slicer: a unit IJK grid
        # transformed into patient LPS by the actor. Encoding anisotropic
        # spacing in vtkImageData instead produces different gradient lighting
        # in the GPU mapper (particularly visible on thick CT slices).
        if self.use_index_grid:
            matrix = vtkMatrix4x4()
            matrix.DeepCopy(geometry.voxel_to_patient[:, [2, 1, 0, 3]].ravel())
            image.SetOrigin(0, 0, 0)
            # Keep ray lengths in source index units for additive opacity.
            image.SetSpacing(*display_steps(volume.modality_pixels.shape, pixels.shape))
            image.SetDirectionMatrix(1, 0, 0, 0, 1, 0, 0, 0, 1)
            self.actor.SetUserMatrix(matrix)
        self.mapper.SetInputData(image)
        minimum_spacing = min(geometry.column_spacing, geometry.row_spacing, geometry.slice_spacing)
        # CT uses quarter-voxel sampling. MR uses half-voxel sampling, validated
        # against Slicer's Normal output: quarter-voxel steps can trigger macOS GPU
        # hangs in composite MR, even for a 256 x 256 x 192 volume.
        # Keep this fixed during interaction as well as after release.
        divisor = 2 if volume.representative_instance_meta.mr_parameters is not None else 4
        self._sample_distance = minimum_spacing / divisor if self.use_index_grid else minimum_spacing
        if pixels.shape != volume.modality_pixels.shape:
            self._sample_distance = max(self._sample_distance, preview_ray_step(volume, index_grid=self.use_index_grid))
        self.mapper.SetSampleDistance(self._sample_distance)
        self._image, self._pixels, self.volume = image, pixels, volume
        native = volume.modality_pixels.shape
        self._full_texture_key = (volume_data_key(volume)
                                  if pixels.shape == native and isinstance(prepared, DisplayTexture)
                                  and prepared.finite_range is not None else None)
        grids = (("", native, pixels.shape),) if pixels.shape != native else ()
        self._set_source_notices(grids, volume)
        self._applied_display = None
        # The VTK mask already encodes validity as 0/255. Release the separate
        # boolean grid after texture preparation, even while this tab stays open.
        self._source_validity_pixels = prepared.mask_pixels
        self._mask_source = object()  # Force first application, including None.
        self._mask_image = self._mask_pixels = None
        self.apply_mask(None)

    def mask_preparation_request(self, mask):
        """Only the immutable arrays and grid extents may enter the worker."""
        if (mask is None or mask is self._mask_source or self._pixels is None
                or self.volume.modality_pixels.size < self._ASYNC_MASK_VOXELS):
            return None
        return prepare_edit_mask, (mask, self.volume.modality_pixels.shape, self._pixels.shape,
                                   self._source_validity_pixels)

    def apply_mask(self, mask):
        if mask is self._mask_source:
            return
        pixels = getattr(self, "_source_validity_pixels", None)
        if mask is not None:
            pixels = prepare_edit_mask(mask, self.volume.modality_pixels.shape, self._pixels.shape, pixels)
        self.install_edit_mask(mask, pixels)

    def install_edit_mask(self, source_mask, pixels):
        if pixels is None:
            self.mapper.SetMaskInput(None)
            self._mask_image = self._mask_pixels = None
        else:
            image = vtkImageData()
            image.CopyStructure(self._image)
            image.GetPointData().SetScalars(numpy_to_vtk(pixels.ravel(), deep=False))
            self.mapper.SetMaskInput(image)
            self._mask_image, self._mask_pixels = image, pixels
        self._mask_source = source_mask

    def set_selection(self, points, size):
        self.selection_actor.SetVisibility(bool(points) and size is not None)
        if not points or size is None:
            return
        vertices, lines = vtkPoints(), vtkCellArray()
        for x, y in points:
            vertices.InsertNextPoint(x/max(1, size[0]), 1-y/max(1, size[1]), 0)
        lines.InsertNextCell(len(points)+1)
        for index in range(len(points)):
            lines.InsertCellPoint(index)
        lines.InsertCellPoint(0)
        self.selection_data.SetPoints(vertices)
        self.selection_data.SetLines(lines)
        self.selection_data.Modified()

    def apply_display(self, state):
        if self.volume is None:
            return
        preset = VOLUME_PRESET_BY_ID[state.preset_id]
        if state.window is None:
            state = replace(state, window=preset.default_window or self.volume.default_window)
        if state == self._applied_display:
            return
        # Source MONOCHROME1 polarity also applies to MR volume presentation.
        negative = (preset.group == "MR" and self.volume.representative_instance_meta.photometric_interpretation == "MONOCHROME1")
        if negative:
            preset = replace(preset, colors=tuple((1-p, r,g,b) for p,r,g,b in reversed(preset.colors)),
                             opacity=tuple((1-p,a) for p,a in reversed(preset.opacity)))
        additive = preset.blend_mode == VolumeBlendMode.ADDITIVE
        opacity_scale = 1.0
        if additive:
            # VTK already corrects additive opacity for sample distance. Scale
            # by the opacity unit distance, not the ray step: applying the step
            # twice makes XRay darker when sampling becomes denser.
            g = self.volume.geometry
            unit = preset.opacity_unit_distance
            diagonal = np.linalg.norm(((g.columns-1)*g.column_spacing,
                                       (g.rows-1)*g.row_spacing,
                                       (g.slice_count-1)*g.slice_spacing))
            opacity_scale = min(1.0, 3*unit/max(unit, diagonal))
            self.mapper.SetBlendModeToAdditive()
        else:
            if preset.blend_mode == VolumeBlendMode.MIP:
                if negative: self.mapper.SetBlendModeToMinimumIntensity()
                else: self.mapper.SetBlendModeToMaximumIntensity()
            else:
                self.mapper.SetBlendModeToComposite()
        colors, opacity = create_transfer_functions(preset, state.window, opacity_scale)
        self.properties.SetColor(colors)
        self.properties.SetScalarOpacity(opacity)
        self.properties.SetScalarOpacityUnitDistance(preset.opacity_unit_distance)
        self.properties.SetShade(preset.shade)
        self.properties.SetAmbient(preset.ambient)
        self.properties.SetDiffuse(preset.diffuse)
        self.properties.SetSpecular(preset.specular)
        self.properties.SetSpecularPower(preset.specular_power)
        self._applied_display = state

    def apply_state(self, state):
        if self.volume is None:
            return
        width, height = max(1, self.widget.width()), max(1, self.widget.height())
        geometry = getattr(self, "camera_geometry", self.volume.geometry)
        p = camera_parameters(geometry, state, (width, height))
        camera = self.renderer.GetActiveCamera()
        camera.SetPosition(*p["position"])
        camera.SetFocalPoint(*p["focal"])
        camera.SetViewUp(*p["up"])
        camera.SetParallelScale(p["scale"])
        camera.SetClippingRange(*p["clipping"])
        # Final display contrast only. Never change voxel data or the user's
        # window, and reset immediately on a mode or grid change.
        contrast = 1.0
        if self._preview_grids and self.mapper.GetBlendMode() == self.mapper.ADDITIVE_BLEND:
            contrast = projection_window(geometry, camera.GetDirectionOfProjection())
        self.mapper.SetFinalColorWindow(contrast)
        self.mapper.SetFinalColorLevel(contrast / 2)
        # Size in logical pixels: shrink the orientation aid with a small MPR
        # cell, retain readable labels normally, and cap its share in tiny cells.
        short_side = min(width, height)
        edge = min(96, max(48, short_side * .18), short_side * .25)
        margin = min(12, max(2, short_side * .025), (short_side-edge)/2)
        self.marker.SetViewport((width-margin-edge)/width, (height-margin-edge)/height,
                                (width-margin)/width, (height-margin)/height)

    def render(self, state, interactive=False, display_state=None, mask=None):
        if self.volume is None:
            return
        with self._track_render_errors():
            return self._render_frame(state, display_state, mask)

    @contextmanager
    def _track_render_errors(self):
        self._error = False
        self._error_details.clear()
        # Shader/texture errors originate below the mapper and do not always
        # propagate to its ErrorEvent. Scope the global sink to this GUI draw.
        output = vtkOutputWindow.GetInstance()
        observer = output.AddObserver("ErrorEvent", self._on_error)
        try:
            yield
            self._check_render_errors()
        finally:
            output.RemoveObserver(observer)

    def _initialize_graphics(self):
        # VTK may fall back to a headless window when native OpenGL fails.
        # It cannot present into QVTK's native child; OSMesa can even claim
        # support with no runtime DLL and crash on the first GL call.
        if self.window.GetClassName() in {"vtkOSOpenGLRenderWindow", "vtkEGLRenderWindow"}:
            logger.error("Native 3D requires a window-backed OpenGL context; got %s",
                         self.window.GetClassName())
            raise RuntimeError(_msg('volume.openGLUnavailable'))
        if not self.window.SupportsOpenGL():
            logger.error("3D OpenGL unavailable: %s", self.window.GetOpenGLSupportMessage())
            raise RuntimeError(_msg('volume.openGLUnavailable'))
        # Initialize normally requests a draw before the camera, orientation
        # marker and ray budget are set. Present only the configured frame.
        interactor = self.window.GetInteractor()
        enabled = interactor.GetEnableRender()
        interactor.EnableRenderOff()
        try:
            self.widget.Initialize()
        finally:
            interactor.SetEnableRender(enabled)
        self._check_render_errors()
        # Input is handled by the Python controller, not the default VTK style.
        interactor.SetInteractorStyle(None)
        self.marker.SetEnabled(True)
        self.marker.InteractiveOff()
        self._initialized = True
        logger.info("3D graphics capabilities: %s", self.window.ReportCapabilities())

    def _render_frame(self, state, display_state, mask):
        self.apply_display(display_state or VolumeDisplayState())
        self.apply_mask(mask)
        if self._ensure_texture_capacity():
            # Skip the oversized draw. The worker prepares the final grid once.
            return False
        self.apply_state(state)
        if hasattr(self, "mpr_reference"):
            self.mpr_reference.project_marker(self.widget.devicePixelRatioF())
        # DesiredUpdateRate also feeds VTK's interactive quality heuristics.
        # Keep it identical so an interactive render and its settled render
        # use the same quality path. The host already coalesces pointer events.
        self.window.SetDesiredUpdateRate(0.01)
        # Bound screen-space rays on HiDPI/large windows. Preserve full voxel
        # data, physical ray step, transfer functions and crop/validity masks.
        # Use the same setting during dragging and at rest to avoid popping.
        width, height = self.window.GetSize()
        self.mapper.SetImageSampleDistance(min(4.0, max(1.0, math.sqrt(width * height / 1_000_000))))
        if self._preview_grids or self._lossy_history:
            if self._preview_overlay is None:
                from .volume_preview_label import PreviewLabel
                self._preview_overlay = PreviewLabel(self.renderer)
            self._preview_overlay.show(self._preview_grids, width, height, self.widget.devicePixelRatioF(),
                                       lossy=self._lossy_history)
        elif self._preview_overlay is not None:
            self._preview_overlay.hide()
        self.window.Render()
        return True

    def _input_images(self):
        return self._image, self._mask_image

    def dispose(self):
        if self.mapper is None:
            return
        # numpy_to_vtk(deep=False) attaches the NumPy owner to the Python
        # scalar wrapper. Keep that wrapper alive until VTK has dropped its
        # native references, otherwise it can retain a whole study until the
        # next collection or VTK call. Include mask and fusion inputs.
        scalars = [image.GetPointData().GetScalars()
                   for image in self._input_images() if image is not None]
        self._release_scene()
        del scalars

    def _release_scene(self):
        if self._initialized:
            self.marker.SetEnabled(False)
        self.marker.SetInteractor(None)
        for obj, observer in self._observers:
            obj.RemoveObserver(observer)
        self._observers.clear()
        self.renderer.RemoveAllViewProps()
        self._preview_overlay = None
        self.mapper.RemoveAllInputs()
        self.mapper.SetMaskInput(None)
        # A rendered mapper can still own a shallow copy of the input.
        self.actor.SetMapper(None)
        self.mapper = None
        self.window.RemoveRenderer(self.renderer)
        self.widget.Finalize()
        self.volume = self._image = self._pixels = self._sample_distance = None
        self._full_texture_key = None
        self._applied_display = None
        self._mask_source = self._mask_image = self._mask_pixels = None
        self._source_validity_pixels = None
