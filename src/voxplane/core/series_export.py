"""Transactional series export. Source files are always read-only."""
from voxplane.i18n.messages import error_message
from voxplane.i18n import message as _msg

from contextlib import closing, contextmanager
from dataclasses import dataclass
import os
from datetime import datetime
from pathlib import Path
import shutil
import tempfile
from threading import Event
import uuid

from isotome_core.errors import error_code
from isotome_core.patient_identity import patient_id_scope
from isotome_core.source_identity import check_frame_identity, file_revision

from voxplane.qt_export.export_images import frame_image
from voxplane.model import DicomInstanceMeta


class ExportCancelled(Exception):
    pass


class ExportError(ValueError):
    """User-facing errors must not include source paths or patient metadata."""


@dataclass(frozen=True)
class ExportSource:
    instance: DicomInstanceMeta
    selected: tuple[int, ...] | None

    def frames(self, file_format):
        if file_format == "png" and self.selected is not None:
            return self.selected
        return range(self.instance.number_of_frames)

    def check_header(self, header, revision=None):
        instance = self.instance
        identity = (("SOPInstanceUID", instance.sop_instance_uid), ("StudyInstanceUID", instance.study_instance_uid),
                    ("SeriesInstanceUID", instance.series_instance_uid), ("PatientID", instance.patient_id),
                    ("IssuerOfPatientID", instance.patient_id_issuer), ("PatientName", instance.patient_name), ("StudyDate", instance.study_date),
                    ("SeriesDescription", instance.series_description), ("StudyDescription", instance.study_description))
        if (instance.source_revision is not None
                and (revision or file_revision(instance.path)) != instance.source_revision):
            raise ExportError(_msg("export.sourceChanged"))
        if (any(str(header.get(key) or "") != value for key, value in identity)
                or patient_id_scope(header) != instance.patient_id_scope
                or max(1, int(header.get("NumberOfFrames", 1))) != instance.number_of_frames):
            raise ExportError(_msg("export.sourceChanged"))

        if instance.source_revision is None and instance.frame_index is None:
            try:
                check_frame_identity(instance, header)
            except ValueError as exc:
                raise ExportError(_msg("export.sourceChanged")) from exc


def check_anonymous_pixels(dataset):
    """Only expose known pixel privacy messages, never a raw decoder error."""
    from voxplane.core.dicom_anonymizer import check_pixel_identity

    try:
        check_pixel_identity(dataset)
    except InterruptedError:
        raise
    except Exception as exc:
        code = error_code(exc)
        if code not in {"text.0155", "text.0156", "text.0157", "text.0158", "export.pixelDeclaration"}:
            code = "text.0455"
        raise ExportError(_msg(code)) from exc


def _check_deflated_end(stream, size):
    """Check the physical end as well as the logical dataset parsed by pydicom."""
    from pydicom.filereader import read_dataset, read_preamble
    import zlib

    # dcmread inflates only the first stream. A second stream or raw elements
    # after it would be invisible to the normal tag checks. Reuse this open
    # descriptor and bound the read and output blocks during verification.
    stream.seek(0)
    read_preamble(stream, force=False)
    read_dataset(stream, is_implicit_VR=False, is_little_endian=True,
                 stop_when=lambda tag, vr, length: tag.group != 0x0002)
    decoder = zlib.decompressobj(-zlib.MAX_WBITS)
    try:
        while not decoder.eof:
            chunk = decoder.unconsumed_tail or stream.read(65536)
            if not chunk:
                raise ExportError(_msg("text.0455"))
            size -= len(decoder.decompress(chunk, 65536))
            if size < 0:
                raise ExportError(_msg("text.0455"))
    except zlib.error as exc:
        raise ExportError(_msg("text.0455")) from exc
    # A single zero byte may pad an odd-length deflate stream.
    if size or decoder.unused_data + stream.read(2) not in (b"", b"\0"):
        raise ExportError(_msg("text.0455"))


