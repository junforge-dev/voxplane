"""Ordinary and diagnostic logs should be useful without copying patient data."""
import io
import logging
import os
from types import SimpleNamespace

import pytest

from voxplane.infrastructure import logging_config


@pytest.mark.parametrize("debug", [False, True])
def test_console_and_rotating_files_omit_paths_identifiers_and_raw_exceptions(tmp_path, monkeypatch, debug):
    destination = tmp_path / "SYNTHETIC_OWNER"
    console = io.StringIO()
    monkeypatch.setattr(logging_config.sys, "stdout", console)
    monkeypatch.setattr(logging_config, "QStandardPaths", SimpleNamespace(
        AppLocalDataLocation=0, writableLocation=lambda _: str(destination)))
    installed = {}
    monkeypatch.setattr(logging, "basicConfig", lambda **options: installed.update(options))
    path = logging_config.configure_logging(debug=debug)
    file_handler, stdout = installed["handlers"]
    try:
        logger, external = logging.Logger("voxplane.viewer"), logging.Logger("pydicom")
        logger.handlers = external.handlers = [file_handler, stdout]
        logger.info("Opening series %s", "2.25.98989898")
        try:
            raise FileNotFoundError(str(destination / "patient_name.dcm"))
        except FileNotFoundError:
            logger.exception("Loading image failed", stack_info=True)
        external.warning("Error reading data for SYNTHETIC_OWNER")
        file_handler.doRollover()
        logger.error("Could not open %s", destination)
        for handler in logger.handlers:
            handler.flush()
        previous = path.with_suffix(".log.1")
        for output in (console.getvalue(), previous.read_text() + path.read_text()):
            assert "SYNTHETIC_OWNER" not in output and "2.25.98989898" not in output
            assert "patient_name.dcm" not in output and str(tmp_path) not in output
            assert "Loading image failed" in output and "FileNotFoundError" in output
            assert "test_logging_privacy.py" in output
        if os.name == "posix":
            assert all(p.stat().st_mode & 0o077 == 0 for p in (path, previous))
    finally:
        file_handler.close()
        stdout.close()
