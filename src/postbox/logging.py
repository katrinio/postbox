"""JSON logs of the server and of the migrations. The format and its limits: docs/logging.md in hub-kit."""

import os
from typing import TextIO

from hub_kit import logs


def configure_logging(stream: TextIO | None = None) -> None:
    # safe_error: the text of an exception may quote names, notes and addresses of users.
    logs.setup("postbox", os.getenv("POSTBOX_VERSION", ""), error_text=logs.safe_error, stream=stream)
