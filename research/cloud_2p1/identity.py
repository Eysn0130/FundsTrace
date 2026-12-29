"""Only ledger account tokens issued in the synthetic contract can identify parties."""
from datetime import datetime, time
import re

from app import counterparty


def known(token):
    return (type(token) is str and counterparty.given(token)
            and re.fullmatch(r"SYN-[A-Z](?:-(?!0000)[0-9]{4})?", token) is not None)


def precise_clock(raw):
    """Strict local time for this template. Midnight could be a date placeholder."""
    if type(raw) is not str or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", raw):
        return None
    try:
        stamp = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return stamp if stamp.time() != time.min else None
