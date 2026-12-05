"""SDISv2 Part B: the day file as a changelog that replays every read exactly."""
import json
from datetime import datetime, timedelta

import tests.sdisv2_fixtures as fx

from tools.SDISv2.engine.changelog import ChangelogWriter, reads_of_file, replay
from tools.SDISv2.recording import ChangelogDayWriter, cut_partial_tail

DAY = datetime(2026, 12, 5, 10, 0, 0)


def _dumped(reads):
    return [json.dumps(r, sort_keys=True) for r in reads]


def _reads():
    out = []
    for k, p in enumerate(fx.ITR_CAPTURES):
        for i, s in enumerate(fx.snapshots(p)[:6]):
            ts = (DAY + timedelta(seconds=k * 100 + i)).isoformat(timespec="milliseconds")
            out.append(fx.read_rec(s, f"s{k}", fx.ITR_LINK, ts=ts))
    return out


def test_replay_is_exact_and_smaller(tmp_path):
    w = ChangelogDayWriter(tmp_path)
    reads = _reads()
    for r in reads:
        p = w.write(r, DAY)
    assert p.name == "sdis_2026-12-05.jsonl"
    back = list(reads_of_file(p))
    assert [json.dumps(r, sort_keys=True) for r in back] == [json.dumps(r, sort_keys=True) for r in reads]
    full = sum(len(json.dumps(r, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) + 1 for r in reads)
    assert w.stats["written"] == len(reads) and w.stats["bytes"] < full / 2


def test_restart_writes_what_one_writer_would(tmp_path):
    reads = _reads()
    one = ChangelogDayWriter(tmp_path / "a")
    for r in reads:
        one.write(r, DAY)
    first = ChangelogDayWriter(tmp_path / "b")
    for r in reads[:4]:
        first.write(r, DAY)
    second = ChangelogDayWriter(tmp_path / "b")
    for r in reads[4:]:
        second.write(r, DAY)
    b = tmp_path / "b" / "sdis_2026-12-05.jsonl"
    assert _dumped(reads_of_file(b)) == _dumped(reads)
    # the restart wrote each thread's next read as a base, numbered on after the lines already there
    lines = [json.loads(x) for x in b.read_text(encoding="utf-8").splitlines()]
    by = {}
    for o in lines:
        by.setdefault(o["t"], []).append(o["i"])
    assert all(v == list(range(len(v))) for v in by.values())
    assert "base" in lines[4]


def test_full_read_day_file_is_not_mixed(tmp_path):
    reads = _reads()
    old = tmp_path / "sdis_2026-12-05.jsonl"
    old.write_text(json.dumps(reads[0]) + "\n", encoding="utf-8")
    w = ChangelogDayWriter(tmp_path)
    p = w.write(reads[1], DAY)
    assert p.name == "sdis_2026-12-05.v2.jsonl"
    assert old.read_text(encoding="utf-8") == json.dumps(reads[0]) + "\n"
    assert [r["docs"] for r in reads_of_file(p)] == [reads[1]["docs"]]


def test_cut_off_last_line_keeps_earlier_reads(tmp_path):
    reads = _reads()
    w = ChangelogDayWriter(tmp_path)
    for r in reads[:3]:
        p = w.write(r, DAY)
    with open(p, "a", encoding="utf-8") as f:
        f.write('{"t":"x","d":[')
    assert len(list(reads_of_file(p))) == 3


def test_cap_deletes_oldest_never_today(tmp_path):
    for d in ("2026-12-01", "2026-12-02"):
        (tmp_path / f"sdis_{d}.jsonl").write_text("x" * 5000, encoding="utf-8")
    w = ChangelogDayWriter(tmp_path, cap_bytes=6000)
    p = w.write(fx.read_rec(fx.page(fx.rows(2, 1)), "s", fx.ITR_LINK), DAY)
    names = sorted(x.name for x in tmp_path.glob("sdis_*.jsonl"))
    assert "sdis_2026-12-01.jsonl" not in names and p.name in names
    w2 = ChangelogDayWriter(tmp_path, cap_bytes=1)
    w2.write(fx.read_rec(fx.page(fx.rows(1, 1)), "s", fx.ITR_LINK), DAY)
    assert p.exists()


def test_crash_mid_line_then_restart_loses_nothing_written_after(tmp_path):
    """A crash cut a line in half; after a restart the next lines must not be glued onto it (that lost them,
    and a new thread's base glued away made the whole file's replay fail)."""
    reads = _reads()
    other = [dict(r, session="other") for r in reads]
    w = ChangelogDayWriter(tmp_path)
    for r in reads[:3]:
        p = w.write(r, DAY)
    with open(p, "a", encoding="utf-8") as f:
        f.write('{"t":"s0 x","i":3,"ch":[[')
    w2 = ChangelogDayWriter(tmp_path)
    after = [other[0], reads[3], other[1], reads[4]]          # a new thread first, right after the cut
    for r in after:
        w2.write(r, DAY)
    assert _dumped(reads_of_file(p)) == _dumped(reads[:3] + after)


def test_cut_partial_tail(tmp_path):
    p = tmp_path / "f.jsonl"
    p.write_bytes(b'{"a":1}\n{"b":')
    assert cut_partial_tail(p) == 5 and p.read_bytes() == b'{"a":1}\n'
    assert cut_partial_tail(p) == 0
    p.write_bytes(b'{"no newline at all"')
    assert cut_partial_tail(p) > 0 and p.read_bytes() == b""


def test_replay_skips_a_broken_thread_until_its_next_base(tmp_path):
    reads = _reads()
    w = ChangelogWriter()
    lines = [w.line(r) for r in reads]
    t0 = json.loads(lines[0])["t"]
    gone = next(k for k, x in enumerate(lines) if k > 0 and json.loads(x)["t"] == t0 and "ch" in json.loads(x))
    kept = lines[:gone] + lines[gone + 1:]                   # one change line lost mid-file
    back = [(t, i) for _r, t, i in replay(kept)]
    nxt_base = next((k for k in range(gone + 1, len(lines)) if json.loads(lines[k])["t"] == t0
                     and "base" in json.loads(lines[k])), None)
    # that thread: nothing between the lost line and its next base; every other thread: all of it
    for k, x in enumerate(lines):
        o = json.loads(x)
        want = k != gone and not (o["t"] == t0 and k > gone and (nxt_base is None or k < nxt_base))
        assert ((o["t"], o["i"]) in back) == want, (k, o["t"], o["i"])


def test_writer_keeps_few_threads_and_stays_exact(tmp_path):
    reads = _reads()
    mixed = [dict(r, session=f"s{k % 3}") for k, r in enumerate(reads)]
    w = ChangelogWriter(max_threads=1)
    lines = [w.line(r) for r in mixed]
    assert len(w.last) == 1
    assert _dumped(rec for rec, _t, _i in replay(lines)) == _dumped(mixed)
