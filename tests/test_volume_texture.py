"""The GPU's 3D texture limit must never change the source grid or silently crop the display."""
from dataclasses import replace
import sys
from unittest.mock import Mock

import numpy as np
import pytest
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkRenderingOpenGL2 import vtkGenericOpenGLRenderWindow
from vtkmodules.vtkRenderingUI import vtkGenericRenderWindowInteractor

from test_dicom_tags import qt_app
from test_volume_view import volume
from voxplane.ui.volume_render_backend import VolumeRenderBackend
from voxplane.ui.volume_texture import resize_grid, texture_shape
from voxplane.ui.pet_volume_render_backend import PetVolumeRenderBackend


@pytest.mark.parametrize("padding", ["ct", "pet"])
def test_standalone_reuses_kernel_padding_mask_without_an_extra_volume_scan(volume, monkeypatch, padding):
    import isotome_core.volume_render_data as data
    from voxplane.ui.volume_render_backend import _prepare_texture

    arrays = []
    original = data._finite_mask

    def record(pixels):
        arrays.append(original(pixels))
        return arrays[-1]

    monkeypatch.setattr(data, "_finite_mask", record)
    source = volume.modality_pixels.astype(np.float32, copy=True)
    source[1, 0, 0] = np.nan
    target = replace(volume, modality_pixels=source)
    result = _prepare_texture(target, padding, None)
    assert len(arrays) == 1 and result.validity is arrays[0]
    assert result.mask_pixels[1, 0, 0] == 0 and result.mask_pixels[0, 0, 0] == 255
    assert np.isnan(source[1, 0, 0])
    for bad in (np.inf, -np.inf):
        source[1, 0, 0] = bad
        with pytest.raises(ValueError):
            _prepare_texture(target, padding, None)


def test_finite_native_texture_folds_validity_into_range_without_bypassing_geometry(volume, monkeypatch):
    import isotome_core.volume_render_data as data
    from voxplane.ui.volume_render_backend import _prepare_texture

    def unexpected(source):
        pytest.fail("A native finite texture does not need a separate validity pass")

    monkeypatch.setattr(data, "_finite_mask", unexpected)
    pixels = volume.modality_pixels.astype(np.float32, copy=True)
    pixels.flat[-1] = 4217
    target = replace(volume, modality_pixels=pixels)
    texture = _prepare_texture(target, "ct", limit=2048)
    assert texture.pixels is pixels and texture.finite_range == (float(pixels.min()), 4217.)
    assert texture.validity is None and texture.mask_pixels is None
    with pytest.raises(ValueError):
        _prepare_texture(replace(target, modality_pixels=pixels[:-1]), "ct", limit=None)
    with pytest.raises(ValueError):
        _prepare_texture(replace(target, geometry=replace(target.geometry, row_spacing=0.)), "ct", limit=None)


def new_backend(controller=None):
    window = vtkGenericOpenGLRenderWindow()
    interactor = vtkGenericRenderWindowInteractor()
    interactor.SetRenderWindow(window)
    widget = Mock(GetRenderWindow=lambda: window)
    return VolumeRenderBackend(widget) if controller is None else PetVolumeRenderBackend(widget, controller)


@pytest.mark.parametrize(("size", "expected"), [
    ((3600, 512, 512), (2048, 512, 512)),
    ((2048, 512, 512), (2048, 512, 512)),
    ((34, 4097, 2150), (34, 2048, 2048)),
])
def test_limit_only_changes_oversize_axes(size, expected):
    assert texture_shape(size, 2048) == expected
    assert texture_shape(size, None) == size
    assert texture_shape(size, 8192) == size


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS large allocation caching")
def test_preview_mapping_survives_until_the_last_view_is_released():
    import gc
    import mmap
    import weakref

    values = np.broadcast_to(np.float32(4.25), (129, 512, 512))
    preview = resize_grid(values, (128, 512, 512))
    assert isinstance(preview.base, mmap.mmap)
    assert preview.flags.c_contiguous and preview.dtype == np.float32
    mapping = weakref.ref(preview.base)
    plane = preview[-1]
    del preview
    gc.collect()
    assert mapping() is not None and np.all(plane == 4.25)
    del plane
    gc.collect()
    assert mapping() is None


def test_render_grid_uses_endpoints_and_interpolates_without_mutating_input():
    y, x, z = np.indices((17, 7, 11), dtype=np.float32)
    pixels = y + x*20 + z*160
    pixels.flags.writeable = False
    assert resize_grid(pixels, pixels.shape) is pixels
    result = resize_grid(pixels, (8, 4, 6))
    assert result.flags.c_contiguous and result.dtype == np.float32
    y, x, z = np.ogrid[:16:8j, :6:4j, :10:6j]
    np.testing.assert_allclose(result, y+x*20+z*160, rtol=2e-7)
    assert pixels[0,0,0] == result[0,0,0] and pixels[-1,-1,-1] == result[-1,-1,-1]


def test_interpolation_never_uses_a_hidden_neighbour():
    mask = np.ones((8, 3, 5), dtype=bool)
    mask[1] = False
    mask[5, 1, 4] = False
    # Sample positions are 0, 1.75, 3.5, 5.25, 7.
    result = resize_grid(mask, (5, 3, 5))
    assert result[0].all() and not result[1].any() and result[2].all()
    assert result[3].sum() == 14 and not result[3, 1, 4] and result[4].all()
    assert mask[2].all()


def test_preview_aborts_between_planes_without_changing_original():
    from voxplane.core.render_cancellation import render_cancellation
    event = Mock()
    event.is_set.side_effect = [False, True]
    pixels = np.ones((16, 8, 10), dtype=np.float32)
    with render_cancellation(event), pytest.raises(InterruptedError):
        resize_grid(pixels, (8, 8, 8))
    assert event.is_set.call_count == 2 and np.all(pixels == 1)


