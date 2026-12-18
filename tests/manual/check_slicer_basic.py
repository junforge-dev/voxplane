"""Check synthetic 2-D frames with the Isotome loader and 3D Slicer's two readers.

Run with the VoxPlane test environment and pass a path to PythonSlicer.
The subprocess reads generated files only. No Slicer scene or database.
"""
from pathlib import Path
import os
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np


def truth(bits):
    t, y, x = np.indices((3, 64, 128))
    ramp = (x * 13 + y * 37 + t * 59) * ((1 << (bits - 8)) + 1) + t
    return (ramp % (1 << bits)).astype("u1" if bits == 8 else "<u2")


def verify(path, array):
    bits = int(path.stem.split("-")[1])
    np.testing.assert_array_equal(array, truth(bits), err_msg=path.name)


def generate(root):
    from pydicom import uid
    from benchmark_basic_images import make_object

    cases = (
        ("US", uid.UltrasoundMultiFrameImageStorage, (8, 16)),
        ("XA", uid.XRayAngiographicImageStorage, (8, 12)),
        ("RF", uid.XRayRadiofluoroscopicImageStorage, (8, 12)),
        ("SC", uid.MultiFrameGrayscaleByteSecondaryCaptureImageStorage, (8,)),
        ("SC", uid.MultiFrameGrayscaleWordSecondaryCaptureImageStorage, (16,)),
    )
    files = []
    for kind, sop, depths in cases:
        for bits in depths:
            ds = make_object(kind.lower(), 3, 64, 128, bits, sop)
            if kind == "SC":
                ds.Modality = "OT"
            ds.NumberOfFrames, ds.FrameTime, ds.FrameIncrementPointer = 3, 40, 0x00181063
            ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = uid.generate_uid()
            ds.InstanceNumber = 1
            ds.PixelData = truth(bits).tobytes()
            for encoding in ("native", "rle"):
                if encoding == "rle":
                    ds.compress(uid.RLELossless, encoding_plugin="pydicom")
                path = root / f"{kind}-{bits}-{encoding}.dcm"
                ds.save_as(path, enforce_file_format=True)
                files.append(path)
    return files


def slicer_check(root):
    import vtkITK
    from vtk.util.numpy_support import vtk_to_numpy

    files = sorted(root.glob("*.dcm"))
    assert files
    for backend in ("GDCM", "DCMTK"):
        for path in files:
            # Match DICOMScalarVolumePlugin's native series reader. No
            # spatial reconstruction or anatomical axis inference is tested.
            reader = vtkITK.vtkITKArchetypeImageSeriesScalarReader()
            reader.SetArchetype(str(path))
            reader.AddFileName(str(path))
            reader.SetSingleFile(0)
            reader.SetOutputScalarTypeToNative()
            reader.SetDesiredCoordinateOrientationToNative()
            reader.SetUseNativeOriginOn()
            getattr(reader, "SetDICOMImageIOApproachTo" + backend)()
            reader.Update()
            image = reader.GetOutput()
            dims = image.GetDimensions()
            assert dims == (128, 64, 3), (backend, path.name, dims)
            array = vtk_to_numpy(image.GetPointData().GetScalars()).reshape(dims[::-1])
            verify(path, array)
            print(backend, path.name, "ok", flush=True)


def main(executable):
    from voxplane.core.dicom_loader import DicomLoader

    with TemporaryDirectory(prefix="synthetic-cine-") as folder:
        root = Path(folder)
        loader = DicomLoader()
        for path in generate(root):
            # Request out of sequence, then reassemble by original frame index.
            frames = {i: loader.read_frame(path, i)[1] for i in (2, 0, 1)}
            verify(path, np.stack([frames[i] for i in range(3)]))
            print("Isotome", path.name, "ok", flush=True)
        env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "PYTHONHOME"}}
        subprocess.run([executable, str(Path(__file__).resolve()), "--read", folder],
                       env=env, check=True, timeout=180)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions.")
    if len(sys.argv) == 2:
        main(sys.argv[1])
    elif len(sys.argv) == 3 and sys.argv[1] == "--read":
        slicer_check(Path(sys.argv[2]))
    else:
        raise SystemExit("Usage: check_slicer_basic.py /path/to/PythonSlicer")
