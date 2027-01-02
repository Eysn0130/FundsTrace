"""Opening a case never waits for another case's import, which holds the database's writer for minutes.

On a user's machine every opening took over a minute while a large file was imported: the entry script of the
knowledge base, which the page cannot finish without, waited for a bind that waited for the writer.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import io
import os
import threading
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app import case_packages, main
from app import paths as app_paths
from app.api import v1
from app.services import knowledge as knowledge_package
from app.services.cases import ServiceError
from app.services.decisions.knowledge_review import ReviewLibrary
from app.services.knowledge import desktop, routes
from app.services.knowledge.service import KnowledgeService
from test_knowledge_service import Models, P, bind, open_page

WAIT = 20
# What the workbench asks for until a case is open, with the drawn canvas of a case.
OPENING = ["/", "/api/cases", "/api/v1/cases/{case}/imports?limit=200", "/api/v1/cases/{case}/reread",
           "/api/stats?case_id={case}", "/api/v1/cases/{case}/imports", "/api/canvases?case_id={case}",
           "/api/v1/cases/{case}/imports/selections", "/api/canvases/{canvas}?case_id={case}",
           "/api/graph?case_id={case}&canvas_id={canvas}",
           "/api/flows?case_id={case}&page=1&size=50&granularity=events&canvas_id={canvas}",
           "/api/account-photos/img?case_id={case}&account=SYN-A", "/api/account-photos/orig?case_id={case}&account=SYN-A"]


@contextmanager
def held(lock):
    """Another thread keeps the lock throughout the block."""
    ready, done = threading.Event(), threading.Event()

    def hold():
        with lock:
            ready.set()
            done.wait(WAIT * 3)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert ready.wait(WAIT)
        yield
    finally:
        done.set()
        thread.join()


@contextmanager
def aside(*calls):
    """Run each call in a thread of its own; what still waits when the block ends is let go by the caller."""
    pool = ThreadPoolExecutor(len(calls))
    try:
        yield [pool.submit(call) for call in calls]
    finally:
        pool.shutdown(wait=False)


def _picture(color="red"):
    out = io.BytesIO()
    Image.new("RGB", (40, 40), color).save(out, "PNG")
    return out.getvalue()


def _set_photo(client, case, color="red", account="SYN-A"):
    return client.post("/api/account-photos/set", data={"case_id": case, "account": account},
                       files={"file": ("a.png", _picture(color))})


@pytest.fixture
def pages(tmp_path, monkeypatch, database):
    """The knowledge service of the product, with its own reading of the cases."""
    bundle = tmp_path / "bundle"
    (bundle / "static" / "knowledge").mkdir(parents=True)
    (bundle / "static" / "knowledge" / "rail.js").write_text('window.FTKB="__FTKB_WINDOW__";', "utf8")
    monkeypatch.setattr(app_paths, "DATA_DIR", (tmp_path / "data").resolve())
    monkeypatch.setattr(app_paths, "BUNDLE_DIR", bundle)
    monkeypatch.setattr(knowledge_package, "ENTRY_OPEN", True)
    service = KnowledgeService(tmp_path / "engine", Models(), desktop._case)
    app = FastAPI()
    routes.mount_entry(app)
    monkeypatch.setattr(service, "engine_installed", lambda: True)
    routes.attach(app, service)
    app.state.knowledge = service
    client = TestClient(app)
    client.service = service
    yield client
    service.close()


@pytest.mark.parametrize("create", ["/api/cases", "/api/v1/cases"])
@pytest.mark.parametrize("path", OPENING)
def test_no_request_of_the_first_opening_waits_for_the_writer(client, database, path, create):
    case = client.post(create, json={"name": "合成案件"}).json()["id"]
    canvas = client.post("/api/canvases/save", json={"case_id": case, "name": "合成画布", "snapshot": {}}).json()["canvas_id"]
    assert _set_photo(client, case).status_code == 200
    url = path.format(case=case, canvas=canvas)
    with held(database._lock), aside(lambda: client.get(url)) as [answer]:
        assert answer.result(WAIT).status_code == 200


def test_a_photo_is_drawn_from_what_is_stored_and_kept_only_beside_its_original(client, database):
    case = client.post("/api/cases", json={"name": "合成案件"}).json()["id"]
    url = f"/api/account-photos/img?case_id={case}&account=SYN-A"
    folder = database.DATA_DIR / "photos" / f"c{case}"
    kept = lambda: sorted(path.name for path in folder.iterdir() if ".orig." not in path.name)  # noqa: E731
    assert _set_photo(client, case).status_code == 200
    with held(database._lock):
        red = client.get(url).content
        assert not kept()  # another thread owns the folder
    assert client.get(url).content == red and len(kept()) == 1
    assert client.get(url).content == red
    assert _set_photo(client, case, "blue").status_code == 200
    assert client.get(url).content != red and len(kept()) == 1
    for path in folder.iterdir():
        path.unlink()
    assert client.get(url).status_code == 404


def _photos(client, database):
    """A case with three photos: its number, and every original's bytes by name."""
    case = client.post("/api/cases", json={"name": "合成案件"}).json()["id"]
    for account, color in (("SYN-A", "red"), ("SYN-B", "green"), ("SYN-C", "blue")):
        assert _set_photo(client, case, color, account).status_code == 200
    folder = database.DATA_DIR / "photos" / f"c{case}"
    return case, lambda: {path.name: path.read_bytes() for path in folder.iterdir() if ".orig." in path.name}