def test_physical_corners_crop_mask_and_transition_back_to_original(volume):
    b = new_backend()
    original = volume.modality_pixels.copy()
    try:
        native = b.preparation_key(volume)
        b._texture_limit = 3
        assert native != b.preparation_key(volume)
        prepare, args = b.preparation_request(volume)
        prepared = prepare(*args)
        b.set_volume(volume, prepared)
        assert b.volume is volume and b._image.GetDimensions() == (3, 3, 3)
        # VTK accumulates X-ray opacity in the mapper's data coordinates.
        # Preserve those ray lengths as well as the final patient-space bounds.
        assert b._image.GetSpacing() == (2.,1.5,1.)
        camera = b.actor.GetMatrix()
        for ijk in [(0,0,0), (2,2,2), (1,1,1), (0,1,2)]:
            i,j,k = ijk
            xyz = np.multiply(b._image.GetSpacing(), ijk)
            np.testing.assert_allclose(camera.MultiplyPoint((*xyz, 1)),
                                       volume.geometry.voxel_to_patient @ (k,j*1.5,i*2,1))
        assert b._pixels[1,1,1] == pytest.approx(original[1,1:3,2].mean())
        crop = np.ones_like(original, dtype=bool)
        crop[:,2,2] = False
        b.apply_mask(crop)
        mask = vtk_to_numpy(b.mapper.GetMaskInput().GetPointData().GetScalars()).reshape(3,3,3)
        assert np.all(mask[:,1,1] == 0) and np.all(mask[:,0,1] == 255)
        b.apply_mask(None)
        assert b.mapper.GetMaskInput() is None
        np.testing.assert_array_equal(volume.modality_pixels, original)
        b._texture_limit = 10
        b.set_volume(volume)
        assert b._image.GetDimensions() == (5, 4, 3) and b._pixels is volume.modality_pixels
        assert b.preparation_key(volume) == native
    finally:
        b.dispose()


@pytest.mark.parametrize("padded", [True, False])
def test_vtk_keeps_one_source_mask_and_crops_noncontiguous_255_values(volume, padded):
    import weakref
    from voxplane.ui.volume_render_backend import _prepare_texture

    pixels = volume.modality_pixels.copy()
    if padded:
        pixels[:, 0, 0] = np.nan
    source = replace(volume, modality_pixels=pixels)
    prepared = _prepare_texture(source, 'ct', None)
    transient = weakref.ref(prepared.validity) if padded else None
    b = new_backend()
    try:
        b.set_volume(source, prepared)
        del prepared
        crop = np.full_like(pixels, 255, dtype=np.uint8)[:, :, ::-1]
        crop[:, 1, 1] = 0
        b.apply_mask(crop)
        values = vtk_to_numpy(b.mapper.GetMaskInput().GetPointData().GetScalars())
        np.testing.assert_array_equal(values, ((crop != 0) & np.isfinite(pixels)).ravel() * 255)
        assert crop[0, 0, 0] == 255
        b.apply_mask(None)
        if padded:
            np.testing.assert_array_equal(b._mask_pixels, np.isfinite(pixels) * 255)
            assert transient() is None
        else:
            assert b.mapper.GetMaskInput() is None
    finally:
        b.dispose()


def test_invalid_voxels_cannot_reappear_when_preview_is_cropped_and_reset(volume):
    pixels = volume.modality_pixels.copy()
    pixels[:,2,2] = np.nan
    volume = replace(volume, modality_pixels=pixels)
    b = new_backend()
    b._texture_limit = 3
    try:
        b.set_volume(volume)
        assert np.isfinite(b._pixels).all()
        for crop in [None, np.zeros_like(pixels, bool), None]:
            b.apply_mask(crop)
            assert not b._mask_pixels[:,1,1].any()
            assert b._mask_pixels[:,2,2].all() == (crop is None)
        assert np.isnan(volume.modality_pixels[:,2,2]).all()
    finally:
        b.dispose()


def test_two_fusion_inputs_keep_independent_grids_and_physical_bounds(volume):
    pet = replace(volume, modality_pixels=volume.modality_pixels[:,:,:3].copy(),
                  geometry=replace(volume.geometry, columns=3))
    controller = Mock(scene=Mock(ct_volume=volume, pet_volume=pet))
    b = new_backend(controller)
    try:
        old = b.preparation_key(volume)
        b._texture_limit = 4
        assert b.preparation_key(volume) != old
        prepare,args = b.preparation_request(volume)
        prepared = prepare(*args)
        assert prepared[1].pixels is pet.modality_pixels
        b.set_volume(volume, prepared)
        for src, (image, rendered) in zip((volume,pet), b._buffers, strict=True):
            assert image.GetDimensions() == (min(4,src.geometry.columns),4,3)
            final = [0.,0.,0.]
            image.TransformIndexToPhysicalPoint([image.GetDimensions()[0]-1,3,2], final)
            expected = src.geometry.voxel_to_patient @ (2,3,src.geometry.columns-1,1)
            np.testing.assert_allclose(final, expected[:3])
            assert rendered[2,3,-1] == src.modality_pixels[2,3,-1]
    finally:
        b.dispose()


def test_current_device_limit_requeues_the_first_draw_and_only_resizes_once(volume, monkeypatch):
    b = new_backend()
    try:
        b.set_volume(volume)
        key = b.preparation_key(volume)
        read_limit = Mock(return_value=3)
        monkeypatch.setattr(b, "_read_texture_limit", read_limit)
        assert b._update_texture_limit()
        assert b.preparation_key(volume) != key
        b.set_volume(volume)
        assert b._preview_grids == (("", (3,4,5), (3,3,3)),)
        assert not b._update_texture_limit()
        read_limit.assert_called_once()
        b._texture_limit = 2048
        b.set_volume(volume)
        assert b._preview_grids == ()
    finally:
        b.dispose()


def test_unknown_cap_does_not_assume_a_smaller_device(volume, monkeypatch):
    b = new_backend()
    try:
        b.set_volume(volume)
        monkeypatch.setattr(b, "_read_texture_limit", lambda: -1)
        assert not b._update_texture_limit()
        assert b.preparation_key(volume) and b._preview_grids == ()
        assert b._pixels is volume.modality_pixels
    finally:
        b.dispose()


@pytest.mark.parametrize("budget", [1024, 1537, 2047, 2048])
def test_proxy_texture_selects_the_largest_confirmed_edge_on_long_ct(budget):
    from voxplane.ui.volume_texture import supported_texture_edge

    probes = []
    def accepts(shape):
        probes.append(shape)
        assert max(shape) <= 2048 and min(shape) >= 2
        return np.prod(shape) <= budget * 512**2

    assert supported_texture_edge((2048, 512, 512), accepts) == budget
    assert (budget, 512, 512) in probes
    assert len(probes) <= (1 if budget == 2048 else 13)


