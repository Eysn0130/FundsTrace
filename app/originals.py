"""Imported originals are kept read-only on disk.

The registered SHA-256 decides whether an original is still the imported one; the read-only mark only keeps a program
from changing it by mistake. Windows refuses to delete or replace a file with that mark, so the app takes it off just
before it does so itself.
"""
import os
import shutil
import stat


def keep(path):
    """Mark a finished original. A disk that knows no such mark is left as it is."""
    try:
        os.chmod(path, stat.S_IRUSR)
    except OSError:
        pass


def release(path):
    """Before the app itself deletes or replaces an original. A link or a missing file is left to the caller."""
    try:
        if stat.S_ISREG(os.lstat(path).st_mode):
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def remove_tree(folder):
    """Delete a folder that may hold originals."""
    def again(function, path, error):
        if function not in (os.unlink, os.remove) or not isinstance(error[1], PermissionError):
            raise error[1]
        release(path)
        function(path)
    shutil.rmtree(folder, onerror=again)
