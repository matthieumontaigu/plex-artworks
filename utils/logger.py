import logging
import re
import sys
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

# ANSI escape codes
RESET = "\033[0m"
COLORS = {
    "DEBUG": "\033[36m",  # Cyan
    "INFO": "\033[32m",  # Green
    "WARNING": "\033[33m",  # Yellow (used here as "orange-ish")
    "ERROR": "\033[31m",  # Red
    "CRITICAL": "\033[1;31m",  # Bold red
}

_CREDENTIAL_NAMES = (
    r"api[-_]?key|api_token|access_token|refresh_token|plex_token|token|key|password"
    r"|client_secret|x-api-key|x-plex-token|x-subscription-token|x-goog-api-key"
    r"|(?:proxy-)?authorization|x-amz-signature|x-amz-credential|signature|sig"
)
_CREDENTIAL_FIELD = re.compile(
    rf"(?i)((?<![\w-])(?:{_CREDENTIAL_NAMES})[\"']?[ \t]*[:=][ \t]*)"
    r'(?:"[^"\r\n]*"|\'[^\'\r\n]*\'|(?:Bearer|Basic)[ \t]+[^\s,;&#"\'<>]+|[^\s,;&#"\'<>]+)'
)
_ENCODED_QUERY_CREDENTIAL = re.compile(
    rf"(?i)((?:%3f|%26)(?:{_CREDENTIAL_NAMES})%3d)(?:(?!%26|%23)[^\s&#\"'<>])+"
)
_URL_USERINFO = re.compile(r"(?i)(https?://)[^/\s@?#\"'<>]+@")


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        message = super().format(record)
        message = _CREDENTIAL_FIELD.sub(r"\1[REDACTED]", message)
        message = _ENCODED_QUERY_CREDENTIAL.sub(r"\1[REDACTED]", message)
        return _URL_USERINFO.sub(r"\1[REDACTED]@", message)


def setup_logging(log_path: str | None = None, level: int | str = logging.INFO) -> None:
    logger = logging.getLogger()
    logger.setLevel(level)
    record = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"

    logger.handlers = []

    console_handler = logging.StreamHandler(sys.stderr)
    colored_formatter = ColoredFormatter(record)
    console_handler.setFormatter(colored_formatter)
    logger.addHandler(console_handler)

    if log_path:
        file_path = Path(log_path) / "app.log"
        file_handler = TimedRotatingFileHandler(
            file_path, when="midnight", interval=1, backupCount=7
        )
        file_handler.suffix = "%Y-%m-%d"
        file_handler.namer = lambda name: name + ".log"
        formatter = RedactingFormatter(record)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)


class ColoredFormatter(RedactingFormatter):
    def format(self, record: logging.LogRecord) -> str:
        log_color = COLORS.get(record.levelname, RESET)
        message = super().format(record)
        return f"{log_color}{message}{RESET}"