def test_proxy_rejection_changes_preparation_once_and_preserves_unrelated_grids(volume, monkeypatch):
    b = new_backend()
    try:
        b.set_volume(volume)
        b._texture_limit = 2048
        initial = b.preparation_key(volume)
        probe = Mock(side_effect=lambda shape: np.prod(shape) <= 48)
        monkeypatch.setattr(b, "_can_allocate_texture", probe)
        assert b._check_texture_capacity()
        assert b.preparation_key(volume) != initial
        assert b.texture_limit_for(volume) == 4
        assert b._texture_limit == 2048
        b.set_volume(volume)
        assert b._pixels.shape == (3, 4, 4)
        assert b._preview_grids == (("", (3, 4, 5), (3, 4, 4)),)
        assert b._pixels[-1, -1, -1] == volume.modality_pixels[-1, -1, -1]
        probe.reset_mock()
        assert not b._check_texture_capacity()
        probe.assert_not_called()
        smaller = replace(volume, modality_pixels=volume.modality_pixels[:, :3],
                          geometry=replace(volume.geometry, rows=3))
        b.set_volume(smaller)
        assert not b._check_texture_capacity()
        probe.assert_called_once_with((3, 3, 5))
        assert b._pixels.shape == (3, 3, 5) and not b._preview_grids
        b.set_volume(volume)
        assert not b._check_texture_capacity() and b._pixels.shape == (3, 4, 4)
    finally:
        b.dispose()


def test_unusable_texture_context_fails_before_rendering_an_empty_preview(volume, monkeypatch):
    b = new_backend()
    try:
        b.set_volume(volume)
        b._texture_limit = 3
        probe = Mock(return_value=False)
        monkeypatch.setattr(b, "_can_allocate_texture", probe)
        with pytest.raises(RuntimeError):
            b._check_texture_capacity()
        assert 1 <= probe.call_count <= 3
        assert not b._preview_grids
        probe.return_value = True
        assert not b._check_texture_capacity()
    finally:
        b.dispose()


@pytest.mark.parametrize("port", [0, 1], ids=["ct", "pet"])
@pytest.mark.parametrize("strategy", ["padded", "reduced", "native"])
def test_fusion_replaces_recycled_grid_in_the_vtk_mapper(volume, monkeypatch, port, strategy):
    from types import SimpleNamespace
    from weakref import ref
    from isotome_core import volume_render_data

    # Keep this reproducible even if Python gives each array a fresh address.
    monkeypatch.setattr(volume_render_data, "id", lambda _: 42, raising=False)
    controller = SimpleNamespace(scene=None)
    backend = new_backend(controller)
    if strategy == "reduced":
        backend._texture_limit = 3

    def publish(value):
        pixels = np.full(volume.modality_pixels.shape, value, dtype=np.float32)
        if strategy == "padded":
            pixels.flat[1] = np.nan
        changed = replace(volume, modality_pixels=pixels)
        ct, pet = (changed, volume) if port == 0 else (volume, changed)
        controller.scene = SimpleNamespace(ct_volume=ct, pet_volume=pet)
        key = backend.preparation_key(ct)
        prepare, args = backend.preparation_request(ct)
        data = prepare(*args)
        backend.set_volume(ct, data)
        scalars = backend.mapper.GetInputDataObject(port, 0).GetPointData().GetScalars()
        assert vtk_to_numpy(scalars)[-1] == data[port].pixels.flat[-1] == value
        return key, ref(pixels)

    try:
        old, source = publish(10)
        other_layer = backend._buffers[1 - port]
        controller.scene = None
        if port == 1 and strategy != "native":
            assert source() is None
        current, _ = publish(20)
        assert current != old
        assert backend._buffers[1 - port] is other_layer
    finally:
        backend.dispose()


def test_fusion_does_not_reduce_the_other_layer_after_proxy_rejection(volume, monkeypatch):
    pet = replace(volume, modality_pixels=volume.modality_pixels[:, :2].copy(),
                  geometry=replace(volume.geometry, rows=2))
    b = new_backend(Mock(scene=Mock(ct_volume=volume, pet_volume=pet)))
    try:
        b.set_volume(volume)
        b._texture_limit = 2048
        monkeypatch.setattr(b, "_can_allocate_texture", lambda shape: np.prod(shape) <= 48)
        assert b._check_texture_capacity()
        prepare, args = b.preparation_request(volume)
        ct_layer, pet_layer = prepare(*args)
        assert ct_layer.pixels.shape == (3, 4, 4) and pet_layer.pixels is pet.modality_pixels
        b.set_volume(volume, (ct_layer, pet_layer))
        assert b._preview_grids == (("CT", (3, 4, 5), (3, 4, 4)),)
        assert not b._check_texture_capacity()
    finally:
        b.dispose()


@pytest.mark.parametrize("mode", ["ct", "mr-inverted", "pet", "finite"])
def test_new_device_limit_reuses_full_texture_without_borrowing_the_crop(volume, monkeypatch, mode):
    import weakref
    from voxplane.model.dicom_types import MrParameters
    from voxplane.ui import volume_render_backend as backend

    # All three axes shrink, including an interpolated invalid neighbour.
    data = np.arange(8*6*7, dtype=np.float32).reshape(8, 6, 7)[:, ::-1]
    if mode != "finite":
        data[1, 1, 1] = np.nan
        data[-1, -1, -1] = np.nan
    data.flags.writeable = False
    meta = volume.representative_instance_meta
    if mode == "mr-inverted":
        meta = replace(meta, mr_parameters=MrParameters(), photometric_interpretation="MONOCHROME1")
    source = replace(volume, modality_pixels=data, representative_instance_meta=meta,
        geometry=replace(volume.geometry, slice_count=8, rows=6, columns=7))
    b = new_backend()
    b.padding = "pet" if mode == "pet" else "ct"
    try:
        expected = backend._prepare_texture(source, b.padding, 5)
        b.set_volume(source)
        old = weakref.ref(b._pixels)
        b.apply_mask(np.zeros_like(data, dtype=bool))
        assert not b._mask_pixels.any()
        monkeypatch.setattr(b, "_read_texture_limit", lambda: 5)
        assert b._update_texture_limit()
        with monkeypatch.context() as patch:
            patch.setattr(backend, "_prepare_texture", lambda *_: pytest.fail("recreated full texture"))
            b.set_volume(source)
        assert old() is None
        np.testing.assert_array_equal(b._pixels, expected.pixels)
        np.testing.assert_array_equal(b._mask_pixels, expected.mask_pixels)
        b.apply_mask(np.zeros_like(data, dtype=bool))
        assert not b._mask_pixels.any()
        b.apply_mask(None)
        np.testing.assert_array_equal(b._mask_pixels, expected.mask_pixels)
        # A further reduction starts from the source, never from a preview.
        b._texture_limit = 4
        b.set_volume(source)
        reference = backend._prepare_texture(source, b.padding, 4)
        np.testing.assert_array_equal(b._pixels, reference.pixels)
        np.testing.assert_array_equal(b._mask_pixels, reference.mask_pixels)
    finally:
        b.dispose()