def _anonymous_dataset(stream, *, full):
    """Check the entire top-level dataset, including declarations after Pixel Data."""
    from pydicom.filereader import read_partial
    from pydicom.uid import DeflatedExplicitVRLittleEndian

    seen = set()
    deferred = []
    limit = 64 * 1024

    def inspect(tag, vr, length):
        # PS3.5 7.1 requires unique tags within a dataset. By the time a
        # Dataset exists, the last occurrence has already hidden earlier ones.
        if tag in seen:
            raise ExportError(_msg("text.0455"))
        seen.add(tag)
        # These two flags are CS. A binary VR can leave even an affirmative
        # value padded with NULs and make it look like an unknown declaration.
        if tag in (0x00280301, 0x00280302) and vr not in (None, "CS"):
            raise ExportError(_msg("text.0455"))
        if not full and length > limit:
            deferred.append(tag)
        return False

    dataset = read_partial(stream, stop_when=inspect, defer_size=None if full else limit)
    # A stray top-level item delimiter stops pydicom before the callback
    # sees it. Check the logical stream (inflated for Deflated Explicit VR)
    # before a deferred element can change its position.
    source = dataset.buffer if dataset.buffer is not None else stream
    consumed = source.tell()
    source.seek(0, os.SEEK_END)
    if consumed != source.tell():
        raise ExportError(_msg("text.0455"))
    if dataset.file_meta.get("TransferSyntaxUID") == DeflatedExplicitVRLittleEndian:
        _check_deflated_end(stream, consumed)
    if not full:
        # Skip native samples and encapsulated fragments by length, not by
        # searching binary values for tag bytes. Never hand deferred pixels
        # to an image renderer that copies metadata or iterates the dataset.
        for tag in (0x7FE00008, 0x7FE00009, 0x7FE00010, 0xFFFCFFFC):
            if tag in dataset:
                del dataset[tag]
        # Resolve large non-pixel metadata on this descriptor before the
        # frame iterator owns its position. Deflated files have their own buffer.
        if dataset.buffer is None:
            dataset.buffer = stream
        for tag in deferred:
            if tag in dataset:
                dataset.get_item(tag)
    check_anonymous_pixels(dataset)
    return dataset


@contextmanager
def checked_source(path, source, *, anonymous=False, full=False, revision=None):
    """Read metadata and payload from one open file; reject any revision change."""
    import pydicom
    before = file_revision(path)
    if revision is not None and revision != before:
        raise ExportError(_msg("export.sourceChanged"))
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != (before.device, before.inode):
            raise ExportError(_msg("export.sourceChanged"))
        if anonymous:
            dataset = _anonymous_dataset(stream, full=full)
        else:
            dataset = pydicom.dcmread(stream, stop_before_pixels=not full)
        if source is not None:
            source.check_header(dataset, before)
        stream.seek(0)
        yield dataset, stream, before
        if before != file_revision(path):
            raise ExportError(_msg("export.sourceChanged"))


def write_dicom(path, output, source, anonymizer, *, revision=None):
    """Stage one file and return the revision actually read, even without a catalog."""
    with checked_source(path, source, anonymous=anonymizer is not None,
                        full=anonymizer is not None, revision=revision) as (dataset, stream, observed):
        if anonymizer is not None:
            try:
                anonymizer.apply(dataset)
            except ValueError as exc:
                code = error_code(exc)
                if code in ("export.compressedMetadata", "export.pixelLength",
                            "export.unusedBits", "export.colorProfile", "export.pixelDeclaration",
                            "export.identifyingCode"):
                    raise ExportError(_msg(code)) from None
                if code == "import.conflictingSeries":
                    raise ExportError(_msg("export.patientConflict")) from None
                raise
            dataset.save_as(output, enforce_file_format=True)
        else:
            with output.open("xb") as destination:
                shutil.copyfileobj(stream, destination, length=1024 * 1024)
    return observed


def verify_staged_sources(revisions, check_cancelled):
    """Earlier files may change while later images are encoded. Check once per physical input."""
    for revision in revisions:
        check_cancelled()
        try:
            current = file_revision(Path(revision.path))
        except OSError as exc:
            raise ExportError(_msg("export.sourceChanged")) from exc
        if current != revision:
            raise ExportError(_msg("export.sourceChanged"))
    check_cancelled()


def export_sources(instances):
    """Group the selected browser frames by physical file in export order."""
    files = {}
    indices = {}
    for instance in instances:
        files.setdefault(instance.path, instance)
        if instance.frame_index is not None:
            indices.setdefault(instance.path, set()).add(instance.frame_index)
    return tuple(ExportSource(instance, tuple(sorted(indices[path])) if path in indices else None)
                 for path, instance in files.items())


@dataclass(frozen=True)
class ExportRequest:
    paths: tuple[Path, ...]
    directory: Path
    format: str = "dicom"
    anonymous: bool = True
    frames: tuple[tuple[Path, int], ...] = ()
    sources: tuple[ExportSource, ...] = ()
    ct_per_frame_range: bool = False

    @classmethod
    def from_sources(cls, sources, directory, file_format, anonymous, *, ct_per_frame_range=False):
        paths = tuple(source.instance.path for source in sources)
        frames = tuple((source.instance.path, index) for source in sources for index in source.selected or ())
        return cls(paths, directory, file_format, anonymous, frames, sources,
                   ct_per_frame_range=ct_per_frame_range)


