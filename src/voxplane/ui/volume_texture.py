"""Build a display grid within the active device's 3D texture limit.

These arrays belong exclusively to VTK. All edits, measurements and the reslicer
continue to use the source volume, including its original geometry and padding.
"""
from dataclasses import dataclass, field, replace
import math
from weakref import ReferenceType, ref

import numpy as np

from isotome_core.volume_storage import empty_voxel_grid
from voxplane.i18n import message as _msg
from voxplane.core.render_cancellation import check_render_cancelled
from voxplane.core.volume_edit_storage import PackedEditMask
from voxplane.core.volume_render_data import (
    PreparedVolumeData, fusion_padding_parameters, masked_padding_parameters, validate_render_grid,
)


def _texture_range(pixels):
    """Read both extrema while each block is hot, without flattening strided views."""
    if pixels.dtype != np.float32 or not pixels.size:
        return None
    block_size = 1 << 20
    if not pixels.flags.c_contiguous or pixels.size <= block_size:
        check_render_cancelled()
        low, high = float(pixels.min()), float(pixels.max())
        return (low, high) if math.isfinite(low) and math.isfinite(high) else None
    flat = pixels.reshape(-1)
    low, high = math.inf, -math.inf
    for start in range(0, flat.size, block_size):
        check_render_cancelled()
        block = flat[start:start + block_size]
        a, b = float(block.min()), float(block.max())
        # Python's min/max can silently discard a NaN in a later block.
        if not (math.isfinite(a) and math.isfinite(b)):
            return None
        low, high = min(a, low), max(b, high)
    return low, high


@dataclass(frozen=True, slots=True)
class DisplayTexture(PreparedVolumeData):
    # Compute bounds on the worker, after any padding and resampling. They
    # describe the final GPU input. They match the source range only when
    # the original voxel buffer itself is used without conversion.
    finite_range: tuple[float, float] | None = field(init=False, default=None)
    # A converted/preview texture can lose source peaks or contain a fill
    # value. Keep its CT interaction span separate from VTK's scalar range.
    window_span: tuple[ReferenceType, float] | None = field(default=None, kw_only=True)

    def span_for(self, pixels):
        if self.pixels is pixels and self.finite_range is not None:
            low, high = self.finite_range
            return high - low
        if self.window_span is not None and self.window_span[0]() is pixels:
            return self.window_span[1]
        return None

    def __post_init__(self):
        object.__setattr__(self, "finite_range", _texture_range(self.pixels))


def texture_shape(shape, limit):
    if limit is None or max(shape) <= limit:
        return shape
    if limit < 2:
        raise ValueError("Cannot preserve both endpoints of the volume")
    return tuple(min(n, limit) for n in shape)


def supported_texture_edge(shape, accepts):
    """Keep the largest tested common edge that still preserves both ends."""
    if accepts(shape):
        return max(shape)
    good, bad = 1, max(shape)
    while bad - good > 1:
        trial = (good + bad) // 2
        if accepts(texture_shape(shape, trial)):
            good = trial
        else:
            bad = trial
    return good if good >= 2 else None


def _sample_position(index, length, count):
    # Exact source planes must never include their neighbour (even if its
    # value is NaN). Integer division also fixes both endpoints exactly.
    plane, remainder = divmod(index * (length - 1), count - 1)
    return plane, remainder / (count - 1)


def _blend_planes(first, second, weight, dest, temp):
    np.multiply(first, 1.0 - weight, out=dest)
    np.multiply(second, weight, out=temp)
    np.add(dest, temp, out=dest)


def masked_depth_preview(volume, padding, shape):
    """Reduce a padded stack directly, without three full-size display copies."""
    source = volume.modality_pixels
    low, high, fill = masked_padding_parameters(volume, source, padding)
    pixels, valid, mask = _depth_preview(source, shape, fill, masked=True)
    return PreparedVolumeData(pixels, valid, mask, valid_range=(low, high))


def fusion_depth_preview(volume, padding, shape):
    """Resample one fusion layer without creating a padded native texture."""
    source = volume.modality_pixels
    validate_render_grid(volume.geometry, source.shape)
    bounds, fill = fusion_padding_parameters(source, padding)
    if fill is None:
        pixels = resize_grid(source, shape)
    else:
        pixels, _, _ = _depth_preview(source, shape, fill, masked=False)
    span = (ref(source), bounds[1] - bounds[0]) if bounds is not None else None
    return DisplayTexture(pixels, valid_range=bounds if fill is not None else None, window_span=span)


