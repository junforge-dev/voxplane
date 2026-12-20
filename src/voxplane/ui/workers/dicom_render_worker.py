from voxplane.i18n import message as _msg
import logging
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from dataclasses import replace

import numpy as np
from PySide6.QtCore import QObject, Signal, Slot

from voxplane.ui.measurement_source import pixel_fingerprint, pet_frame_fingerprint
from voxplane.core.color_maps import apply_color_map
from voxplane.core.display_mapping import map_display
from voxplane.model.display_mapping import SourcePalette
from voxplane.core.render_cancellation import render_cancellation, check_render_cancelled
from isotome_core.source_identity import check_source_revision
from voxplane.core.volume_manager import VolumeManager
from voxplane.core.dicom_scanner import stack_phase_key
from voxplane.core.dicom_loader import DicomLoader
from voxplane.core.mr import validate_mr_series, automatic_mr_window
from voxplane.core.mpr_sampling import desktop_reslicer
from voxplane.core.pet import validate_pet_2d_series
from voxplane.model import (
    FrameDisplayMeta,
    ImageGeometryMeta,
    InstanceDisplayMeta,
    MprFrame,
    MontageRenderRequest,
    MontageRenderResult,
    PixelSpacing,
    PixelValueMeta,
    MprRenderRequest,
    RenderFailure,
    RenderRequest,
    RenderResult,
    StackRenderRequest,
    WindowLevel,
)
from voxplane.application.series_catalog import SeriesCatalog
from voxplane.application.view_capabilities import display_spacing, physical_spacing
from voxplane.model.render_models import MprRenderResult, StackRenderResult
from voxplane.model.render_models import VolumeLoadRequest, VolumeLoadResult
from voxplane.core.pet_reconstruction import PetReconstructor
from voxplane.model.render_models import PetBatchRenderRequest

logger = logging.getLogger(__name__)

MONTAGE_CACHE_BYTES = 128 * 1024 * 1024
PARALLEL_FINGERPRINT_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class _CachedMontageFrame:
    modality_pixels: np.ndarray | None
    default_window: WindowLevel
    instance_meta: InstanceDisplayMeta
    automatic_window: WindowLevel | None = None
    color_image: np.ndarray | None = field(default=None, compare=False, repr=False)
    pixel_value_meta: PixelValueMeta = PixelValueMeta()
    window_pixels: np.ndarray | None = field(default=None, compare=False, repr=False)
    supplemental_overlay: np.ndarray | None = field(default=None, compare=False, repr=False)
    source_palette: SourcePalette | None = field(default=None, compare=False, repr=False)

    @property
    def nbytes(self):
        lut = self.instance_meta.voi_lut
        arrays = (self.modality_pixels, self.window_pixels, self.supplemental_overlay, self.color_image)
        return (sum(a.nbytes for a in arrays if a is not None)
                + (len(lut.values) if lut else 0)
                + (self.source_palette.colors.nbytes if self.source_palette else 0))


class _MontageFrameCache:
    """Worker-thread-only, byte-bounded cache of decoded modality frames."""

    def __init__(self, maximum_bytes: int = MONTAGE_CACHE_BYTES) -> None:
        self._maximum_bytes = max(0, int(maximum_bytes))
        self._total_bytes = 0
        self._items: OrderedDict[
            tuple, _CachedMontageFrame
        ] = OrderedDict()

    @property
    def total_bytes(self) -> int:
        return self._total_bytes

    def get(self, key: tuple) -> _CachedMontageFrame | None:
        value = self._items.get(key)
        if value is not None:
            self._items.move_to_end(key)
        return value

    def put(
        self,
        key: tuple,
        value: _CachedMontageFrame,
    ) -> None:
        byte_count = int(value.nbytes)
        previous = self._items.pop(key, None)
        if previous is not None:
            self._total_bytes -= int(previous.nbytes)

        # A single frame larger than the budget is still renderable; it simply
        # is not retained after this request.
        if byte_count > self._maximum_bytes:
            return

        self._items[key] = value
        self._total_bytes += byte_count
        while self._total_bytes > self._maximum_bytes and self._items:
            _, evicted = self._items.popitem(last=False)
            self._total_bytes -= int(evicted.nbytes)

