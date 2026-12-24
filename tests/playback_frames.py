"""A playback frame beside the same moment read from the database: every figure must be equal.

``/time`` with ``until`` and ``/api/graph/view`` read a moment on their own, one query after another; ``/frame``
counts it from the window its playback has read. ``read`` and ``view`` return the former after the comparison.
"""
FIGURES = {"account", "name_leaf", "source_ledger", "currency_totals", "terminal_subtotals"} | {
    way + field for way in ("in_", "out_") for field in ("cnt", "amt", "totals", "funds", "observation_count")}


def _shown(value, *, whole):
    """What a frame states. An account's name and cards are the window's, and so is the number a relation shows for it."""
    skipped = {"flows", "timeline"} if whole else {
        key for key in value if key not in ("nodes", "edges", "funds", "transaction_count", "undrawn", "tracked_ids", "ledger_summary",
                                            "source_ledger", "analysis_revision", "membership_digest")}
    return {**{key: item for key, item in value.items() if key not in skipped},
            **({"tracked_ids": sorted(value["tracked_ids"])} if "tracked_ids" in value else {}),
            "nodes": {node["account"]: {key: item for key, item in node.items() if key in FIGURES} for node in value["nodes"]},
            "edges": {(edge["source"], edge["target"]): {key: item for key, item in edge.items() if not key.endswith("_display_account")}
                      for edge in value["edges"]}}


def _same(client, path, body):
    read, frame = (client.post(url, json=body) for url in (path, "/api/canvas/investigation/frame"))
    assert read.status_code == frame.status_code, (body, read.text, frame.text)
    if read.status_code == 200:
        whole = path.endswith("/time")
        there, here = (_shown(value.json(), whole=whole) for value in (read, frame))
        for part in ("nodes", "edges"):
            assert there[part].keys() == here[part].keys(), (part, body)
            for key, item in there[part].items():
                assert item == here[part][key], (key, body)
        assert there == here, body
    else:
        assert read.json() == frame.json(), body
    return read


def read(client, body):
    """The time window's own reading; a frame of it is also counted from its playback."""
    path = "/api/canvas/investigation/time"
    return _same(client, path, body) if body.get("until") else client.post(path, json=body)


def view(client, body):
    """The part of a frame a filter leaves, as the filtered canvas reads it."""
    return _same(client, "/api/graph/view", {**body, "scope": "visible"})
