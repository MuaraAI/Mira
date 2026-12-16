"""Logging global: handler root harus memasang semua logger app.* ke stderr.

Sebelum fix ini tidak ada basicConfig/dictConfig di app/, jadi logger
`app.elearning`/`app.studentv2` tidak punya handler dan pesan outcome
submit kuesioner hilang diam-diam (tidak ada di file log pm2).
"""
import logging

from app.logging_config import configure_logging


def _app_handlers(root):
    return [h for h in root.handlers if getattr(h, "_mira_app_handler", False)]


def test_configure_logging_installs_single_stderr_handler():
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        configure_logging("INFO")
        handlers = _app_handlers(root)
        assert len(handlers) == 1
        assert handlers[0].level == logging.INFO
        # Idempoten: panggilan kedua tidak menambah handler kedua.
        configure_logging("INFO")
        assert len(_app_handlers(root)) == 1
    finally:
        root.handlers = before


def test_configure_logging_propagates_app_loggers(caplog):
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        configure_logging("DEBUG")
        logger = logging.getLogger("app.elearning")
        assert logger.isEnabledFor(logging.INFO)
        logger.info("submit_questionnaire ok course=Probe")
        assert "submit_questionnaire ok course=Probe" in caplog.text
    finally:
        root.handlers = before


def test_configure_logging_invalid_level_falls_back_to_info():
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        configure_logging("tidak-valid")
        handlers = _app_handlers(root)
        assert handlers and handlers[0].level == logging.INFO
    finally:
        root.handlers = before


def test_main_import_configures_logging():
    import app.main  # noqa: F401

    root = logging.getLogger()
    assert _app_handlers(root), "import app.main harus memasang handler logging global"