@pytest.mark.parametrize("change", ["set", "clear", "delete"])
def test_a_photo_change_waits_until_no_photo_is_being_read(client, database, change):
    """Windows neither removes nor replaces a file that is being read."""
    case, originals = _photos(client, database)
    before = originals()
    act = {"set": lambda: _set_photo(client, case, "white"),
           "clear": lambda: client.post("/api/account-photos/clear", json={"case_id": case, "account": "SYN-A"}),
           "delete": lambda: client.delete(f"/api/cases/{case}")}[change]
    with held(case_packages.photo_files), aside(act) as [changed]:
        time.sleep(.3)
        assert originals() == before and not changed.done()
    assert changed.result(WAIT).status_code == 200


def test_photos_are_shown_while_a_change_of_them_waits_for_the_writer(client, database):
    case, _ = _photos(client, database)
    with (held(database._lock),
          aside(lambda: _set_photo(client, case, "white"), lambda: client.delete(f"/api/cases/{case}")) as changes):
        time.sleep(.3)
        with aside(lambda: client.get(f"/api/account-photos/img?case_id={case}&account=SYN-B")) as [image]:
            assert image.result(WAIT).status_code == 200
        assert not any(change.done() for change in changes)
    assert {change.result(WAIT).status_code for change in changes} <= {200, 404}  # in either order


def test_a_photo_that_cannot_be_removed_costs_no_other_photo(client, database, monkeypatch):
    case, originals = _photos(client, database)
    before, unlink = originals(), os.unlink
    kept = sorted(before)[1]

    def refused(path, *args, **options):
        if os.path.basename(path) == kept:
            raise PermissionError(13, "in use", str(path))
        return unlink(path, *args, **options)

    with monkeypatch.context() as patch:
        patch.setattr(os, "unlink", refused)
        patch.setattr(main, "_metadata_subject_keys", lambda *_: ["SYN-A", "SYN-B", "SYN-C"])
        with pytest.raises(PermissionError):
            client.post("/api/account-photos/clear", json={"case_id": case, "account": "SYN-A"})
    assert originals() == before
    assert len(database.q("select account from account_photos where case_id=?", [case])) == 3


def test_a_photo_that_was_taken_back_is_never_shown(client, database, monkeypatch):
    case, _ = _photos(client, database)
    url = f"/api/account-photos/img?case_id={case}&account=SYN-A"
    written, go_on, execute = threading.Event(), threading.Event(), database.x

    def failing(sql, *args):
        if sql.startswith("insert or replace into account_photos"):
            written.set()
            assert go_on.wait(WAIT)
            raise RuntimeError("synthetic failure")
        return execute(sql, *args)

    monkeypatch.setattr(database, "x", failing)
    with aside(lambda: _set_photo(client, case, "white")) as [change]:
        assert written.wait(WAIT)
        with aside(lambda: client.get(url)) as [image]:
            time.sleep(.3)
            go_on.set()
            with pytest.raises(RuntimeError):
                change.result(WAIT)
            shown = Image.open(io.BytesIO(image.result(WAIT).content))
    assert shown.convert("RGB").getpixel((72, 72)) == (255, 0, 0)
    assert client.get(url).content == image.result().content


@pytest.mark.parametrize("send", [
    lambda client, case: _set_photo(client, case),
    lambda client, case: client.post("/api/account-ids/import", data={"case_id": case},
                                     files={"file": ("ids.csv", "账号,身份证号\nSYN-A,110101199001011234\n".encode())}),
], ids=["photo", "identities"])
def test_an_upload_waiting_for_the_writer_stops_no_other_request(client, database, send):
    case = client.post("/api/cases", json={"name": "合成案件"}).json()["id"]
    with held(database._lock), aside(lambda: send(client, case)) as [upload]:
        time.sleep(.3)
        with aside(lambda: client.get("/api/cases")) as [other]:
            assert other.result(WAIT).status_code == 200
        assert not upload.done()
    assert upload.result(WAIT).status_code == 200


