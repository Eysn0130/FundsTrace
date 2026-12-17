"""Knowledge workspaces: location, owner lock, format, staging recovery and revision pointer."""
import secrets
from types import SimpleNamespace

import pytest

from app import paths as app_paths
from app.services.knowledge import engine, library, paths, staging


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    folder = (tmp_path / "data").resolve()
    monkeypatch.setattr(app_paths, "DATA_DIR", folder)
    return folder


def test_workspaces_live_under_the_data_folder(data_dir):
    assert paths.general_root() == data_dir / "knowledge" / "general"
    assert paths.case_root("12") == data_dir / "knowledge" / "cases" / "12"
    assert paths.case_root(7) == data_dir / "knowledge" / "cases" / "7"
    assert paths.check_workspace(paths.general_root()) == paths.general_root()
    assert paths.check_workspace(paths.case_root("3")) == paths.case_root("3")


@pytest.mark.parametrize("value", ["0", "01", "-1", "1/2", "..", "abc", "", "1" * 20, 0, -3, True, None, 1.0])
def test_case_root_rejects_anything_but_a_case_id(data_dir, value):
    with pytest.raises(ValueError):
        paths.case_root(value)


def test_workspace_check_rejects_other_folders_and_links(data_dir, tmp_path):
    cases = data_dir / "knowledge" / "cases"
    for outside in (data_dir / "knowledge", cases, cases / "x1", cases / "1" / "2",
                    data_dir / "knowledge" / "general" / "1", tmp_path / "general",
                    cases / ".." / "general" / ".." / "cases" / "1"):
        with pytest.raises(ValueError):
            paths.check_workspace(outside)
    target = tmp_path / "elsewhere"
    target.mkdir()
    cases.mkdir(parents=True)
    (cases / "5").symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError):
        paths.check_workspace(cases / "5")
    with pytest.raises(ValueError):
        library.own(cases / "5")
    with pytest.raises(ValueError):
        library.seed(cases / "5")


def test_owner_lock_is_exclusive_until_released(data_dir):
    root = paths.case_root("4")
    library.seed(root)
    held = library.own(root)
    with pytest.raises(RuntimeError, match="already owns"):
        library.own(root)
    held.close()
    library.own(root).close()


def test_seed_creates_parents_but_never_adopts_an_existing_folder(data_dir):
    root = paths.case_root("9")
    keys = library.seed(root)
    assert set(keys) == {"aes", "password", "key", "port"}
    assert engine.read(root / "current.json") == {"format": 1, "head": None, "sequence": 0, "lineage": []}
    with pytest.raises(FileExistsError):
        library.seed(root)


def test_format_version(data_dir):
    root = paths.general_root()
    library.seed(root)
    pointer = engine.read(root / "current.json")
    engine.write(root / "current.json", {**pointer, "format": paths.FORMAT + 1})
    with pytest.raises(ValueError, match="Newer knowledge-base format"):
        library.state(root)
    engine.write(root / "current.json", {k: v for k, v in pointer.items() if k != "format"})
    assert library.state(root)["head"] is None  # trial data without a format field
    engine.write(root / "current.json", {**pointer, "format": "1"})
    with pytest.raises(ValueError, match="Invalid revision pointer"):
        library.state(root)


def test_state_rejects_edition_references_outside_the_workspace(data_dir):
    root = paths.case_root("2")
    library.seed(root)
    for head in ("../general", "edition-xyz", "edition-0123456789ab/.."):
        engine.write(root / "current.json", {"format": 1, "head": head, "sequence": 1, "lineage": [head]})
        with pytest.raises(ValueError):
            library.state(root)


def _edition(root, head):
    (root / head).mkdir()
    engine.write(root / head / "view.json", {"pages": [], "documents": [], "graph": {"nodes": [], "edges": []}})
    return head


