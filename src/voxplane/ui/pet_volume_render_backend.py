"""Depth-correct CT/PET compositing with separate physical grids and transfer functions."""
from voxplane.i18n import message as _msg
from dataclasses import replace
from itertools import product
import numpy as np
from vtkmodules.vtkCommonMath import vtkMatrix4x4
from vtkmodules.vtkCommonDataModel import vtkPiecewiseFunction
from vtkmodules.vtkRenderingCore import vtkVolume, vtkVolumeProperty, vtkColorTransferFunction
from vtkmodules.vtkRenderingVolume import vtkMultiVolume

from voxplane.core.pet_fusion import rigid_matrix
from voxplane.core.volume_render_data import prepare_volume_data
from voxplane.core.pseudocolor import COLOR_MAP_SPECS
from voxplane.model.dicom_core import VolumeGeometry
from voxplane.volume_presets import VOLUME_PRESET_BY_ID
from .volume_render_backend import VolumeRenderBackend, volume_to_vtk, create_transfer_functions
from .volume_ray import guard_volume_rays
from .volume_texture import fit_texture, fusion_depth_preview, preview_ray_step, texture_shape


def fusion_camera_geometry(ct, pet, transform):
    """Fit the union in patient space, including rotated and translated PET."""
    corners = []
    for volume, matrix in ((ct, np.eye(4)), (pet, rigid_matrix(transform))):
        g = volume.geometry
        indices = np.array([(*p, 1) for p in product((0, g.slice_count-1),
                                                   (0, g.rows-1), (0, g.columns-1))])
        corners.extend((matrix @ g.voxel_to_patient @ indices.T).T[:, :3])
    low, high = np.min(corners, axis=0), np.max(corners, axis=0)
    size = np.maximum(high-low, .001)
    return VolumeGeometry(slice_count=2, rows=2, columns=2,
        column_spacing=size[0], row_spacing=size[1], slice_spacing=size[2],
        origin_patient=tuple(low), column_index_direction_patient=(1, 0, 0),
        row_index_direction_patient=(0, 1, 0), slice_index_direction_patient=(0, 0, 1))


def pet_transfer_functions(upper, threshold, palette, alpha):
    if not np.isfinite([upper, threshold, alpha]).all() or not 0 <= threshold < upper or not 0 <= alpha <= 1:
        raise ValueError(_msg('text.0012'))
    colors = vtkColorTransferFunction()
    for position, rgb in COLOR_MAP_SPECS[palette][1]:
        colors.AddRGBPoint(position * upper, *(value/255 for value in rgb))
    opacity = vtkPiecewiseFunction()
    opacity.AddPoint(0, 0)
    opacity.AddPoint(threshold, 0)
    opacity.AddPoint(threshold + (upper-threshold)*.3, .25*alpha)
    opacity.AddPoint(upper, alpha)
    return colors, opacity


def padding_safe_vtk(volume, pet=False, prepared=None):
    prepared = prepared if prepared is not None else prepare_volume_data(volume, "pet" if pet else "ct")
    return volume_to_vtk(volume, prepared, scalar_name="Intensity")


def _prepare_layer(volume, padding, limit):
    source = volume.modality_pixels
    shape = texture_shape(source.shape, limit)
    if (shape != source.shape and shape[1:] == source.shape[1:] and source.size
            and source.dtype == np.float32 and source.flags.c_contiguous):
        return fusion_depth_preview(volume, padding, shape)
    return fit_texture(prepare_volume_data(volume, padding), limit, fusion_source=source,
                       window_source=source if padding == "ct" else None)


def _prepare_fusion_textures(ct, pet, limit, pet_limit=None):
    return (_prepare_layer(ct, "ct", limit),
            _prepare_layer(pet, "pet", limit if pet_limit is None else pet_limit))


