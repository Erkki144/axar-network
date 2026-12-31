"""Local entry point: ``uvicorn axar_pos.main:app``.

Bind to 127.0.0.1 only; this slice has no authentication.
"""

import logging

from . import private_log
from .api import create_app


def show_log() -> None:
    """F77: uvicorn shows its own loggers only, so ours (one line per request, prices taken over from the
    centre, ...) went nowhere below WARNING. An operator's own logging setup is left as it is, and
    uvicorn's ``--log-level`` holds for ours too."""
    log = logging.getLogger("axar")
    if log.level == logging.NOTSET:
        log.setLevel(logging.getLogger("uvicorn.error").getEffectiveLevel())
    if not log.hasHandlers():
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        log.addHandler(handler)


private_log.install()
show_log()
app = create_app()