def test_rollback_restore_and_branches(data_dir):
    root = paths.case_root("8")
    library.seed(root)
    one = _edition(root, "edition-" + "1" * 12)
    two = _edition(root, "edition-" + "2" * 12)
    library.activate(root, library.state(root), one)
    library.activate(root, library.state(root), two)
    published = library.state(root)
    assert published == {"format": 1, "head": two, "sequence": 2, "lineage": [one, two]}
    with pytest.raises(RuntimeError, match="Stale"):
        library.rollback(root, {**published, "sequence": 1}, engine=None)
    with pytest.raises(RuntimeError):
        library.rollback(root, published, 3, engine=None)

    assert library.rollback(root, published, 2, engine=None)["pages"] == []
    undone = library.state(root)
    assert undone["head"] is None and undone["lineage"] == [] and undone["undone"] == [one, two]

    # The undone edition has no engine database, so it cannot be reopened and is not restored.
    with pytest.raises(ValueError, match="cannot be re-opened"):
        library.restore(root, undone, engine=data_dir / "engine")
    assert library.state(root) == undone

    # An edit after undo keeps the previous future as a selectable branch.
    three = _edition(root, "edition-" + "3" * 12)
    library.activate(root, undone, three)
    branched = library.state(root)
    assert branched["lineage"] == [three] and "undone" not in branched
    assert branched["branches"] == [{"number": undone["sequence"], "lineage": [one, two]}]
    with pytest.raises(ValueError, match="cannot be re-opened"):
        library.select_branch(root, branched, undone["sequence"], engine=data_dir / "engine")
    with pytest.raises(ValueError, match="Unknown revision history"):
        library.select_branch(root, branched, 999, engine=None)
    assert library.state(root) == branched
    with pytest.raises(RuntimeError, match="No restorable"):
        library.restore(root, branched, engine=None)


def test_usage_counts_shared_versions_once(data_dir):
    root = paths.case_root("6")
    library.seed(root)
    head = _edition(root, "edition-" + "a" * 12)
    library.activate(root, library.state(root), head)
    current = library.state(root)
    report = library.usage(root, current)
    assert report["versions"] == 1 and report["active"] == (root / head / "view.json").stat().st_size
    assert report["history"] == 0 and report["needed"] >= 512 * 1024**2


def test_interrupted_staging_is_reclaimed_and_published_work_kept(data_dir, monkeypatch):
    root = paths.case_root("11")
    library.seed(root)
    pointer = engine.digest(root / "current.json")
    with library.own(root):
        token = secrets.token_hex(16)
        _, folder = library.stage(root, None, token)
        (folder / "data").mkdir()
        (folder / "data" / "partial").write_bytes(b"interrupted")
        unregistered = root / ("edition-" + secrets.token_hex(6))
        unregistered.mkdir()
        (unregistered / "keep").write_text("separate", encoding="ascii")

        assert staging.reconcile(root) == {"discarded": 1, "retained": 0}
        assert not folder.exists() and engine.digest(root / "current.json") == pointer
        assert (unregistered / "keep").read_text("ascii") == "separate"
        assert not any(staging.reconcile(root).values())

        with monkeypatch.context() as patch:
            patch.setattr(library.shutil, "disk_usage", lambda _: SimpleNamespace(free=1024))
            with pytest.raises(ValueError, match="Insufficient space"):
                library.stage(root, None, secrets.token_hex(16))
        assert not list(root.glob(".preparing-*"))

        base = library.state(root)
        bad = secrets.token_hex(16)
        mismatched = staging.reserve(root, bad, base)
        engine.write(mismatched / ".preparing.json", {"operation": "mismatch"})
        assert staging.reconcile(root, bad)["retained"] == 1 and mismatched.is_dir()

        linked = secrets.token_hex(16)
        held = staging.reserve(root, linked, base)
        (held / "inner").symlink_to(unregistered, target_is_directory=True)
        assert staging.reconcile(root, linked)["retained"] == 1 and held.is_dir()
        assert (unregistered / "keep").exists()

        stale = secrets.token_hex(16)
        other = staging.reserve(root, stale, base)
        for kind in ("lineage", "undone", "branches"):
            current = library.state(root)
            op = secrets.token_hex(16)
            published = staging.reserve(root, op, current)
            (published / "keep").write_text("published", encoding="ascii")
            item = [published.name]
            history = [*current["lineage"], *item] if kind == "lineage" else current["lineage"]
            branches = [{"number": 7, "lineage": item}] if kind == "branches" else []
            library.switch(root, current, history, item if kind == "undone" else current.get("undone", []), branches)
            assert staging.finish(root, op) == "published"
            assert (published / "keep").read_text("ascii") == "published"
        assert staging.reconcile(root, stale)["retained"] == 1 and other.exists()


def test_staging_refuses_other_workspaces_and_operation_tokens(data_dir, tmp_path):
    with pytest.raises(ValueError):
        staging.paths(tmp_path / "test1", "a" * 32)
    with pytest.raises(ValueError):
        staging.paths(paths.case_root("1"), "A" * 32)
    with pytest.raises(ValueError):
        staging.paths(paths.case_root("1"), None)
