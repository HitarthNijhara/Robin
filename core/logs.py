"""Robin's log file: in the user's data folder (logs/robin.log, permissions 600), secrets redacted."""

import logging
import os
from logging.handlers import RotatingFileHandler

from core import paths
from core.security.redact import redact

_configured = False


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = None
        if record.exc_info:
            # Render the traceback now and redact it, so secret values never hit the file.
            record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        return True


def setup_logging() -> logging.Logger:
    global _configured
    logger = logging.getLogger("robin")
    if _configured:
        return logger
    log_file = paths.logs_dir() / "robin.log"
    handler = RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(RedactingFilter())
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if log_file.exists():
        os.chmod(log_file, 0o600)
    _configured = True
    return logger


def get_logger(name: str = "robin") -> logging.Logger:
    logger = logging.getLogger(name if name.startswith("robin") else f"robin.{name}")
    logger.addFilter(RedactingFilter())
    return logger
