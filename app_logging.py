"""Local structured logging for the Duct DX desktop application."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys

MAX_LOG_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 4


class JsonLogFormatter(logging.Formatter):
    """Format one structured JSON object per log record."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp_utc": datetime.fromtimestamp(
                record.created, tz=timezone.utc
            ).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "module": record.module,
            "line": record.lineno,
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        if record.stack_info:
            payload["stack"] = self.formatStack(record.stack_info)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _default_log_directory() -> Path:
    if os.name == "nt":
        root = os.environ.get("LOCALAPPDATA")
        base = Path(root) if root else Path.home() / "AppData" / "Local"
        return base / "HVAC Duct DX" / "logs"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / "HVAC Duct DX"
    root = os.environ.get("XDG_STATE_HOME")
    base = Path(root).expanduser() if root else Path.home() / ".local" / "state"
    return base / "hvac-duct-dx"


def configure_application_logging(
    log_directory: str | os.PathLike[str] | None = None,
) -> Path | None:
    """Configure one rotating JSON log; warn on stderr if storage is unavailable."""
    root_logger = logging.getLogger()
    existing = next(
        (handler for handler in root_logger.handlers
         if getattr(handler, "_hvac_duct_dx_handler", False)),
        None,
    )
    if existing is not None:
        filename = getattr(existing, "baseFilename", None)
        return Path(filename) if filename else None

    directory = Path(log_directory) if log_directory is not None else _default_log_directory()
    path = directory / "hvac-duct-dx.log"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            path,
            maxBytes=MAX_LOG_BYTES,
            backupCount=LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
    except OSError as exc:
        handler = logging.StreamHandler(sys.stderr)
        sys.stderr.write(
            f"HVAC Duct DX file logging unavailable at {path}: {exc}; "
            "structured logs will be written to stderr.\n"
        )
        path = None

    handler.setFormatter(JsonLogFormatter())
    handler._hvac_duct_dx_handler = True
    root_logger.addHandler(handler)
    root_logger.setLevel(logging.INFO)
    return path


__all__ = ["JsonLogFormatter", "configure_application_logging"]
