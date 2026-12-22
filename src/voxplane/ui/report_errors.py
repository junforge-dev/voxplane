"""User-facing report failures must not reproduce paths or source metadata."""
import errno
import re

from isotome_core.errors import error_code
from isotome_core.messages import Message
from voxplane.i18n import message


_STATIC_MESSAGES = frozenset({
    "errors.workerStart",
    "errors.outOfMemory", "results.invalidSource", "results.changedSource", "results.locationUnavailable",
    "analysis.sourceMismatch", "report.protectSource", "output.protectSource", "output.importPending",
    "report.imageUnavailable", "inventory.changed", "inventory.patient",
    "text.0155", "text.0156", "text.0157", "text.0158", "text.0182",
    "text.0380", "text.0383", "text.0390", "text.0391", "text.0393", "text.0397",
    "text.0455", "export.pixelDeclaration",
})


def report_error(error, *, saving=False, preview=False):
    """Rebuild messages from known codes and generated measurement labels only."""
    code = error_code(error)
    if code in _STATIC_MESSAGES:
        return message(code)
    if code in ("report.analysisUnavailable", "report.analysisNoFingerprint") and error.args:
        token = error.args[0]
        identifier = token.values.get("id") if isinstance(token, Message) else None
        if isinstance(identifier, str) and re.fullmatch(r"QA|M[0-9]{3,}", identifier):
            return message(code, id=identifier)
        return message("results.invalidSource")
    if preview:
        return message("report.previewFailed")
    if saving and isinstance(error, OSError):
        if error.errno in (errno.EISDIR, errno.ENOENT, errno.ENOTDIR):
            return message("report.saveDestination")
        if error.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
            return message("report.savePermission")
        if error.errno == errno.ENOSPC:
            return message("report.saveSpace")
        return message("report.outputFailed")
    return message("report.createFailed")