def _depth_preview(source, shape, fill, *, masked):
    """Use exactly the two source neighbours and their validity per target plane."""
    pixels = empty_voxel_grid(shape)
    valid = empty_voxel_grid(shape, dtype=np.bool_) if masked else None
    mask = empty_voxel_grid(shape, dtype=np.uint8) if masked else None
    scratch = None if masked else np.empty(shape[1:], dtype=np.bool_)
    other = np.empty(shape[1:], dtype=np.float32)
    visible = np.empty(shape[1:], dtype=np.bool_)

    def read(index, values, finite):
        np.isfinite(source[index], out=finite)
        values[:] = source[index]
        np.copyto(values, fill, where=~finite)

    for j, plane in enumerate(pixels):
        check_render_cancelled()
        i, weight = _sample_position(j, source.shape[0], shape[0])
        current = valid[j] if masked else scratch
        read(i, plane, current)
        if weight:
            # Substitute before blending, matching the full texture even at
            # masked neighbours that contribute to GPU linear interpolation.
            read(i + 1, other, visible)
            _blend_planes(plane, other, weight, plane, other)
            np.logical_and(current, visible, out=current)
        if masked:
            np.multiply(current, np.uint8(255), out=mask[j])
        elif weight:
            # Fusion has no per-layer VTK mask. A single missing neighbour
            # invalidates the sample, not just its contribution to the blend.
            np.copyto(plane, fill, where=~current)
    return pixels, valid, mask


def resize_grid(values, shape):
    """Separable linear interpolation at matching physical positions, bounded temporary storage.

    A point is visible only if every contributing source point is visible. Using
    nearest-neighbour masking next to a linearly interpolated intensity could
    reintroduce an excluded or padding voxel in the preview.
    """
    if values.shape == shape:
        return values
    if values.ndim != 3 or len(shape) != 3:
        raise ValueError("Expected a 3D display grid")
    # Boolean validity and VTK's 0/255 byte masks have the same intersection
    # rule. Keep their encodings so neither needs an extra full-grid copy.
    binary = values.dtype in (np.bool_, np.uint8)
    for axis, count in enumerate(shape):
        length = values.shape[axis]
        if count == length:
            continue
        if not 2 <= count < length:
            raise ValueError("Invalid 3D display extent")
        dims = list(values.shape)
        dims[axis] = count
        check_render_cancelled()
        result = empty_voxel_grid(dims, dtype=values.dtype)
        source = np.moveaxis(values, axis, 0)
        target = np.moveaxis(result, axis, 0)
        temp = None if binary else np.empty(source.shape[1:], dtype=source.dtype)
        for j, plane in enumerate(target):
            check_render_cancelled()
            i, weight = _sample_position(j, length, count)
            if not weight:
                plane[:] = source[i]
            elif binary:
                np.minimum(source[i], source[i+1], out=plane)
            else:
                _blend_planes(source[i], source[i+1], weight, plane, temp)
        values = result
    return values