class PetVolumeRenderBackend(VolumeRenderBackend):
    def __init__(self, widget, controller):
        super().__init__(widget)
        self.controller = controller
        self.renderer.RemoveVolume(self.actor)
        self.actor = vtkMultiVolume()
        guard_volume_rays(self.actor)
        self.actor.SetMapper(self.mapper)
        self.layers = (vtkVolume(), vtkVolume())
        for port, layer in enumerate(self.layers):
            prop = vtkVolumeProperty()
            prop.SetInterpolationTypeToLinear()
            prop.IndependentComponentsOn()
            layer.SetProperty(prop)
            self.actor.SetVolume(layer, port)
        self.renderer.AddVolume(self.actor)
        self._sources = [None, None]
        self._buffers = [None, None]
        self._ct_padding = None

    def preparation_key(self, volume):
        scene = self.controller.scene
        return self._texture_key(scene.ct_volume), self._texture_key(scene.pet_volume)

    def _texture_sources(self, volume=None):
        scene = self.controller.scene
        return scene.ct_volume, scene.pet_volume

    def preparation_request(self, volume):
        ct, pet = self._texture_sources()
        return _prepare_fusion_textures, (ct, pet, self.texture_limit_for(ct), self.texture_limit_for(pet))

    def set_volume(self, volume, prepared=None):
        self.volume = volume
        if prepared is not None:
            self._install_layers(self.controller.scene, prepared)

    def _install_layers(self, scene, prepared=None):
        previews = []
        for port, volume in enumerate((scene.ct_volume, scene.pet_volume)):
            key = self._texture_key(volume)
            if key != self._sources[port]:
                if prepared is None:
                    data = _prepare_layer(volume, "pet" if port else "ct", self.texture_limit_for(volume))
                else:
                    data = prepared[port]
                image, pixels = padding_safe_vtk(volume, bool(port), data)
                self.mapper.SetInputDataObject(port, image)
                self._sources[port], self._buffers[port] = key, (image, pixels)
                if port == 0:
                    self._ct_padding = None
                    if data.valid_range is not None:
                        bounds = getattr(data, "finite_range", None)
                        lowest = bounds[0] if bounds else float(data.pixels.min())
                        if lowest < data.valid_range[0]:
                            self._ct_padding = lowest, data.valid_range[0]
            source, display = volume.modality_pixels.shape, self._buffers[port][1].shape
            if source != display:
                previews.append(("PET" if port else "CT", source, display))
        self._set_source_notices(tuple(previews), scene.ct_volume, scene.pet_volume)

    def apply_mask(self, mask):
        pass  # The 3D tab has no destructive crop/edit tools.

    def apply_display(self, state):
        c, scene = self.controller, self.controller.scene
        if scene is None:
            return
        self._install_layers(scene)
        transform = rigid_matrix(scene.request.transform)
        matrix = vtkMatrix4x4()
        matrix.DeepCopy(transform.ravel())
        self.layers[1].SetUserMatrix(matrix)
        self.camera_geometry = fusion_camera_geometry(scene.ct_volume, scene.pet_volume, transform)
        preset = VOLUME_PRESET_BY_ID[c.ctPreset]
        colors, opacity = create_transfer_functions(preset,
            state.window or preset.default_window or scene.ct_window,
            c.ctOpacity if c.volumeMode != "pet" else 0)
        if self._ct_padding is not None:
            fill, low = self._ct_padding
            # A wide window can expose the CT fill. Preserve the transfer
            # curve above the true minimum, including a legitimate -4096.
            if opacity.GetValue(fill) > 0:
                if low >= opacity.GetRange()[1]:
                    alpha = opacity.GetValue(low)
                    opacity.RemoveAllPoints()
                    opacity.AddPoint(low, alpha)
                else:
                    opacity.AdjustRange((low, opacity.GetRange()[1]))
                opacity.AddPoint(fill, 0., .5, 1.)
        ct_prop = self.layers[0].GetProperty()
        ct_prop.SetColor(colors)
        ct_prop.SetScalarOpacity(opacity)
        ct_prop.SetShade(preset.shade)
        ct_prop.SetAmbient(preset.ambient)
        ct_prop.SetDiffuse(preset.diffuse)
        ct_prop.SetSpecular(preset.specular)
        ct_prop.SetScalarOpacityUnitDistance(preset.opacity_unit_distance)
        colors, opacity = pet_transfer_functions(c.petUpper, c.petThreshold, c.petPalette,
            c.petOpacity if c.volumeMode != "ct" else 0)
        pet_prop = self.layers[1].GetProperty()
        pet_prop.SetColor(colors)
        pet_prop.SetScalarOpacity(opacity)
        pet_prop.ShadeOff()
        g = scene.pet_volume.geometry
        pet_prop.SetScalarOpacityUnitDistance(min(g.column_spacing, g.row_spacing, g.slice_spacing))
        step = min(scene.ct_volume.geometry.column_spacing, scene.ct_volume.geometry.row_spacing,
                   scene.ct_volume.geometry.slice_spacing, g.column_spacing, g.row_spacing, g.slice_spacing)
        if self._preview_grids:
            step = max(step, preview_ray_step(scene.ct_volume, index_grid=False),
                       preview_ray_step(scene.pet_volume, index_grid=False))
        self.mapper.SetSampleDistance(step)

    def _input_images(self):
        return [pair[0] for pair in self._buffers if pair is not None]

    def _release_scene(self):
        super()._release_scene()
        self._sources, self._buffers = [None, None], [None, None]
        self.controller = None