def test_new_device_limit_rejects_replaced_source_even_with_same_uid(volume):
    b = new_backend()
    try:
        b.set_volume(volume)
        b._texture_limit = 3
        data = np.full_like(volume.modality_pixels, 321)
        b.set_volume(replace(volume, modality_pixels=data))
        assert np.all(b._pixels == 321)
        b._texture_limit = None
        b.set_volume(volume)
        b._texture_limit = 3
        data[1, 0, 0] = np.inf
        volume.modality_pixels = data
        with pytest.raises(ValueError):
            b.set_volume(volume)
    finally:
        b.dispose()


def test_long_xray_changes_only_final_preview_contrast_and_resets_on_turn(volume):
    from voxplane.core.volume_view import VolumeViewState, face_rotation
    from voxplane.model.volume_models import VolumeDisplayState
    g = replace(volume.geometry, slice_spacing=20., slice_index_direction_patient=(0.,0.,1.),
                column_index_direction_patient=(1.,0.,0.))
    v = replace(volume, geometry=g)
    b = new_backend()
    b.widget.width.return_value = 640
    b.widget.height.return_value = 480
    b._texture_limit = 3
    try:
        b.set_volume(v)
        b.apply_display(VolumeDisplayState("xray"))
        b.apply_state(VolumeViewState(rotation=face_rotation("A")))
        window = b.mapper.GetFinalColorWindow()
        assert 0 < window < 1
        assert b.mapper.GetFinalColorLevel() == pytest.approx(window / 2)
        b.apply_state(VolumeViewState(rotation=face_rotation("S")))
        assert b.mapper.GetFinalColorWindow() == 1.
        b.apply_state(VolumeViewState(rotation=face_rotation("P")))
        assert b.mapper.GetFinalColorWindow() == pytest.approx(window)
        for preset in ("mip", "general"):
            b.apply_display(VolumeDisplayState(preset))
            b.apply_state(VolumeViewState(rotation=face_rotation("A")))
            assert b.mapper.GetFinalColorWindow() == 1.
            assert b.mapper.GetFinalColorLevel() == .5
        assert b.volume is v
    finally:
        b.dispose()


def test_preview_ray_budget_covers_long_axis_with_bounded_work():
    from types import SimpleNamespace

    from voxplane.ui.volume_texture import preview_ray_step
    v = SimpleNamespace(modality_pixels=SimpleNamespace(shape=(3600, 512, 512)),
                        geometry=SimpleNamespace(slice_spacing=.75, row_spacing=.75, column_spacing=.75))
    assert 1.15 < preview_ray_step(v, index_grid=True) < 1.25
    assert preview_ray_step(v, index_grid=False) == pytest.approx(preview_ray_step(v, index_grid=True)*.75)


def test_fusion_padding_does_not_generate_a_false_intensity(volume):
    from voxplane.core.volume_render_data import prepare_volume_data
    from voxplane.ui.volume_texture import fit_texture
    pixels = volume.modality_pixels.copy()
    pixels[0, 2, 0] = np.nan
    v = replace(volume, modality_pixels=pixels)
    for kind in ("ct", "pet"):
        full = prepare_volume_data(v, kind)
        texture = fit_texture(full, 3, fusion_source=pixels)
        assert texture.pixels[0, 1, 0] == full.pixels[0, 2, 0]
        assert texture.pixels[0, 0, 0] == pixels[0, 0, 0]
        assert np.isfinite(texture.pixels).all()


def _assert_texture_range(image, expected):
    array = image.GetPointData().GetScalars()
    assert array.GetInformation().Has(array.PER_FINITE_COMPONENT())
    assert array.GetFiniteRange(0) == expected
    assert array.GetRange(0) == expected
    return array


@pytest.mark.parametrize("limit", [None, 3])
def test_worker_range_belongs_to_final_texture_and_vtk_invalidates_it(volume, limit):
    pixels = np.full_like(volume.modality_pixels, -12.75)
    # Only the full grid contains this peak. A downsampled column skips it.
    pixels[0, 0, 1] = 1234.5
    b = new_backend()
    b._texture_limit = limit
    try:
        source = replace(volume, modality_pixels=pixels)
        prepare, args = b.preparation_request(source)
        prepared = prepare(*args)
        expected = (-12.75, 1234.5 if limit is None else -12.75)
        assert prepared.finite_range == expected
        b.set_volume(source, prepared)
        assert np.shares_memory(b._pixels, prepared.pixels)
        array = _assert_texture_range(b._image, expected)
        b.apply_mask(np.zeros_like(pixels, dtype=bool))
        _assert_texture_range(b._image, expected)
        mask = b._mask_image.GetPointData().GetScalars()
        assert not mask.GetInformation().Has(array.PER_FINITE_COMPONENT())
        array.SetValue(0, -456.25)
        array.Modified()
        assert not array.GetInformation().Has(array.PER_FINITE_COMPONENT())
        assert array.GetFiniteRange(0) == (-456.25, expected[1])
        assert pixels[0, 0, 1] == 1234.5
    finally:
        b.dispose()


@pytest.mark.parametrize("photo,fill", [("MONOCHROME1", 29.), ("MONOCHROME2", -29.)])
def test_mr_range_preserves_padding_mask_and_polarity(volume, photo, fill):
    from voxplane.model.dicom_types import MrParameters

    pixels = volume.modality_pixels.copy()
    pixels[0, 0, 0] = np.nan
    meta = replace(volume.representative_instance_meta, mr_parameters=MrParameters(),
                   photometric_interpretation=photo)
    b = new_backend()
    try:
        b.set_volume(replace(volume, modality_pixels=pixels, representative_instance_meta=meta))
        _assert_texture_range(b._image, (-29., 29.))
        assert b._pixels[0, 0, 0] == fill
        assert b._mask_pixels[0, 0, 0] == 0 and b._mask_pixels[0, 0, 1] == 255
        assert np.isnan(pixels[0, 0, 0])
    finally:
        b.dispose()


