"""What the knowledge base needs from the local models, and how a worker reaches them.

The service decides which models a task may use; the worker runs the relay that
the engine and the Harness talk to. The worker is a separate process, so the
service hands it a JSON-able upstream description (`upstream_spec`) and the
worker turns it back into a callable with `open_upstream`.
"""
from http.client import HTTPConnection, HTTPException, IncompleteRead
import json
from typing import Mapping, Protocol

LOOP = "127.0.0.1"
# Per-role request overrides, applied by the relay after it sets the model id.
# These are the trial's verified values. "max_tokens" is a cap: a request asking
# for less keeps its own value, one asking for nothing gets the cap.
TRIAL_PARAMS = {
    "wiki": {"chat_template_kwargs": {"enable_thinking": False}, "max_tokens": 2048,
             "temperature": 0, "seed": 20261122},
    "dsh": {"chat_template_kwargs": {"enable_thinking": False}, "max_tokens": 2048,
            "temperature": 0, "seed": 20261122},
}
PRIORITIES = ("foreground", "batch")


class Yield(Exception):
    """The upstream refused or cut a request in favour of higher-priority work. Send it again later."""

    def __init__(self, retry_after=2.0, failed=False, busy=False):
        super().__init__("upstream yielded")
        self.retry_after = max(0.1, float(retry_after))
        # The model process ended on its own (no higher tier took it): counted, and the task fails after a few.
        self.failed = failed
        # Other work has the model. That says nothing about this task, however long it lasts.
        self.busy = busy


class KnowledgeModels(Protocol):
    """The host's view of the local models for the knowledge base."""

    # The embedding model's id, or None when the libraries are keyword-only.
    embedding_model_id: str | None
    # Optional per-role overrides in the form of TRIAL_PARAMS; None keeps the trial's values.
    params: Mapping | None

    def available(self) -> str | None:
        """None when generation can run now, otherwise a short reason. Starts nothing."""

    def engine_reason(self) -> str | None:
        """None when the engine folder passed its check, else "engine_checking" or "engine_unavailable"."""

    def batch_ready(self) -> bool:
        """True when long Wiki extraction can use the local model at the batch tier (after chat and the review)."""

    def chat_models(self) -> Mapping[str, str]:
        """The user's choices (0.2.1: only "9b") mapped to model ids, preferred first. Only installed models."""

    def upstream_spec(self, priority: str, embedding_only: bool = False) -> dict:
        """A JSON-able description `open_upstream` turns into a callable inside the worker. `embedding_only`:
        indexing alone, which needs only the embedding model."""


def fixed_params(table=None):
    """The relay's per-role params hook: `hook(role, body)` updates a request body in place."""
    table = TRIAL_PARAMS if table is None else table

    def hook(role, body):
        for key, value in (table.get(role) or {}).items():
            if key == "max_tokens":
                requested = body.pop("max_completion_tokens", body.get("max_tokens")) or value
                body["max_tokens"] = min(requested, value)
            else:
                body[key] = value
    return hook


class _Response:
    """An http.client response whose truncation counts as a cut (Yield) for batch work."""

    def __init__(self, connection, response, priority):
        self._connection, self._response, self._priority = connection, response, priority
        self.status = response.status

    def getheader(self, name, default=None):
        return self._response.getheader(name, default)

    def _cut(self):
        if self._priority == "batch":
            raise Yield()
        raise

    def read(self):
        try:
            return self._response.read()
        except (IncompleteRead, OSError, HTTPException):
            self._cut()

    def __iter__(self):
        if self._priority == "batch":
            # Line iteration ends quietly at a stream cut between chunks; read() raises for it. Batch answers are
            # collected whole before the engine sees them anyway (relay), so nothing is lost by reading at once.
            yield from self.read().splitlines(keepends=True)
            return
        try:
            yield from self._response
        except (IncompleteRead, OSError, HTTPException):
            self._cut()

    def close(self):
        self._connection.close()


def open_upstream(spec, priority):
    """`upstream(role, path, body) -> response` for the description a `KnowledgeModels` handed out.

    Only {"kind": "loopback", "port", "key"} exists: an OpenAI-compatible forwarder on
    127.0.0.1 that the host runs, which answers 429 or 503 with Retry-After when it
    gives the model to other work.
    """
    if priority not in PRIORITIES:
        raise ValueError("Unknown priority")
    if not isinstance(spec, dict) or spec.get("kind") != "loopback" or type(spec.get("port")) is not int:
        raise ValueError("Unknown model upstream")
    port, key = spec["port"], spec["key"]

    # The host hands out one forwarder per tier (questions "foreground", indexing and Wiki "batch"); the header
    # only labels the request.
    def upstream(role, path, body):
        connection = HTTPConnection(LOOP, port, timeout=21600)
        try:
            connection.request("POST", path, json.dumps(body, ensure_ascii=False).encode(),
                               {"Content-Type": "application/json", "Authorization": "Bearer " + key,
                                "X-FundsTrace-Priority": priority})
            response = connection.getresponse()
            if response.status in (429, 503):
                retry = response.getheader("Retry-After", "2")
                response.read()
                connection.close()
                raise Yield(float(retry) if retry.isdigit() else 2.0, busy=response.status == 429)
            if response.status == 502 and priority == "batch":
                # The host's batch forwarder: the model process ended under this request with no higher tier
                # taking it (a crash, not a cut).
                try:
                    failed = json.loads(response.read() or b"{}").get("error", {}).get("type") == "model_failed"
                except ValueError:
                    failed = False
                connection.close()
                if failed:
                    raise Yield(2.0, failed=True)
                raise HTTPException("upstream 502")
        except (OSError, HTTPException):
            connection.close()
            raise
        return _Response(connection, response, priority)
    return upstream
