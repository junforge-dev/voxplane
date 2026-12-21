"""Immutable, bit-packed crop and table masks for large 3D views.

Only the display and crop workers ask for slabs. Loading a saved mask or
recording an undo step must not expand a whole volume on the GUI thread.
"""
from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
from math import prod
from operator import index
import base64
import zlib

import numpy as np

from voxplane.core.render_cancellation import check_render_cancelled


_PACK_THRESHOLD = 16 * 1024**2


def use_packed_edits(size):
    return size >= _PACK_THRESHOLD


def decode_bits(encoded, length):
    """Bound decompression by the previously checked storage budget."""
    stream = zlib.decompressobj()
    data = stream.decompress(base64.b64decode(encoded, validate=True), length + 1)
    if len(data) != length or not stream.eof or stream.unused_data:
        raise ValueError("Invalid compressed mask")
    return data


@dataclass(frozen=True, slots=True)
class StoredEditMask:
    """A history entry keeps these immutable strings, never the live buffer."""
    shape: tuple[int, int, int]
    encoded: str = field(repr=False)
    digest: str


@dataclass(frozen=True, slots=True, eq=False, weakref_slot=True)
class PackedEditMask:
    stored: StoredEditMask
    _bits: bytes | None = field(default=None, repr=False)

    @classmethod
    def validated(cls, shape, data, encoded):
        size = prod(shape)
        # Flattened NumPy packing pads the low bits of the last byte with zeros.
        if (not isinstance(data, bytes) or len(data) != (size + 7) // 8
                or not size or data[-1] & ((1 << (-size % 8)) - 1)):
            raise ValueError("Invalid packed volume mask")
        return cls(StoredEditMask(shape, encoded, sha256(data).hexdigest()), data)

    @property
    def shape(self):
        return self.stored.shape

    @property
    def nbytes(self):
        return (self.size + 7) // 8

    @property
    def size(self):
        return prod(self.shape)

    def _data(self):
        if self._bits is None:
            # Only an internal undo / redo can defer unpacking. A file reader
            # validates the complete stream before passing it to the view.
            check_render_cancelled()
            data = decode_bits(self.stored.encoded, self.nbytes)
            if sha256(data).hexdigest() != self.stored.digest:
                raise ValueError("Inconsistent edit history")
            check_render_cancelled()
            object.__setattr__(self, "_bits", data)
        return self._bits

    def byte_planes(self):
        """Read-only packed planes. Unaligned masks share bytes across planes."""
        depth, rows, cols = self.shape
        if (rows * cols) % 8:
            return None
        return np.frombuffer(self._data(), dtype=np.uint8).reshape(depth, -1)

    def __getitem__(self, key):
        """Read one plane or adjacent planes, including non-byte-aligned offsets."""
        depth, rows, cols = self.shape
        if isinstance(key, slice):
            first, stop, step = key.indices(depth)
            if step != 1:
                raise ValueError("Expected a contiguous stack of planes")
            shape = (max(0, stop - first), rows, cols)
        else:
            first = index(key)
            if first < 0:
                first += depth
            if not 0 <= first < depth:
                raise IndexError(key)
            shape = (rows, cols)
        begin, offset = divmod(first * rows * cols, 8)
        count = prod(shape)
        if not count:
            return np.empty(shape, dtype=np.bool_)
        bits = np.frombuffer(self._data(), dtype=np.uint8, offset=begin, count=(offset + count + 7) // 8)
        return np.unpackbits(bits, count=offset + count)[offset:].view(np.bool_).reshape(shape)


def prepare_edit_storage(mask):
    """Run on the edit worker. Shared planes already have a smaller representation."""
    if (not use_packed_edits(mask.size) or mask.dtype != np.bool_ or mask.ndim != 3
            or not mask.flags.c_contiguous or 0 in mask.strides):
        return mask
    check_render_cancelled()
    # Keep the original C-order bit layout. Each complete block is byte
    # aligned, so only the very last block can add padding.
    flat = mask.reshape(-1)
    packed = BytesIO()
    compressor = zlib.compressobj()
    chunks = []
    for start in range(0, flat.size, 8 << 20):
        check_render_cancelled()
        block = np.packbits(flat[start:start + (8 << 20)])
        packed.write(block)
        chunks.append(compressor.compress(block))
    chunks.append(compressor.flush())
    check_render_cancelled()
    encoded = base64.b64encode(b"".join(chunks)).decode("ascii")
    return PackedEditMask.validated(mask.shape, packed.getvalue(), encoded)
