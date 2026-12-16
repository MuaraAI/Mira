"""Konfigurasi logging global aplikasi.

Tanpa modul ini tidak ada handler yang terpasang di root logger, jadi semua
logger `app.*` (elearning, studentv2, notifier, dst.) membuang pesannya
diam-diam: baris `logger.info(...)` tidak pernah sampai ke stderr pm2.
Output outcome submit kuesioner yang dipasang di elearning/studentv2
karena itu tidak terlihat di log produksi sama sekali.

Handler tunggal ke stderr dengan format yang sudah dipakai baris log yang
terbaca di pm2 (`[YYYY-MM-DD HH:MM:SS] LEVEL ...`), dipasang idempoten di
root logger dari import `app.main` supaya berlaku untuk kedua worker
uvicorn dan semua modul yang di-import setelahnya.
"""
import logging
import sys

_LOG_FORMAT = "[%(asctime)s] %(levelname)s %(name)s: %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def configure_logging(level: str = "INFO") -> logging.Handler:
    """Pasang satu handler stderr di root logger. Idempoten; level tak valid -> INFO."""
    root = logging.getLogger()
    for handler in root.handlers:
        if getattr(handler, "_mira_app_handler", False):
            return handler
    numeric = logging.getLevelNamesMapping().get(str(level).upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stderr)
    handler.setLevel(numeric)
    handler.setFormatter(logging.Formatter(_LOG_FORMAT, datefmt=_DATE_FORMAT))
    handler._mira_app_handler = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    root.setLevel(numeric)
    return handler
