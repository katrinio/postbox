import logging


class _RedactAuthQuery(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Uvicorn access records contain the HTTP method and request target as arguments.
        args = record.args
        if isinstance(args, tuple) and len(args) == 5:
            target = str(args[2])
            path, _, _ = target.partition("?")
            if path.startswith("/auth/"):
                record.args = (*args[:2], path, *args[3:])
        return True


def configure_logging(level: str) -> None:
    """Configure concise process logs for local runs and a future VPS."""
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, _RedactAuthQuery) for item in logger.filters):
        logger.addFilter(_RedactAuthQuery())
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