def test_fusion_layer_ranges_follow_their_own_padding_and_scalar_name(volume):
    ct = np.full_like(volume.modality_pixels, -7.125)
    pet = np.full_like(ct, 23.5)
    ct[1, 1, 1] = pet[0, 0, 0] = np.nan
    scene = Mock(ct_volume=replace(volume, modality_pixels=ct), pet_volume=replace(volume, modality_pixels=pet))
    b = new_backend(Mock(scene=scene))
    try:
        prepare, args = b.preparation_request(scene.ct_volume)
        b.set_volume(scene.ct_volume, prepare(*args))
        for (image, _), expected in zip(b._buffers, [(-4096., -7.125), (0., 23.5)], strict=True):
            array = _assert_texture_range(image, expected)
            assert array.GetName() == "Intensity"
        assert np.isnan(ct[1, 1, 1]) and np.isnan(pet[0, 0, 0])
    finally:
        b.dispose()


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf])
def test_nonfinite_values_leave_range_computation_to_vtk(volume, bad):
    from voxplane.core.volume_render_data import PreparedVolumeData
    from voxplane.ui.volume_render_backend import volume_to_vtk
    from voxplane.ui.volume_texture import fit_texture

    pixels = np.full_like(volume.modality_pixels, -5.25)
    pixels[0, 0, 0] = bad
    texture = fit_texture(PreparedVolumeData(pixels), None)
    assert texture.finite_range is None
    image, backing = volume_to_vtk(volume, texture)
    array = image.GetPointData().GetScalars()
    assert not array.GetInformation().Has(array.PER_FINITE_COMPONENT())
    assert array.GetFiniteRange(0) == (-5.25, -5.25)


def test_host_never_publishes_or_exports_the_oversized_first_frame():
    from voxplane.ui.volume_viewport_host import VolumeViewportHost
    host = Mock(_disposed=False, _active=True, _dirty=True, _rendering=False,
                _prepared_key="full", _presented_key=None)
    host._prepare_mask.return_value = False
    host.controller.loadState = "ready"
    host.controller._layout_owner = None
    host.backend.preparation_key.return_value = "full"
    host.surface_ready.return_value = True
    host.backend.render.return_value = False
    VolumeViewportHost._render(host)
    host.sync_status.assert_called_once()
    host.controller.render_failed.assert_not_called()
    host._update_export_readiness.assert_not_called()
    assert host._presented_key is None
    host._dirty = True
    host.backend.preparation_key.return_value = host._prepared_key = "preview"
    host.backend.render.return_value = True
    VolumeViewportHost._render(host)
    assert host._presented_key == "preview"
    host._update_export_readiness.assert_called_once()


@pytest.mark.parametrize("marked", ["CT", "PET", "both"])
def test_volume_labels_follow_the_installed_sources_including_pet(volume, marked):
    changed = replace(volume, representative_instance_meta=replace(
        volume.representative_instance_meta, lossy_history=True))
    scene = Mock(ct_volume=changed if marked != "PET" else volume,
                 pet_volume=changed if marked != "CT" else volume)
    single = new_backend()
    fusion = new_backend(Mock(scene=scene))
    try:
        single.set_volume(changed)
        assert single._lossy_history and not single._preview_grids
        single.set_volume(volume)
        assert not single._lossy_history
        fusion._install_layers(scene)
        assert fusion._lossy_history
        scene.ct_volume = scene.pet_volume = volume
        fusion._install_layers(scene)
        assert not fusion._lossy_history
    finally:
        single.dispose()
        fusion.dispose()


def test_source_warning_does_not_replace_or_hide_reduced_dimensions(qt_app, monkeypatch):
    from vtkmodules.vtkRenderingCore import vtkRenderer
    from voxplane.ui import volume_preview_label as label
    from voxplane.i18n import message

    painted = []
    draw = label.QPainter.drawText

    def record(self, x, y, text):
        painted.append(text)
        return draw(self, x, y, text)

    monkeypatch.setattr(label.QPainter, 'drawText', record)
    overlay = label.PreviewLabel(vtkRenderer())
    warning = message("viewport.lossySource")
    title = message("volume.reducedPreview")
    overlay.show((), 800, 500, 1., lossy=True)
    assert painted == [warning]
    layers = (("CT", (3600, 512, 512), (2048, 512, 512)),)
    painted.clear()
    overlay.show(layers, 800, 500, 1., lossy=True)
    assert painted == [title, warning, "CT 512×512×3600 → 512×512×2048"]
    painted.clear()
    overlay.show(layers, 800, 500, 1.)
    assert painted == [title, "CT 512×512×3600 → 512×512×2048"]


def test_label_distinguishes_all_reduced_grids_and_reuses_pixels(qt_app):
    from vtkmodules.vtkRenderingCore import vtkRenderer
    from voxplane.ui.volume_preview_label import PreviewLabel
    overlay = PreviewLabel(vtkRenderer())
    layers = (("CT", (3600,512,512), (2048,512,512)), ("PET", (2500,96,96), (2048,96,96)))
    overlay.show(layers, 800, 500, 1.)
    image = overlay.mapper.GetInput()
    assert image.GetDimensions()[0] > 130 and overlay.actor.GetVisibility()
    assert vtk_to_numpy(image.GetPointData().GetScalars()).shape[1] == 4
    overlay.show(layers, 800, 500, 1.)
    assert overlay.mapper.GetInput() is image
    overlay.show(layers, 160, 120, 2.)
    w, h, _ = overlay.mapper.GetInput().GetDimensions()
    assert 0 < w <= 120 and 0 < h <= 80
    overlay.hide()
    assert not overlay.actor.GetVisibility()


def test_preview_label_keeps_every_dimension_at_fractional_font_advances(qt_app, monkeypatch):
    """A width rounded down by less than a pixel must not turn 2048 into “20…”."""
    from PySide6.QtGui import QFontMetricsF, QPainter
    from voxplane.ui import volume_preview_label as label

    painted = []

    class CaptureText(QPainter):
        def drawText(self, x, y, text):
            measured = QFontMetricsF(self.font()).horizontalAdvance(text)
            painted.append((text, measured, self.device().width() - 2*x))
            super().drawText(x, y, text)

    monkeypatch.setattr(label, "QPainter", CaptureText)
    grid = ((3600, 512, 512), (2048, 512, 512))
    for scale in (1., 1.25, 1.5, 1.75, 2., 2.5, 3.):
        for name in ("", "CT", "PET"):
            painted.clear()
            title = "3D preview"
            expected = f"{name} 512×512×3600 → 512×512×2048".strip()
            label._image(title, ((name, *grid),), 2400, 800, scale)
            assert [text for text, _, _ in painted] == [title, expected], (name, scale)
            assert all(measured <= available for _, measured, available in painted)

    # Only the warning may be shortened. A partial resolution can mislead.
    painted.clear()
    label._image("3D preview", (("", *grid),), 80, 100, 2.)
    assert len(painted) == 1 and "512" not in painted[0][0]