def _display_metadata(instance, metadata):
    if not instance.image_facts:
        return metadata
    scale = physical_spacing(instance)
    return replace(metadata, pixel_spacing=(scale.row, scale.column) if scale else None,
                   slice_thickness=None, slice_location=None, image_position=None)


class DicomRenderWorker(QObject):
    render_finished = Signal(object)
    render_failed = Signal(object)

    def __init__(self,
                 series_catalog: SeriesCatalog,
                 volume_manager: VolumeManager,
                 ):
        super().__init__()
        self.series_catalog = series_catalog
        self._volume_manager = volume_manager
        # The executor starts its single thread lazily. A worker handles one
        # request at a time and joins that request's hash before returning.
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="frame-fingerprint")
        self._fingerprints = pool
        self.destroyed.connect(lambda *_: pool.shutdown(wait=False))
        self._reset_decoders()

    def _reset_decoders(self):
        self._mpr_reslicer = desktop_reslicer()
        self._montage_cache = _MontageFrameCache()
        self._stack_loader = DicomLoader()
        self._pet_reconstructor = PetReconstructor(
            self.series_catalog, self._volume_manager, reslicer=self._mpr_reslicer)

    @Slot(object)
    def clear_caches(self, done):
        # Queued between requests so no render can see partially cleared caches.
        self._volume_manager.clear_cache()
        self._reset_decoders()
        done.set()

    @Slot(object)
    def handleRenderRequest(self, request: RenderRequest):
        with render_cancellation(getattr(request, "cancel_event", None)):
            self._render_request(request)

    def _render_request(self, request):
        logger.debug("Worker received render request: %s", request.request_id)

        try:
            check_render_cancelled()
            if isinstance(request, PetBatchRenderRequest):
                self.render_finished.emit(self._pet_reconstructor.render(request))
            elif isinstance(request, StackRenderRequest):
                self._handle_stack_request(request)
            elif isinstance(request, MontageRenderRequest):
                self._handle_montage_request(request)
            elif isinstance(request, MprRenderRequest):
                self._handle_plane_request(request)
            elif isinstance(request, VolumeLoadRequest):
                series = self.series_catalog.get_series(request.series_uid)
                if series is None:
                    raise LookupError(_msg('text.0548'))
                VolumeManager.validate_reconstruction_grid(series, allow_resampled_pet=True)
                volume = self._volume_manager.get_or_build(series)
                if getattr(series, "modality", "").upper() == "PT":
                    volume = volume.in_unit(request.value_unit)
                    if not np.isfinite(volume.modality_pixels).any():
                        raise ValueError(_msg('text.0549'))
                self.render_finished.emit(VolumeLoadResult(
                    response_id=request.request_id, viewport_id=request.viewport_id,
                    series_uid=request.series_uid, volume=volume,
                ))
            else:
                raise ValueError(
                    "Unsupported render request: "
                    f"{type(request)!r}"
                )
        except Exception as error:
            if not isinstance(error, InterruptedError):
                logger.exception(
                    "Render failed: request_id=%s viewport_id=%s",
                    request.request_id, request.viewport_id,
                )
            self.render_failed.emit(
                RenderFailure(
                    request_id=request.request_id,
                    viewport_id=request.viewport_id,
                    error=error,
                )
            )

    def _handle_montage_request(
        self,
        request: MontageRenderRequest,
    ) -> None:
        series = self.series_catalog.get_series(request.series_uid)
        if series is None:
            raise LookupError(
                "Series not found: "
                f"series_uid={request.series_uid}"
            )

        instances = series.instances
        if not instances:
            raise LookupError(
                "Series has no renderable instances: "
                f"series_uid={request.series_uid}"
            )

        slice_index = min(max(0, request.slice_index), len(instances) - 1)
        instance = instances[slice_index]
        if not instance.image_facts:
            validate_pet_2d_series(series)
            validate_mr_series(series)
        cache_key = (request.series_uid, instance.frame_identity, check_source_revision(instance),
                     series.pet_series_start)
        cached = self._montage_cache.get(cache_key)
        loader = DicomLoader()

        if cached is None:
            dataset, modality_pixels = self._stack_loader.read_frame(
                instance.path, instance.frame_index, expected_instance=instance)
            loaded = loader.load_dataset(dataset, None, False, modality_pixels=modality_pixels,
                                         pet_series_start=series.pet_series_start)
            cached = _CachedMontageFrame(
                window_pixels=loaded.window_pixels,
                supplemental_overlay=loaded.supplemental_overlay,
                source_palette=loaded.source_palette,
                color_image=loaded.image if loaded.pixel_value_meta.quantification == "color" else None,
                modality_pixels=None if loaded.modality_pixel is None else np.ascontiguousarray(
                    loaded.modality_pixel, dtype=np.float32),
                default_window=loaded.window,
                automatic_window=automatic_mr_window(modality_pixels) if not instance.image_facts and series.modality.upper() == "MR" else None,
                pixel_value_meta=loaded.pixel_value_meta,
                instance_meta=_display_metadata(instance, loaded.instance_meta),
            )
            self._montage_cache.put(cache_key, cached)

        is_mr = not instance.image_facts and series.modality.upper() == "MR"
        is_pet = not instance.image_facts and series.modality.upper() == "PT"
        inverted = request.inverted
        effective_window = cached.default_window
        image = cached.color_image
        if image is None:
            minimum = 0.01 if is_pet and cached.pixel_value_meta.is_suv else 0.001 if is_mr or is_pet else 1.0
            minimum = cached.instance_meta.minimum_window_width(minimum)
            window_unit = getattr(request, "window_unit", None)
            if request.window is not None and window_unit in (None, cached.pixel_value_meta.unit):
                if is_pet:
                    upper = max(request.window.center + request.window.width / 2, minimum)
                    effective_window = WindowLevel(upper / 2, upper)
                else:
                    effective_window = loader.normalize_window(request.window, minimum_width=minimum)
            image = loader.apply_window(
                modality_pixels=cached.window_pixels if cached.window_pixels is not None else cached.modality_pixels,
                target_window=effective_window,
                inverted=inverted if is_pet else cached.instance_meta.grayscale_inverted(inverted),
                minimum_width=minimum,
                voi_lut_function=cached.instance_meta.voi_lut_function,
                voi_lut=cached.instance_meta.voi_lut if request.window is None or request.prefer_voi_lut else None,
            )
        else:
            inverted = False
        image = map_display(image, cached.modality_pixels, cached.pixel_value_meta,
            cached.supplemental_overlay, cached.source_palette, request.display_mapping, request.color_map)
        pixel_spacing = display_spacing(instance)
        self.render_finished.emit(
            MontageRenderResult(
                response_id=request.request_id,
                series_uid=request.series_uid,
                viewport_id=request.viewport_id,
                view_type=request.view_type,
                slice_index=slice_index,
                image=image,
                # Retained thumbnails reuse these samples for live windowing.
                modality_pixel=cached.modality_pixels,
                frame_meta=FrameDisplayMeta(
                    slice_index=slice_index,
                    image_facts=instance.image_facts,
                    slice_count=len(instances),
                    window=effective_window,
                    source_window=cached.default_window if instance.image_facts else None,
                    instance_meta=cached.instance_meta,
                    automatic_window=cached.automatic_window,
                    pixel_value_meta=cached.pixel_value_meta,
                    window_pixels=cached.window_pixels,
                    supplemental_overlay=cached.supplemental_overlay,
                    source_palette=cached.source_palette,
                    inverted=inverted,
                    geometry=ImageGeometryMeta(
                        rows=instance.rows or image.shape[0],
                        columns=instance.columns or image.shape[1],
                        pixel_spacing=pixel_spacing,
                        image_position_patient=instance.image_position_patient,
                        image_orientation_patient=instance.image_orientation_patient,
                    ),
                ),
            )
        )

    def _load_stack_frame(self, **kwargs):
        """Overlap the read-only hash of a large scalar plane with its VOI mapping."""
        loader = self._stack_loader
        observe = getattr(loader, "observe_display_pixels", None)
        pool = self._fingerprints
        if observe is None or pool is None:
            return loader.load_a_dicom(**kwargs), None

        pending = None

        def start(pixels):
            nonlocal pending
            if (pending is not None or type(pixels) is not np.ndarray or pixels.ndim != 2
                    or pixels.nbytes < PARALLEL_FINGERPRINT_BYTES or not pixels.flags.c_contiguous):
                return
            check_render_cancelled()
            try:
                pending = pixels, pool.submit(pixel_fingerprint, pixels)
            except (RuntimeError, OSError, MemoryError):
                # Thread creation can fail after submit has enqueued the array.
                # Drop that queue and keep using the synchronous fingerprint.
                pool.shutdown(wait=False, cancel_futures=True)
                self._fingerprints = None

        try:
            with observe(start):
                loaded = loader.load_a_dicom(**kwargs)
        except BaseException:
            if pending is not None:
                wait((pending[1],))  # Preserve the original load failure.
            raise
        if pending is not None:
            pixels, future = pending
            digest = future.result()
            if loaded is not None and loaded.modality_pixel is pixels:
                return loaded, digest
        return loaded, None

    def _handle_stack_request(
        self,
        request: StackRenderRequest,
    ) -> None:
        try:
            series = self.series_catalog.get_series(request.series_uid)
            if series is None:
                raise LookupError(
                    "Series not found: "
                    f"series_uid={request.series_uid}"
                )
            instances = series.instances
            slice_count = len(instances)
            if slice_count == 0:
                raise LookupError(
                    "Series has no renderable instances: "
                    f"series_uid={request.series_uid}"
                )
            actual_slice_index = min(
                max(0, request.slice_index),
                slice_count - 1,
            )

            instance = instances[actual_slice_index]
            if not instance.image_facts:
                validate_pet_2d_series(series)
                validate_mr_series(series)
            dicom_load_result, displayed = self._load_stack_frame(
                instance_path=instance.path, expected_instance=instance,
                render_request=request,
                frame_index=instance.frame_index,
                pet_series_start=series.pet_series_start,
            )
            check_render_cancelled()
            if dicom_load_result is None:
                raise ValueError(
                    _msg('text.0550', value1=instance.path.name)
                )
            image = map_display(dicom_load_result.image, dicom_load_result.modality_pixel,
                dicom_load_result.pixel_value_meta, dicom_load_result.supplemental_overlay,
                dicom_load_result.source_palette, request.display_mapping, request.color_map)
            # Do the linear pixel scan on the worker. Keep the exact quantitative
            # domain for reports and the native PET plane for overlay matching.
            pixels = dicom_load_result.modality_pixel
            if displayed is None:
                displayed = pixel_fingerprint(pixels if pixels is not None else image)
            native = dicom_load_result.source_pixels
            calibrated = ""
            if native is not None:
                native_hash = displayed if native is pixels else pixel_fingerprint(native)
                calibrated = pet_frame_fingerprint(native_hash, dicom_load_result.pixel_value_meta)
            check_render_cancelled()
            result = StackRenderResult(
                source_revision=instance.source_revision,
                pixel_fingerprint=displayed,
                source_pixel_fingerprint=calibrated,
                response_id=request.request_id,
                series_uid=request.series_uid,
                viewport_id=request.viewport_id,
                view_type=request.view_type,
                image=image,
                modality_pixel=dicom_load_result.modality_pixel,
                frame_meta=FrameDisplayMeta(
                    slice_index=actual_slice_index,
                    slice_count=slice_count,
                    image_facts=instance.image_facts,
                    window=dicom_load_result.window,
                    source_window=dicom_load_result.source_window,
                    stack_phase=stack_phase_key(instance, series),
                    frame_of_reference_uid=instance.frame_of_reference_uid,
                    instance_meta=_display_metadata(instance, dicom_load_result.instance_meta),
                    inverted=dicom_load_result.inverted,
                    geometry=ImageGeometryMeta(
                        rows=instance.rows or 0,
                        columns=instance.columns or 0,
                        pixel_spacing=display_spacing(instance),
                        image_position_patient=instance.image_position_patient,
                        image_orientation_patient=instance.image_orientation_patient,
                    ),
                    pixel_value_meta=dicom_load_result.pixel_value_meta,
                    window_pixels=dicom_load_result.window_pixels,
                    supplemental_overlay=dicom_load_result.supplemental_overlay,
                    source_palette=dicom_load_result.source_palette,
                ),
            )
            self.render_finished.emit(result)
        except Exception as error:
            logger.exception(
                "Render failed: request_id=%s "
                "viewport_id=%s",
                request.request_id,
                request.viewport_id,
            )
            self.render_failed.emit(
                RenderFailure(
                    request_id=request.request_id,
                    viewport_id=request.viewport_id,
                    error=error,
                )
            )


    def _handle_plane_request(
        self,
        request: MprRenderRequest,
    ) -> None:
        series = self.series_catalog.get_series(request.series_uid)
        if series is None:
            raise LookupError(
                "Series not found: "
                f"series_uid={request.series_uid}"
            )

        volume = (
            self._volume_manager.get_or_build(series)
            if request.phase_identifier is None
            else self._volume_manager.get_or_build(
                series,
                phase_identifier=request.phase_identifier,
            )
        )
        volume = volume.in_unit(request.value_unit)
        resolved_frame = request.mpr_frame or MprFrame.standard_lps(
            volume.geometry.center_patient
        )
        view_grids = None
        grid_spec = request.mpr_grid
        if grid_spec is None:
            # 首次 MPR 请求同时生成三个视图的固定网格，
            # 由 TabController 保存并在后续旋转请求中复用。
            view_grids = self._mpr_reslicer.create_view_grids(
                volume,
                resolved_frame,
            )
            grid_spec = view_grids.for_plane(request.plane)
        mpr_slice = self._mpr_reslicer.reslice(
            volume=volume,
            plane=request.plane,
            frame=resolved_frame,
            view_roll_radians=request.view_roll_radians,
            grid_spec=grid_spec,
            grid_anchor=request.mpr_grid_anchor,
            projection_mode=request.projection_mode,
            slab_thickness_mm=request.slab_thickness_mm,
        )
        plane_pixels = mpr_slice.modality_pixels
        plane_geometry = mpr_slice.geometry
        pixel_spacing = PixelSpacing(
            row=plane_geometry.row_spacing,
            column=plane_geometry.column_spacing,
        )

        loader = DicomLoader()
        minimum = 0.01 if volume.pixel_value_meta.is_suv else 0.001 if getattr(series, "modality", "").upper() in ("PT", "MR") else 1.
        minimum = volume.representative_instance_meta.minimum_window_width(minimum)
        effective_window = loader.normalize_window(
            request.window or volume.default_window, minimum_width=minimum
        )
        image = loader.apply_window(
            modality_pixels=plane_pixels,
            target_window=effective_window,
            inverted=volume.representative_instance_meta.grayscale_inverted(request.inverted),
            minimum_width=minimum,
            voi_lut_function=volume.representative_instance_meta.voi_lut_function,
        )

        rows = plane_geometry.rows
        columns = plane_geometry.columns
        instance_meta = replace(
            volume.representative_instance_meta,
            instance_number=None,
            sop_instance_uid=None,
            frame_index=None,
            rows=rows,
            columns=columns,
            pixel_spacing=(
                pixel_spacing.row,
                pixel_spacing.column,
            ),
            image_position=plane_geometry.image_origin_patient,
            slice_location=plane_geometry.navigation_position_patient,
        )
        self.render_finished.emit(
            MprRenderResult(
                response_id=request.request_id,
                series_uid=request.series_uid,
                viewport_id=request.viewport_id,
                view_type=request.view_type,
                image=apply_color_map(image, request.color_map),
                modality_pixel=np.ascontiguousarray(
                    plane_pixels,
                    dtype=np.float32,
                ),
                frame_meta=FrameDisplayMeta(
                    slice_index=mpr_slice.slice_index,
                    slice_count=mpr_slice.slice_count,
                    window=effective_window,
                    instance_meta=instance_meta,
                    inverted=request.inverted,
                    geometry=ImageGeometryMeta(
                        rows=rows,
                        columns=columns,
                        pixel_spacing=pixel_spacing,
                        image_position_patient=(
                            plane_geometry.image_origin_patient
                        ),
                        image_orientation_patient=(
                            plane_geometry.image_orientation_patient
                        ),
                    ),
                    pixel_value_meta=volume.pixel_value_meta,
                ),
                mpr_frame=plane_geometry.frame,
                plane_geometry=plane_geometry,
                phase_identifier=request.phase_identifier,
                projection_mode=request.projection_mode,
                slab_thickness_mm=request.slab_thickness_mm,
                mpr_view_grids=view_grids,
                volume=volume,
            )
        )