def test_asking_about_the_columns_of_a_preview_never_runs_on_the_event_loop(client, monkeypatch):
    case = client.post("/api/cases", json={"name": "合成案件"}).json()["id"]
    asked = []

    def ask(request, value):
        with pytest.raises(RuntimeError):
            asyncio.get_running_loop()
        asked.append(value["import_id"])
        return value

    monkeypatch.setattr(v1, "_ask_columns", ask)
    text = "交易时间,付款账号,收款账号,交易金额,本方账号\n2026-01-01 10:00:00,SYN-A,SYN-B,1.00,SYN-A\n".encode()
    single = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": ("a.csv", text)})
    folder = client.post(f"/api/v1/cases/{case}/imports/directory/preview", files=[("files", ("a/a.csv", text))])
    assert (single.status_code, folder.status_code) == (200, 200)
    assert asked == [single.json()["import_id"], folder.json()["import_id"]]


def test_a_corrected_column_asks_again_off_the_event_loop(client, monkeypatch):
    async def corrected(*_):
        return {"committed": False, "preview": {}}

    def ask(request, value):
        with pytest.raises(RuntimeError):
            asyncio.get_running_loop()
        raise ServiceError(409, "synthetic_asked", "已询问")

    monkeypatch.setattr(v1.imports, "_execute_preview", corrected)
    monkeypatch.setattr(v1, "_ask_columns", ask)
    case = client.post("/api/cases", json={"name": "合成案件"}).json()["id"]
    answer = client.post(f"/api/v1/cases/{case}/imports/{'a' * 32}/column-decisions/apply",
                         json={"manual_review": True, "preview_only": True, "ready_revision": "a" * 32})
    assert (answer.status_code, answer.json().get("error", {}).get("code")) == (409, "synthetic_asked"), answer.text


def test_the_knowledge_base_binds_and_answers_while_the_writer_is_held(pages, database, make_case):
    first, second = str(make_case("合成一")), str(make_case("合成二"))
    window = open_page(pages)
    with held(database._lock):
        with aside(lambda: bind(pages, window, first), lambda: open_page(pages)) as [bound, script]:
            assert script.result(WAIT) and bound.result(WAIT).json()["allowed"]
        with aside(lambda: bind(pages, window, second, request=2)) as [bound]:
            assert bound.result(WAIT).json()["allowed"]


def test_the_entry_script_waits_for_no_request_of_the_knowledge_base(pages):
    with held(pages.service.lock), aside(lambda: open_page(pages)) as [script]:
        assert script.result(WAIT)


def test_a_token_retired_during_its_bind_is_not_kept(pages, database, make_case, monkeypatch):
    case, window = str(make_case("合成案件")), open_page(pages)
    lookup = pages.service.lookup

    def meanwhile(case_id):
        for _ in range(40):
            pages.service.open_page()
        return lookup(case_id)

    monkeypatch.setattr(pages.service, "lookup", meanwhile)
    assert bind(pages, window, case).status_code == 200
    assert len(pages.service.issued) == 32 and window not in pages.service.issued
    assert bind(pages, window, case, request=2).status_code == 409


def test_a_case_is_read_as_the_asking_thread_sees_it(database, make_case):
    case = make_case("合成案件")
    committed = desktop._case(str(case))
    assert committed[0] == case
    with database.read_snapshot():
        assert desktop._case(str(case)) == committed
    with database.transaction():
        database.x("delete from cases where id=?", [case])
        assert desktop._case(str(case)) is None
        with aside(lambda: desktop._case(str(case))) as [other]:
            assert other.result(WAIT) == committed
    assert desktop._case(str(case)) is None


def test_an_adoption_waits_for_either_lock_without_holding_the_other(database):
    library, entered = threading.RLock(), threading.Event()
    review = ReviewLibrary()
    review.grant = type("Grant", (), {"publication_lock": library})

    def adopt():
        with review.lock():
            assert database._lock._is_owned() and library._is_owned()
            entered.set()

    def free(lock):
        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline:
            if lock.acquire(timeout=.1):
                lock.release()
                return True
        return False

    for one, other in ((database._lock, library), (library, database._lock)):
        entered.clear()
        with held(one), aside(adopt) as [adopted]:
            time.sleep(.1)
            assert free(other) and not entered.is_set()
        adopted.result(WAIT)
        assert entered.is_set()


def test_an_adoption_gives_the_writer_back_when_a_page_took_the_library_first(database):
    """A page may take the library between the adoption's wait and its try."""
    library, tries = threading.RLock(), []

    class Contested:
        def __enter__(self):
            return library.__enter__()

        def __exit__(self, *exc):
            return library.__exit__(*exc)

        def acquire(self, blocking):
            tries.append(database._lock._is_owned())
            return len(tries) > 1 and library.acquire(blocking=blocking)

        def release(self):
            library.release()

    review = ReviewLibrary()
    review.grant = type("Grant", (), {"publication_lock": Contested()})
    with review.lock():
        assert tries == [True, True]
    assert not database._lock._is_owned() and not library._is_owned()