def test_ct_window_drag_reuses_only_the_unmodified_source_range(volume, monkeypatch):
    from test_volume_view import make_tab
    from voxplane.model.render_models import VolumeLoadResult
    from voxplane.ui.volume_texture import DisplayTexture
    from voxplane.ui.volume_viewport_host import VolumeViewportHost

    tab = make_tab()
    view = tab.activeViewport
    requests = []
    tab.renderRequested.connect(requests.append)

    def load(source):
        view.request_render()
        request = requests[-1]
        view.handleRenderResult(VolumeLoadResult(
            response_id=request.request_id, viewport_id=request.viewport_id,
            series_uid=request.series_uid, volume=source,
        ))
        assert view.volume is source

    def deliver(pixels):
        host = Mock(controller=view, _disposed=False, _prepare_token=1, _preparing_key="current")
        host.backend.preparation_key.return_value = "current"
        VolumeViewportHost._preparation_finished(host, 1, "prepare", DisplayTexture(pixels), None)
        assert view.loadState == "ready"

    def drag():
        tab.toolController.activateTool("window")
        initial = view.display_state.window
        view.begin_drag((320, 240), (640, 480))
        view.update_drag((320, 336))
        view.end_drag()
        return initial.center - view.display_state.window.center

    # Only the original grid contains this high voxel. An adapter can submit a
    # reduced grid after the first draw discovers the device texture limit.
    volume.modality_pixels[1, 0, 0] = 1200.
    load(volume)
    deliver(volume.modality_pixels)
    deliver(volume.modality_pixels[::2])
    with monkeypatch.context() as m:
        m.setattr(np, "nanmax", lambda *_: pytest.fail("rescanned the source during a drag"))
        m.setattr(np, "nanmin", lambda *_: pytest.fail("rescanned the source during a drag"))
        assert drag() == pytest.approx(123.)

    # New volume, same series. A padded copy is not the original scalar domain.
    source = replace(volume, modality_pixels=np.full_like(volume.modality_pixels, 25.))
    source.modality_pixels[0, 0, 0] = -75.
    source.modality_pixels[1, 2, 3] = np.nan
    load(source)
    deliver(np.nan_to_num(source.modality_pixels, nan=-4096.))
    assert drag() == pytest.approx(10.)

    # Starting directly with a preview must leave the full-source fallback
    # available, including extrema not sampled by the device texture.
    source = replace(volume, modality_pixels=volume.modality_pixels * 2)
    load(source)
    deliver(source.modality_pixels[::2])
    assert drag() == pytest.approx(246.)


@pytest.mark.parametrize("limit", [None, 3])
@pytest.mark.parametrize("kind", ["padded", "native", "double", "fusion"])
def test_ct_worker_preserves_exact_drag_span_even_if_preview_skips_the_peak(
        volume, monkeypatch, limit, kind):
    from test_volume_view import make_tab
    from voxplane.ui.volume_render_backend import _prepare_texture
    from voxplane.ui.pet_volume_render_backend import _prepare_fusion_textures

    pixels = np.full_like(volume.modality_pixels, -75, dtype="f8" if kind == "double" else "f4")
    pixels[0, 0, 1] = 925.000001 if kind == "double" else 925
    if kind != "native":
        pixels[-1, -1, -1] = np.nan
    span = float(np.nanmax(pixels)) - float(np.nanmin(pixels))
    source = replace(volume, modality_pixels=pixels)
    if kind == "fusion":
        prepared = _prepare_fusion_textures(source, volume, limit)
    else:
        prepared = _prepare_texture(source, "ct", limit)
    tab = make_tab()
    try:
        view = tab.activeViewport
        view.volume = replace(source, modality_pixels=pixels.copy())
        view.cache_window_range(prepared)
        assert view._window_scalar_range is None
        view.volume = source
        view._set_display_state(view._default_display())
        view._set_status("ready")
        view.cache_window_range(prepared)
        assert view._window_scalar_range == span
        monkeypatch.setattr(np, "nanmax", lambda *_: pytest.fail("source scan on the GUI thread"))
        monkeypatch.setattr(np, "nanmin", lambda *_: pytest.fail("source scan on the GUI thread"))
        tab.toolController.activateTool("window")
        initial = view.display_state.window
        view.begin_drag((320, 240), (640, 480))
        view.update_drag((320, 336))
        view.end_drag()
        assert initial.center - view.display_state.window.center == pytest.approx(span / 10)
    finally:
        tab.dispose()


@pytest.mark.parametrize("tail", [9000., np.nan, np.inf, -np.inf])
def test_texture_bounds_cover_last_block_and_strided_input(tail):
    from voxplane.ui.volume_texture import DisplayTexture

    source = np.zeros((9, 512, 512), np.float32)
    source[0, 0, 0], source[4, 25, 47], source[-1, -1, -1] = -2000., -3100., tail
    source.flags.writeable = False
    for pixels in (source, source[:, ::-1]):
        texture = DisplayTexture(pixels)
        assert texture.pixels is pixels
        assert texture.finite_range == ((-3100., 9000.) if np.isfinite(tail) else None)


def test_texture_bounds_can_stop_during_a_large_scan(monkeypatch):
    from voxplane.ui import volume_texture

    cancel = Mock(side_effect=[None, InterruptedError])
    monkeypatch.setattr(volume_texture, "check_render_cancelled", cancel)
    with pytest.raises(InterruptedError):
        volume_texture.DisplayTexture(np.zeros((9, 512, 512), np.float32))


