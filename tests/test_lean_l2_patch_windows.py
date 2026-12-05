"""
Lean Sync L2 (docv2/Blueprint/sync-lean-blueprint.md, section 2): after a sync the open tracker window
updates only the containers (or rows) the incremental rebuild changed, and reloads everything when it
cannot tell (full rebuild, nothing loaded yet, too many changes).
"""
import threading
import types

import pytest

pytest.importorskip("PySide6")

from ui.windows.tracker_dump_window import TrackerDumpWindow  # noqa: E402
import main  # noqa: E402


class _Bar:
    def value(self):
        return 0

    def setValue(self, v):
        pass


class _Combo:
    def __init__(self, idx):
        self.idx = idx

    def currentIndex(self):
        return self.idx


class _FakeDb:
    def __init__(self, containers, dumps):
        self.containers, self.dumps = containers, dumps
        self.reads = []

    def get_srpf_containers(self, limit=200, slim=False, identity_key=None, **_):
        self.reads.append(("container", identity_key))
        return [dict(c) for c in self.containers if c["identity_key"] == identity_key]

    def get_tracker_dumps(self, limit=200, slim=False, dump_id=None, **_):
        self.reads.append(("dump", dump_id))
        return [dict(d) for d in self.dumps if d["id"] == dump_id]


def _window(db, cache, grouped=True):
    w = types.SimpleNamespace()
    w.db = db
    w.cmb_view_mode = _Combo(0 if grouped else 1)
    w._dumps_cache = cache
    w._loaded_state = (1, 1, 0 if grouped else 1, 0.0)
    w.table = types.SimpleNamespace(verticalScrollBar=lambda: _Bar())
    w.PATCH_MAX_ITEMS = TrackerDumpWindow.PATCH_MAX_ITEMS
    w.loads = 0
    w._update_summary = lambda: None
    w._apply_filters = lambda: None

    def load_data():
        w.loads += 1
    w.load_data = load_data
    w.patch_rows = types.MethodType(TrackerDumpWindow.patch_rows, w)
    return w


def test_grouped_view_replaces_inserts_and_removes_only_the_changed_containers():
    db = _FakeDb(containers=[{"identity_key": "AAAAA1111A", "last_updated": "2026-11-05", "v": 2},
                             {"identity_key": "CCCCC3333C", "last_updated": "2026-11-06", "v": 1}], dumps=[])
    cache = [{"identity_key": "AAAAA1111A", "last_updated": "2026-11-01", "v": 1},
             {"identity_key": "BBBBB2222B", "last_updated": "2026-11-02", "v": 1},
             {"identity_key": "DDDDD4444D", "last_updated": "2026-11-03", "v": 1}]
    w = _window(db, cache)
    assert w.patch_rows(keys={"AAAAA1111A", "CCCCC3333C", "DDDDD4444D"}, row_ids={1})
    assert w.loads == 0
    assert [(c["identity_key"], c["v"]) for c in w._dumps_cache] == [
        ("CCCCC3333C", 1), ("AAAAA1111A", 2), ("BBBBB2222B", 1)]       # D is gone, newest first
    assert sorted(k for _, k in db.reads) == ["AAAAA1111A", "CCCCC3333C", "DDDDD4444D"]


def test_raw_view_patches_by_row_id():
    db = _FakeDb(containers=[], dumps=[{"id": 2, "created_at": "2026-11-09", "status": "Filed"}])
    cache = [{"id": 1, "created_at": "2026-11-01"}, {"id": 2, "created_at": "2026-11-02", "status": "Draft"},
             {"id": 3, "created_at": "2026-11-03"}]
    w = _window(db, cache, grouped=False)
    assert w.patch_rows(keys={"X"}, row_ids={2, 3})
    assert [(r["id"], r.get("status")) for r in w._dumps_cache] == [(2, "Filed"), (1, None)]


@pytest.mark.parametrize("why", ["no_keys", "too_many", "not_loaded"])
def test_falls_back_to_a_full_reload(why):
    db = _FakeDb([], [])
    w = _window(db, [{"identity_key": "A"}])
    if why == "not_loaded":
        w._loaded_state = None
        assert not w.patch_rows(keys={"A"}, row_ids=set())
    elif why == "too_many":
        assert not w.patch_rows(keys={f"K{i}" for i in range(TrackerDumpWindow.PATCH_MAX_ITEMS + 1)}, row_ids=set())
    else:
        assert not w.patch_rows(keys=None, row_ids=None)
    assert w.loads == 1 and db.reads == []


def _app():
    app = types.SimpleNamespace(_tracker_patch_lock=threading.Lock(), _tracker_patch=None)
    for name in ("_patch_lock", "_note_tracker_patch", "_take_tracker_patch"):
        setattr(app, name, types.MethodType(getattr(main.SeraApp, name), app))
    return app


def test_patches_from_several_rebuilds_add_up():
    app = _app()
    app._note_tracker_patch({"keys": ["A"], "changed_ids": [1]})
    app._note_tracker_patch({"keys": ["B"], "changed_ids": [2]})
    assert app._take_tracker_patch() == {"keys": {"A", "B"}, "ids": {1, 2}}
    assert app._take_tracker_patch() is None          # nothing noted since: reload everything


def test_a_full_rebuild_in_between_means_reload_everything():
    app = _app()
    app._note_tracker_patch({"keys": ["A"], "changed_ids": [1]})
    app._note_tracker_patch(None)
    app._note_tracker_patch({"keys": ["B"], "changed_ids": [2]})
    assert app._take_tracker_patch() is None
