"""Change a kept original as something outside the app could: it is read-only on disk."""
from app import originals


def overwrite(original, data):
    originals.release(original)
    original.write_bytes(data)