def test_reduced_ct_shares_finite_scan_but_keeps_the_original_window_span(volume, monkeypatch):
    from isotome_core import volume_render_data
    from voxplane.ui.volume_render_backend import _prepare_texture

    source = volume.modality_pixels.astype(np.float32, copy=True)
    source.fill(0.)
    source[0, 0, 0], source[1, 1, 1] = -1000., 4000.
    target = replace(volume, modality_pixels=source)
    with monkeypatch.context() as patch:
        patch.setattr(volume_render_data, "_finite_mask",
                      lambda pixels: pytest.fail("Repeating a full scan of an already validated CT"))
        texture = _prepare_texture(target, "ct", limit=2)
    assert texture.finite_range == (-1000., 0.)
    assert texture.span_for(source) == 5000.
    assert texture.span_for(source.copy()) is None
    with pytest.raises(ValueError):
        _prepare_texture(replace(target, geometry=replace(target.geometry, slice_spacing=0.)), "ct", limit=2)
    # A single non-finite value between sampled planes must not be missed.
    source[1, 1, 1] = np.inf
    with pytest.raises(ValueError):
        _prepare_texture(target, "ct", limit=2)
    source[1, 1, 1] = np.nan
    padded = _prepare_texture(target, "ct", limit=2)
    assert padded.mask_pixels is not None and padded.span_for(source) == 1000.
    assert np.isnan(source[1, 1, 1])


def test_reduced_mr_uses_mr_rules_with_the_default_ct_backend(volume):
    from voxplane.model.dicom_types import MrParameters
    from voxplane.ui.volume_render_backend import _prepare_texture

    meta = replace(volume.representative_instance_meta, mr_parameters=MrParameters())
    source = volume.modality_pixels.astype(np.float32, copy=True)
    target = replace(volume, modality_pixels=source, representative_instance_meta=meta)
    texture = _prepare_texture(target, "ct", limit=2)
    assert texture.span_for(source) is None
    assert texture.finite_range == (float(source.min()), float(source.max()))


@pytest.mark.parametrize("mode", ["ct", "mr", "mr-inverted", "pet"])
@pytest.mark.parametrize("depth", [2, 5, 7, 12])
def test_padded_depth_preview_uses_only_display_storage(volume, monkeypatch, depth, mode):
    from voxplane.core.volume_render_data import prepare_volume_data
    from voxplane.model.dicom_types import MrParameters
    from voxplane.ui import volume_render_backend as backend
    from voxplane.ui.volume_texture import fit_texture

    pixels = np.random.default_rng(79).standard_normal((13, 2, 2), dtype=np.float32)
    # The extreme values do not have to survive in the preview. They still
    # determine MR fill and the CT window drag scale.
    pixels[0, 0, 0] = np.nan
    pixels[2, 1, 0] = -6999
    pixels[4, 1, 1] = 5102
    pixels[7, 1, 0] = np.nan
    pixels[-1, 0, 1] = np.nan
    pixels.flags.writeable = False
    before = pixels.copy()
    meta = volume.representative_instance_meta
    if mode.startswith("mr"):
        meta = replace(meta, mr_parameters=MrParameters(),
            photometric_interpretation="MONOCHROME1" if mode == "mr-inverted" else "MONOCHROME2")
    study = replace(volume, modality_pixels=pixels, representative_instance_meta=meta,
                    geometry=replace(volume.geometry, slice_count=13, rows=2, columns=2))
    padding = "pet" if mode == "pet" else "ct"
    window = pixels if mode == "ct" else None
    full = prepare_volume_data(study, "mr" if mode.startswith("mr") else padding, masked=True)
    expected = fit_texture(full, depth, window_source=window)

    def no_full_copy(*args, **kwargs):
        pytest.fail("made a complete replacement grid before reducing slice count")

    monkeypatch.setattr(backend, "prepare_volume_data", no_full_copy)
    actual = backend._prepare_texture(study, padding, depth)
    assert actual.valid_range == expected.valid_range == (-6999., 5102.)
    assert actual.finite_range == expected.finite_range
    assert actual.span_for(pixels) == expected.span_for(pixels)
    assert actual.pixels.tobytes() == expected.pixels.tobytes()
    np.testing.assert_array_equal(actual.mask_pixels, expected.mask_pixels)
    np.testing.assert_array_equal(actual.validity, expected.validity)
    np.testing.assert_array_equal(pixels, before)


@pytest.mark.parametrize("bad", [np.inf, -np.inf, np.nan])
def test_padded_preview_validates_skipped_planes_and_whole_geometry(volume, bad):
    from voxplane.ui.volume_render_backend import _prepare_texture

    pixels = np.full((11, 2, 2), np.nan, np.float32)
    if not np.isnan(bad):
        pixels[1] = 5
        pixels[5, 0, 1] = bad
    study = replace(volume, modality_pixels=pixels,
                    geometry=replace(volume.geometry, slice_count=11, rows=2, columns=2))
    with pytest.raises(ValueError):
        _prepare_texture(study, "ct", 2)
    pixels[1:] = 10
    with pytest.raises(ValueError):
        _prepare_texture(replace(study, geometry=replace(study.geometry, slice_spacing=0)), "ct", 2)
    pixels[0] = 10
    pixels[5] = np.nan  # The two endpoints are both finite.
    result = _prepare_texture(study, "ct", 2)
    assert result.mask_pixels.shape == (2, 2, 2) and np.all(result.mask_pixels == 255)
    assert np.all(result.pixels == 10)


@pytest.mark.parametrize("ct_depth, pet_depth", [(2, 3), (4, 8), (7, 5), (12, 6)])
@pytest.mark.parametrize("padded", [False, True])
def test_fusion_depth_preview_needs_only_output_and_neighboring_planes(
        volume, monkeypatch, ct_depth, pet_depth, padded):
    from isotome_core import volume_render_data as core
    from voxplane.ui.pet_volume_render_backend import _prepare_fusion_textures
    from voxplane.ui.volume_texture import fit_texture

    def make_layer(length, ct):
        source = np.arange(length * 4, dtype=np.float32).reshape(length, 2, 2)
        if ct:
            source -= 1024
            source[1, 0, 0] = -50000000.
            source[-2, 0, 1] = 5000.
            source[0, 1, 0] = -4096.
        if padded:
            source[0, 1, 1] = np.nan
            source[-3, 1, 1] = np.inf
            source[3, 0, 1] = -np.inf
            source[-1, 0, 1] = np.nan
        source.flags.writeable = False
        return replace(volume, modality_pixels=source,
                       geometry=replace(volume.geometry, slice_count=length, rows=2, columns=2))

    ct, pet = make_layer(13, True), make_layer(11, False)
    targets = ct, pet
    inputs = [v.modality_pixels.copy() for v in targets]
    expected = [fit_texture(layer, depth, fusion_source=v.modality_pixels,
                            window_source=v.modality_pixels if v is ct else None)
                for layer, v, depth in zip(core.prepare_fusion_data(ct, pet), targets,
                                           (ct_depth, pet_depth), strict=True)]
    monkeypatch.setattr(core, "_finite_mask",
                        lambda *_: pytest.fail("allocated a complete mask before reducing a fusion layer"))
    actual = _prepare_fusion_textures(ct, pet, ct_depth, pet_depth)
    for old, new, v, original in zip(expected, actual, targets, inputs, strict=True):
        assert new.pixels.flags.c_contiguous and new.pixels.dtype == np.float32
        assert old.pixels.shape == new.pixels.shape and old.pixels.tobytes() == new.pixels.tobytes()
        assert old.finite_range == new.finite_range and old.valid_range == new.valid_range
        assert new.validity is None and new.mask_pixels is None
        assert new.span_for(v.modality_pixels) == old.span_for(v.modality_pixels)
        np.testing.assert_array_equal(v.modality_pixels, original)
    assert actual[0].pixels[0, 1, 0] == -4096.
    assert actual[0].span_for(ct.modality_pixels) == 50005000.
    if padded:
        assert actual[0].pixels[0, 1, 1] < -50000000.
        assert actual[1].pixels[-1, 0, 1] == 0.