@dataclass(frozen=True)
class ExportResult:
    directory: Path
    file_count: int
    frame_count: int
    format: str


def export_series(request: ExportRequest, *, cancel=None, progress=None):
    from voxplane.core.pixel_codecs import iter_decoded_pixels, PixelDecodeError
    from voxplane.core.dicom_anonymizer import Anonymizer
    cancel = cancel or Event()
    progress = progress or (lambda completed, total: None)

    def check_cancelled():
        if cancel.is_set():
            raise ExportCancelled()

    if request.format not in ("png", "dicom"):
        raise ExportError(_msg('text.0139'))
    paths = tuple(dict.fromkeys(Path(path) for path in request.paths))
    if not paths:
        raise ExportError(_msg('text.0140'))
    selections = {}
    for path, index in request.frames:
        if Path(path) not in paths or type(index) is not int or index < 0:
            raise ExportError(_msg('text.0443'))
        selections.setdefault(Path(path), set()).add(index)
    root = Path(request.directory).expanduser()
    if not root.is_absolute():
        raise ExportError(_msg('text.0048'))
    stage = None
    try:
        # Validate all inputs before publishing any output, including late-series
        # burned-in annotations and multi-frame image counts.
        frame_counts, revisions = [], []
        anonymizer = Anonymizer() if request.anonymous and request.format == "dicom" else None
        if request.sources and tuple(i.instance.path for i in request.sources) != paths:
            raise ExportError(_msg("export.sourceChanged"))
        for index, path in enumerate(paths, 1):
            check_cancelled()
            try:
                source = request.sources[index - 1] if request.sources else None
                with checked_source(path, source, anonymous=request.anonymous) as (header, _, revision):
                    if anonymizer is not None:
                        try:
                            anonymizer.register_patient(header)
                        except ValueError as exc:
                            raise ExportError(_msg("export.patientConflict")) from exc
                    if request.format == "png":
                        from isotome_core.image_facts import check_presentation
                        check_presentation(header)
                    count = max(1, int(getattr(header, "NumberOfFrames", 1)))
                    if path in selections and max(selections[path]) >= count:
                        raise ValueError("Invalid frame index")
                    selected_count = len(selections[path]) if request.format == "png" and path in selections else count
                    frame_counts.append(selected_count)
                    revisions.append(revision)
            except ExportError:
                raise
            except Exception as exc:
                raise ExportError(_msg('text.0142', value1=index)) from exc
        total = sum(frame_counts) if request.format == "png" else len(paths)
        progress(0, total)
        root.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=".export-", dir=root))
        completed = 0
        for index, path in enumerate(paths, 1):
            check_cancelled()
            try:
                source = request.sources[index - 1] if request.sources else None
                revision = revisions[index - 1]
                if request.format == "dicom":
                    output = stage / f"instance-{index:06d}.dcm"
                    write_dicom(path, output, source, anonymizer, revision=revision)
                    completed += 1
                    progress(completed, total)
                else:
                    with checked_source(path, source, anonymous=request.anonymous, revision=revision) as (dataset, stream, _):
                        count = 0
                        indices = sorted(selections[path]) if path in selections else list(range(frame_counts[index - 1]))
                        with closing(iter_decoded_pixels(stream, header=dataset, indices=indices)) as frames:
                            for pixels, frame_index in zip(frames, indices):
                                check_cancelled()
                                image = frame_image(pixels, dataset, frame_index,
                                                    ct_per_frame_range=request.ct_per_frame_range)
                                if not request.anonymous:
                                    for key in ("PatientName", "PatientID", "StudyInstanceUID", "SeriesInstanceUID"):
                                        image.setText(key, str(getattr(dataset, key, "")))
                                output = stage / f"instance-{index:06d}-frame-{frame_index + 1:06d}.png"
                                if not image.save(str(output), "PNG"):
                                    raise ExportError(_msg('text.0143'))
                                completed += 1
                                count += 1
                                progress(completed, total)
                        if count != frame_counts[index - 1]:
                            raise ExportError(_msg('text.0144', value1=index))
            except PixelDecodeError as exc:
                raise ExportError(error_message(exc)) from exc
            except (ExportCancelled, ExportError):
                raise
            except Exception as exc:
                raise ExportError(_msg('text.0145', value1=index)) from exc
        name = "series-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:12]
        destination = root / name
        verify_staged_sources(revisions, check_cancelled)
        stage.rename(destination)
        stage = None
        return ExportResult(destination, completed, sum(frame_counts), request.format)
    except (ExportCancelled, ExportError):
        raise
    except OSError as exc:
        raise ExportError(_msg('text.0146')) from exc
    finally:
        if stage is not None:
            shutil.rmtree(stage)
