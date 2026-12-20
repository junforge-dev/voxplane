"""Voxel-center bounds shared by the reference and reader comparison tests."""
from itertools import product

import numpy as np


def corners(shape):
    """Homogeneous coordinates. A component of an affine attains its extrema here."""
    return np.array([(*index, 1.) for index in product(*((0, n - 1) for n in shape))]).T