@pytest.mark.parametrize("ct_limit, pet_limit", [(None, 5), (6, 30), (4, 3)])
def test_fusion_layers_accept_independent_shapes_and_refuse_empty_grids(volume, ct_limit, pet_limit):
    from voxplane.ui.pet_volume_render_backend import _prepare_fusion_textures

    ct = replace(volume, modality_pixels=np.full((9, 4, 5), 50., np.float32),
                 geometry=replace(volume.geometry, slice_count=9))
    pet = replace(volume, modality_pixels=np.zeros((13, 4, 5), np.float32),
                  geometry=replace(volume.geometry, slice_count=13))
    c, p = _prepare_fusion_textures(ct, pet, ct_limit, pet_limit)
    assert c.pixels.shape == texture_shape((9, 4, 5), ct_limit)
    assert p.pixels.shape == texture_shape((13, 4, 5), pet_limit)
    assert np.allclose(c.pixels, 50) and np.all(p.pixels == 0)
    if ct_limit is None:
        assert c.pixels is ct.modality_pixels
    with pytest.raises(ValueError):
        _prepare_fusion_textures(ct, replace(pet, modality_pixels=np.full_like(pet.modality_pixels, np.nan)),
                                 ct_limit, pet_limit)
    with pytest.raises(ValueError):
        _prepare_fusion_textures(replace(ct, geometry=replace(ct.geometry, slice_spacing=0)),
                                 pet, ct_limit, pet_limit)


@pytest.mark.parametrize("shape", [(13, 7, 11), (7, 7, 11), (6, 4, 5), (13, 4, 8)])
@pytest.mark.parametrize("bed", [False, True])
@pytest.mark.parametrize("encoded", [False, True])
def test_prepared_edit_masks_preserve_all_contributors(shape, bed, encoded):
    from voxplane.ui.volume_texture import prepare_edit_mask

    rng = np.random.default_rng(34)
    original = (13, 7, 11)
    crop = rng.random(original) > .11
    if encoded:
        crop = np.where(crop, np.uint8(255), np.uint8(0))
    crop = crop[:, :, ::-1]
    crop.flags.writeable = False
    body = np.broadcast_to(rng.random((13, 1, 11)) > .08, original)
    layers = (body, crop) if bed else crop
    padding = np.where(rng.random(shape) > .05, np.uint8(255), np.uint8(0))
    before = crop.copy(), body.copy(), padding.copy()
    for valid in (None, padding):
        mask = prepare_edit_mask(layers, original, shape, valid)
        reference = resize_grid(np.logical_and(crop, body if bed else True), shape)
        assert mask.flags.c_contiguous and mask.dtype == np.uint8
        np.testing.assert_array_equal(mask, np.where(reference, valid if valid is not None else 255, 0))
    for data, expected in zip((crop, body, padding), before, strict=True):
        np.testing.assert_array_equal(data, expected)
    with pytest.raises(ValueError):
        prepare_edit_mask((crop, body[1:]), original, shape, padding)


@pytest.mark.parametrize("shape", [(15, 9, 18), (7, 9, 18), (8, 5, 13)])
def test_edit_mask_truth_does_not_depend_on_bool_bit_patterns(shape):
    from voxplane.ui.volume_texture import prepare_edit_mask

    grid = (15, 9, 18)
    raw = np.resize(np.array([0, 2, 4, 3, 1, 255, 16], dtype=np.uint8), grid)
    flipped = raw[:, ::-1, ::-1]
    pad = np.resize(np.array([0, 35, 128, 255], dtype=np.uint8), shape)
    for x in (raw, flipped, pad):
        x.flags.writeable = False
    for layers in (raw.view(bool), (raw.view(bool), flipped.view(bool)), (raw, flipped.view(bool))):
        expected = raw != 0
        if isinstance(layers, tuple):
            expected &= flipped != 0
        expected = resize_grid(expected, shape)
        result = prepare_edit_mask(layers, grid, shape, pad)
        assert result.dtype == np.uint8 and result.flags.c_contiguous
        np.testing.assert_array_equal(result, np.where(expected, pad, 0))


def test_depth_mask_intersection_does_not_materialize_the_full_source(volume, monkeypatch):
    from voxplane.ui import volume_texture
    from test_volume_view import make_tab

    tab = make_tab()
    view = tab.activeViewport
    shape = (117, 14, 12)
    bed = np.ones(shape, dtype=bool)
    bed[:, 2:6] = False
    crop = np.broadcast_to(np.arange(12) % 3 != 1, shape)
    view._bed_enabled, view._bed_mask, view.crop_mask = True, bed, crop
    view._update_mask()
    assert view.render_mask[0] is bed and view.render_mask[1] is crop
    old = volume_texture.empty_voxel_grid
    allocated = []

    def allocate(dim, *args, **kwargs):
        allocated.append(dim)
        return old(dim, *args, **kwargs)

    monkeypatch.setattr(volume_texture, "empty_voxel_grid", allocate)
    ready = volume_texture.prepare_edit_mask(view.render_mask, shape, (53, *shape[1:]), None)
    assert allocated == [ready.shape]
    np.testing.assert_array_equal(ready[16], (bed[0] & crop[0]) * 255)
    np.testing.assert_array_equal(view.visible_mask, bed & crop)
    view.resetCrop()
    assert view.render_mask is bed
    view.dispose()
    assert view.render_mask is None
