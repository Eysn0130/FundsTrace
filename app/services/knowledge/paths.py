"""Knowledge-base locations under the FundsTrace data folder, and the per-workspace owner lock."""
import os
from pathlib import Path
import re

from ... import paths as app_paths

# The on-disk layout of current.json and the editions it names. Trial data has no
# "format" field and is format 1. An older program must not reinterpret newer data.
FORMAT = 1
# Same form as the v1 CaseId path parameter: the decimal cases.id.
_CASE_ID = re.compile(r"[1-9][0-9]{0,18}")


def knowledge_root():
    return app_paths.DATA_DIR / "knowledge"


def general_root():
    return knowledge_root() / "general"


def case_root(case_id):
    key = str(case_id) if type(case_id) is int else case_id
    if not isinstance(key, str) or not _CASE_ID.fullmatch(key):
        raise ValueError("Invalid case")
    return knowledge_root() / "cases" / key


def check_workspace(root):
    """Accept only the general library or one case library, never a link or another folder."""
    root = Path(root)
    if (root.is_symlink() or root.resolve() != root
            or root != general_root() and (root.parent != knowledge_root() / "cases"
                                           or not _CASE_ID.fullmatch(root.name))):
        raise ValueError("Isolated working directory required")
    return root


def own(root):
    """Keep the returned handle alive for the entire desktop or command lifetime."""
    lock = (root / ".owner").open("a+b")
    lock.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        raise RuntimeError("A different operation already owns this lab workspace") from None
    return lock


def web_assets():
    """The offline reader's compiled and vendored files, shipped with the application."""
    return app_paths.BUNDLE_DIR / "static" / "knowledge"


def node_command():
    """The Node executable and the Markdown link-mask helper, for code-aware link parsing."""
    node = os.environ.get("FUNDS_TRACE_NODE")
    if not node or not Path(node).is_absolute() or not Path(node).is_file():
        raise RuntimeError("FUNDS_TRACE_NODE must name the Node executable by absolute path")
    # Prefer a self-contained helper shipped with the web assets; the package copy
    # resolves @lezer/markdown from an adjacent node_modules.
    script = next((p for p in (web_assets() / "link-mask.mjs", Path(__file__).with_name("link-mask.mjs"))
                   if p.is_file()), None)
    if script is None:
        raise RuntimeError("Markdown link helper is missing")
    return [node, str(script)]
