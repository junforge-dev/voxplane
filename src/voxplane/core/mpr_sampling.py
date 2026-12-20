"""Desktop MPR quality policy. A saved grid keeps its original patient coordinates."""

import numpy as np

from voxplane.core.mpr_reslicer import MprReslicer
from voxplane.model.dicom_core import MprGridSpec


# A 512-wide scan can retain every row through 4096 slices. Bound the
# allocation independently so a square acquisition cannot request 4096².
MAX_MPR_EDGE = 4096
MAX_MPR_PIXELS = 2 * 1024**2


def desktop_reslicer() -> MprReslicer:
    return MprReslicer(MAX_MPR_EDGE, max_output_pixels=MAX_MPR_PIXELS)


def valid_plane_grid(grid, *, allow_cpr=False) -> bool:
    # Cross sections include both ends of the path and have an existing,
    # separate 4097-sample contract.
    edge, pixels = (4097, 4 * 1024**2) if allow_cpr else (MAX_MPR_EDGE, MAX_MPR_PIXELS)
    return (isinstance(grid, MprGridSpec)
            and type(grid.rows) is int and type(grid.columns) is int
            and 1 <= grid.rows <= edge and 1 <= grid.columns <= edge
            and grid.rows * grid.columns <= pixels)


def reduced_sampling(geometry, volume) -> bool:
    """Flag capped and legacy grids whose long axis skips native detail."""
    if geometry is None or volume is None or max(geometry.rows, geometry.columns) < 1024:
        return False
    steps = geometry.image_index_to_voxel(volume.geometry)[:3, 1:3]
    return any(size >= 1024 and step > 1 + 1e-6
               for size, step in zip((geometry.rows, geometry.columns), np.linalg.norm(steps, axis=0)))
