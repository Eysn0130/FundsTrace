"""Reconcile only a desktop worker's own uncommitted copy, under the workspace owner lock."""
import os
from pathlib import Path
import re
import stat

from app import originals

from . import paths as workspace
from .engine import read, write
from .library import state


def paths(root, operation):
    workspace.check_workspace(root)
    if not isinstance(operation, str) or not re.fullmatch("[a-f0-9]{32}", operation):
        raise ValueError("Invalid operation")
    return root / (".preparing-" + operation + ".json"), root / ("edition-" + operation[:12])


def reserve(root, operation, base):
    receipt, folder = paths(root, operation)
    folder.mkdir()  # never adopt a pre-existing directory
    claim = {"workspace": root.name, "operation": operation, "head": folder.name,
             "previous": base["head"], "sequence": base["sequence"]}
    write(folder / ".preparing.json", claim)
    write(receipt, claim)
    return folder


def plain(path):
    # Reject Windows junctions, mount points, symlinks and substituted ancestors.
    info = path.lstat()
    return (not stat.S_ISLNK(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and path.resolve(strict=True) == path)


def finish(root, operation):
    """Caller owns root and has observed the worker exit. Never prune a historical snapshot."""
    receipt, folder = paths(root, operation)
    if not receipt.exists():
        return "absent"
    marker = folder / ".preparing.json"
    if not all(plain(f) for f in (receipt, folder, marker)):
        return "retained"
    base = read(receipt)
    if (base != read(marker) or base.get("workspace") != root.name or base.get("operation") != operation
            or base.get("head") != folder.name):
        return "retained"
    current = state(root)
    for branch in [current, *current.get("branches", [])]:
        if folder.name in branch["lineage"] or folder.name in branch.get("undone", []):
            receipt.unlink()
            marker.unlink()
            return "published"
    if current["head"] != base["previous"] or current["sequence"] != base["sequence"]:
        return "retained"
    # Refuse unexpected reparse points instead of following them during reclamation.
    def fail(error):
        raise error
    for path, dirs, names in os.walk(folder, onerror=fail):
        for name in dirs + names:
            if not plain(Path(path) / name):
                return "retained"
    if state(root) != current or not plain(folder) or read(marker) != base or read(receipt) != base:
        return "retained"
    originals.remove_tree(folder)
    receipt.unlink()
    return "discarded"


def reconcile(root, operation=None):
    # No scan of edition directories grants removal rights. Only matching claims are eligible.
    if operation:
        tokens = [operation]
    else:
        tokens = [m[1] for item in root.glob(".preparing-*.json")
                  if (m := re.fullmatch(r"\.preparing-([0-9a-f]{32})\.json", item.name))]
    counts = {"discarded": 0, "retained": 0}
    for token in tokens:
        try:
            result = finish(root, token)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            result = "retained"  # an unreadable claim must not hide a committed version
        if result in counts:
            counts[result] += 1
    return counts
