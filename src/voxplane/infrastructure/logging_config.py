from __future__ import annotations

from copy import copy
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtCore import QStandardPaths


class _DiagnosticFormatter(logging.Formatter):
    """Use static application events. Never interpolate reader or library data."""

    def format(self, record):
        event = copy(record)  # Other handlers may have already formatted a traceback.
        event.exc_text = event.stack_info = None
        event.args = ()
        if event.name.partition(".")[0] in {"voxplane", "isotome_core", "isotome_pacs",
                                            "isotome_ai", "uncaught", "__main__"}:
            # Application log calls use static templates. Their arguments can
            # contain paths, UIDs, URLs, nested exceptions or graphics drivers.
            event.msg = str(event.msg).partition("%")[0].rstrip(" :=,")
        else:
            # Third-party packages can pass a fully interpolated message.
            event.name = "library"
            event.msg = "External diagnostic"
        return super().format(event)

    def formatException(self, exc_info):
        kind, _, traceback = exc_info
        frames = []
        while traceback is not None:
            code = traceback.tb_frame.f_code
            frames.append(f"{Path(code.co_filename).name}:{traceback.tb_lineno} {code.co_name}")
            traceback = traceback.tb_next
        return " ".join([getattr(kind, "__name__", "Exception"), *frames])


class _PrivateRotatingFileHandler(RotatingFileHandler):
    def _open(self):
        def open_log(path, flags):
            return os.open(path, flags, 0o600)

        stream = open(self.baseFilename, self.mode, encoding=self.encoding,
                      errors=self.errors, opener=open_log)
        if os.name == "posix":
            os.fchmod(stream.fileno(), 0o600)
        return stream


def configure_logging(debug: bool = False) -> Path:
    log_root = Path(
        QStandardPaths.writableLocation(
            QStandardPaths.AppLocalDataLocation
        )
    )
    log_directory = log_root / "logs"
    log_directory.mkdir(parents=True, exist_ok=True)

    log_path = log_directory / "voxplane.log"

    level = logging.DEBUG if debug else logging.INFO

    formatter = _DiagnosticFormatter(
        fmt=(
            "%(asctime)s | %(levelname)-8s | "
            "%(thread)d | %(name)s:%(lineno)d | %(message)s"
        ),
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = _PrivateRotatingFileHandler(
        log_path,
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)

    handlers: list[logging.Handler] = [file_handler]
    # Windows 无控制台 EXE 中 stdout/stderr 可能为空，仍保留文件日志。
    if sys.stdout is not None:
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(level)
        console_handler.setFormatter(formatter)
        handlers.append(console_handler)

    logging.basicConfig(
        level=level,
        handlers=handlers,
        force=True,
    )

    return log_path
