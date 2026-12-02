"""Small logging helper: one consistent, grep-friendly key=value format."""

from __future__ import annotations

import logging
import os

_CONFIGURED = False


def get_logger(name: str) -> logging.Logger:
    global _CONFIGURED
    if not _CONFIGURED:
        logging.basicConfig(
            level=os.environ.get("PINSTRIPE_LOG_LEVEL", "INFO").upper(),
            format="%(asctime)s level=%(levelname)s logger=%(name)s %(message)s",
        )
        _CONFIGURED = True
    return logging.getLogger(name)


def kv(**fields: object) -> str:
    """Render keyword arguments as ``key=value`` pairs for log lines."""
    return " ".join(f"{k}={v}" for k, v in fields.items())
