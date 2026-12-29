"""Only ledger account tokens issued in the synthetic contract can identify parties."""
import re

from app import counterparty


def known(token):
    return counterparty.given(token) and re.fullmatch(r"SYN-[A-Z](?:-[0-9]{4})?", token) is not None
