"""Small self-contained DICOM fixtures with known source samples."""
import numpy as np
from pydicom import uid
from pydicom.dataset import FileDataset, FileMetaDataset

from voxplane.core.dicom_scanner import DicomFolderScanner


def append_element(path, tag, vr, value):
    """Write a top-level element *after* Pixel Data, without re-sorting the file."""
    from pydicom import dcmread
    from pydicom.dataelem import DataElement
    from pydicom.filebase import DicomBytesIO
    from pydicom.filewriter import write_data_element

    syntax = dcmread(path, stop_before_pixels=True).file_meta.TransferSyntaxUID
    buffer = DicomBytesIO()
    buffer.is_implicit_VR, buffer.is_little_endian = syntax.is_implicit_VR, syntax.is_little_endian
    write_data_element(buffer, DataElement(tag, vr, value))
    with path.open("ab") as stream:
        stream.write(buffer.getvalue())


def image(sop=uid.DigitalXRayImageStorageForPresentation, modality="DX", data=None, *, frames=False):
    meta = FileMetaDataset()
    meta.TransferSyntaxUID = uid.ExplicitVRLittleEndian
    ds = FileDataset(None, {}, file_meta=meta, preamble=bytes(128))
    ds.SOPClassUID = meta.MediaStorageSOPClassUID = sop
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID = uid.generate_uid()
    ds.StudyInstanceUID, ds.SeriesInstanceUID = uid.generate_uid(), uid.generate_uid()
    ds.PatientID, ds.PatientName = "EXAMPLE", "Synthetic"
    ds.Modality = modality
    ds.SeriesNumber, ds.InstanceNumber = 1, 1
    ds.SeriesDescription = f"Synthetic {modality}"
    if data is None:
        data = np.arange(4096, dtype="<u2").reshape(64, 64)
    if frames:
        ds.NumberOfFrames = len(data)
    pixels = data[0] if frames else data
    ds.Rows, ds.Columns = pixels.shape[:2]
    if pixels.ndim == 3:
        ds.SamplesPerPixel, ds.PhotometricInterpretation, ds.PlanarConfiguration = 3, "RGB", 0
    else:
        ds.SamplesPerPixel, ds.PhotometricInterpretation = 1, "MONOCHROME2"
    ds.BitsAllocated = ds.BitsStored = data.itemsize * 8
    ds.HighBit, ds.PixelRepresentation = ds.BitsStored - 1, int(data.dtype.kind == "i")
    ds.PixelData = data.tobytes()
    return ds


def scan(root, *datasets):
    root.mkdir(parents=True, exist_ok=True)
    files = []
    for i, ds in enumerate(datasets):
        file = root / f"image-{i}.dcm"
        ds.save_as(file, enforce_file_format=True)
        files.append(file)
    return list(DicomFolderScanner().scan_files(files, folder=root))[-1]


def open_images(app, root, *datasets):
    from test_dicom_tags import wait_until
    app.panelController.acceptPacsImport(scan(root, *datasets))
    ws = app.workspaceController
    wait_until(lambda: ws.activeViewport is not None and ws.activeViewport.loadState == "ready")
    return ws.activeViewport
