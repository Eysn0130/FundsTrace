"""Concurrent first previews wait their turn instead of being refused as busy."""
import asyncio
import threading
import time

from app.services import imports
from app.services.cases import ServiceError
from test_intake_resilience import csv_bytes, upload


def test_concurrent_previews_both_succeed_in_arrival_order(client, make_case, monkeypatch):
    cid = make_case("SYN concurrent previews")
    parse, entered, release = imports._parse, threading.Event(), threading.Event()

    def held_first(*args, **options):
        if not entered.is_set():
            entered.set()
            assert release.wait(20)
        return parse(*args, **options)

    monkeypatch.setattr(imports, "_parse", held_first)
    finished, responses = [], {}

    def send(name, prefix):
        responses[name] = upload(client, cid, f"{name}.csv", csv_bytes(prefix))
        finished.append(name)

    first = threading.Thread(target=send, args=("first", "F"))
    first.start()
    assert entered.wait(20)
    second = threading.Thread(target=send, args=("second", "S"))
    second.start()
    time.sleep(0.5)
    # The second request waits for the slot; it is neither refused nor started.
    assert finished == [] and "second" not in responses
    release.set()
    first.join(30)
    second.join(30)
    assert finished == ["first", "second"]
    assert [responses[name].status_code for name in finished] == [200, 200], {k: v.text for k, v in responses.items()}
    assert all(responses[name].json()["table_summary"]["accepted"] == 3 for name in finished)


def test_a_waiting_preview_that_disconnects_leaves_the_queue():
    calls = []

    def operation(cancelled, label):
        calls.append(label)
        return label

    async def scenario():
        disconnected = asyncio.Event()

        async def receive():
            await disconnected.wait()
            return {"type": "http.disconnect"}

        assert imports._preview_lock.acquire(blocking=False)
        try:
            waiting = asyncio.create_task(imports._execute_preview(operation, "cancelled", waiting=receive))
            behind = asyncio.create_task(imports._execute_preview(operation, "behind"))
            await asyncio.sleep(0.2)
            assert not waiting.done() and not behind.done()
            disconnected.set()
            try:
                await waiting
            except ServiceError as error:
                assert (error.status, error.code) == (499, "preview_cancelled")
            else:
                raise AssertionError("a disconnected waiting preview must not run")
        finally:
            imports._preview_lock.release()
        assert await asyncio.wait_for(behind, 5) == "behind"

    asyncio.run(scenario())
    assert calls == ["behind"]
    assert imports._preview_lock.acquire(blocking=False)
    imports._preview_lock.release()