def prepare_edit_mask(mask, source_shape, shape, validity):
    """Intersect crop, bed and padding into a C-order VTK 0/255 mask.

    Source masks may be read-only, flipped or broadcast. Reduce along depth
    first so a long stack never needs another full-size combined mask.
    """
    layers = mask if isinstance(mask, tuple) else (mask,)
    if any(layer.shape != source_shape for layer in layers):
        raise ValueError(_msg('text.0018'))
    check_render_cancelled()
    depth, rows, cols = source_shape
    # Only byte-aligned planes can be intersected directly in packed form.
    # Select source neighbours before unpacking, just like the dense path.
    packed = all(isinstance(layer, PackedEditMask) for layer in layers)
    if packed:
        planes = tuple(layer.byte_planes() for layer in layers)
        packed = all(plane is not None for plane in planes)
        if packed:
            layers = planes
    target = empty_voxel_grid((shape[0], rows, cols), dtype=np.uint8)
    in_plane = (rows, cols) == shape[1:]

    def write(index, inputs):
        out = target[index]
        factor = validity[index] if in_plane and validity is not None else np.uint8(255)
        if packed:
            merged = inputs[0]
            if len(inputs) > 1:
                merged = np.bitwise_and(merged, inputs[1])
                for extra in inputs[2:]:
                    np.bitwise_and(merged, extra, out=merged)
            bits = np.unpackbits(merged).reshape(out.shape)
        elif len(inputs) == 1:
            bits = inputs[0] if inputs[0].dtype == np.bool_ else np.not_equal(inputs[0], 0)
        else:
            # Keep a bounded Boolean slab separate from the output. Rewriting
            # the whole VTK buffer in place serializes two large memory passes.
            bits = np.logical_and(inputs[0], inputs[1])
            for extra in inputs[2:]:
                np.logical_and(bits, extra, out=bits)
        np.multiply(bits, factor, out=out, dtype=np.uint8)

    if depth == shape[0]:
        # Limit the temporary intersection to 1 MiB or one source plane.
        count = max(1, (1 << 20) // (rows * cols))
        for start in range(0, depth, count):
            check_render_cancelled()
            sl = slice(start, start + count)
            write(sl, [layer[sl] for layer in layers])
    else:
        for j in range(shape[0]):
            check_render_cancelled()
            i, weight = _sample_position(j, depth, shape[0])
            inputs = [layer[i] for layer in layers]
            if weight:
                inputs.extend(layer[i+1] for layer in layers
                              if not isinstance(layer, np.ndarray) or layer.strides[0])
            write(j, inputs)
    if not in_plane:
        target = resize_grid(target, shape)
        if validity is not None:
            np.minimum(target, validity, out=target)
    return target


def fit_texture(prepared, limit, *, fusion_source=None, window_source=None):
    data = _fit_grid(prepared, limit, fusion_source)
    span = None
    if window_source is not None and data.pixels is not window_source:
        if prepared.valid_range is not None and window_source.dtype == np.float32:
            low, high = prepared.valid_range
        else:
            low = float(np.fmin.reduce(window_source, axis=None))
            high = float(np.fmax.reduce(window_source, axis=None))
        if math.isfinite(low) and math.isfinite(high):
            span = ref(window_source), high - low
    return DisplayTexture(data.pixels, data.validity, data.mask_pixels,
                          valid_range=data.valid_range, window_span=span)


def _fit_grid(prepared, limit, fusion_source):
    shape = texture_shape(prepared.pixels.shape, limit)
    if shape == prepared.pixels.shape:
        return prepared
    pixels = resize_grid(prepared.pixels, shape)
    if prepared.validity is not None:
        valid = resize_grid(prepared.validity, shape)
        mask = np.multiply(valid, np.uint8(255), dtype=np.uint8, order="C")
        return replace(prepared, pixels=pixels, validity=valid, mask_pixels=mask)
    if prepared.mask_pixels is not None:
        return replace(prepared, pixels=pixels, mask_pixels=resize_grid(prepared.mask_pixels, shape))
    if fusion_source is not None and prepared.pixels is not fusion_source:
        # The fusion mapper uses the layer's padding value instead of a mask.
        # Do not interpolate that sentinel into an otherwise valid intensity.
        valid = np.isfinite(fusion_source)
        if not valid.all():
            first_invalid = valid.argmin()
            pixels[~resize_grid(valid, shape)] = prepared.pixels.flat[first_invalid]
    return replace(prepared, pixels=pixels)


def display_steps(source_shape, display_shape):
    """Distance between texture samples in original IJK units, ordered x, y, z."""
    return tuple((n-1)/(m-1) if n != m else 1.0
                 for n, m in zip(source_shape[::-1], display_shape[::-1], strict=True))


def preview_ray_step(volume, *, index_grid):
    # A hardware-limited preview may still span thousands of source voxels.
    # Keep the work per ray bounded even when the camera looks along that axis.
    extent = np.asarray(volume.modality_pixels.shape, dtype=float) - 1
    if not index_grid:
        g = volume.geometry
        extent *= (g.slice_spacing, g.row_spacing, g.column_spacing)
    return float(np.linalg.norm(extent) / 3072)


def projection_window(geometry, direction):
    # The additive preset scales opacity by the volume diagonal. Looking
    # across a long stack, no ray can traverse more than the box chord.
    # Allow twofold variation before lifting very dark side projections.
    lengths = np.array([(geometry.columns-1)*geometry.column_spacing,
                        (geometry.rows-1)*geometry.row_spacing,
                        (geometry.slice_count-1)*geometry.slice_spacing])
    axes = np.array([geometry.column_index_direction_patient,
                     geometry.row_index_direction_patient,
                     geometry.slice_index_direction_patient])
    cosines = np.abs(axes @ np.asarray(direction))
    valid = (lengths > 0) & (cosines > 1e-8)
    if not valid.any():
        return 1.0
    chord = np.min(lengths[valid] / cosines[valid])
    # Increase exposure continuously as the untraversed length exceeds
    # the chord. Keep black fixed and cap the gain on very thin views.
    gain = np.clip((lengths.max() - chord) / chord, 1.0, 8.0)
    return float(1.0 / gain)
