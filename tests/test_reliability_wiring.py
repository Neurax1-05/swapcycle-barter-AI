"""Reliability end to end through firestore_bridge.main() (fake Firestore)."""
import pytest

import firestore_bridge as bridge
from test_bridge_main_smoke import run_main, wired  # noqa: F401  (fixtures)

GOOD = {"x": 90, "y": 90, "a": 90, "b": 90}


def fake_scores(table, seen=None):
    def fetch(db, uids, now=None, cfg=None, persist=True):
        if seen is not None:
            seen["persist"] = persist
            seen["uids"] = set(uids)
        return {u: table.get(u, 70) for u in uids}
    return fetch


@pytest.fixture
def spy(monkeypatch):
    seen = {}
    real = bridge.select_cycles

    def wrapper(*args, **kw):
        seen["node_p"] = kw.get("node_p")
        seen["cycle_ok"] = kw.get("cycle_ok")
        return real(*args, **kw)

    monkeypatch.setattr(bridge, "select_cycles", wrapper)
    return seen


def cycle_of(db):
    (m,) = db.collections["matches"].values()
    return set(m["cycle"])


def test_scores_become_no_show_probabilities(monkeypatch, wired, spy):
    monkeypatch.setattr(bridge, "fetch_scores", fake_scores({**GOOD, "a": 40}))
    run_main(monkeypatch, "--no-ai")
    assert spy["node_p"]["x"] == pytest.approx(0.16, abs=0.001)
    assert spy["node_p"]["a"] == pytest.approx(0.46, abs=0.001)
    assert callable(spy["cycle_ok"])


def test_probation_user_is_left_out_of_a_three_cycle_either_way(monkeypatch, wired):
    monkeypatch.setattr(bridge, "fetch_scores", fake_scores({**GOOD, "b": 30}))
    run_main(monkeypatch, "--no-ai")
    assert "a" in cycle_of(wired) and "b" not in cycle_of(wired)


def test_probation_rule_mirrors_for_the_other_candidate(monkeypatch, wired):
    monkeypatch.setattr(bridge, "fetch_scores", fake_scores({**GOOD, "a": 30}))
    run_main(monkeypatch, "--no-ai")
    assert "b" in cycle_of(wired) and "a" not in cycle_of(wired)


def test_new_matches_carry_the_scoring_flag(monkeypatch, wired):
    monkeypatch.setattr(bridge, "fetch_scores", fake_scores(GOOD))
    run_main(monkeypatch, "--no-ai")
    (m,) = wired.collections["matches"].values()
    assert m["penaltiesApplied"] is False


def test_dry_run_does_not_persist_scores(monkeypatch, wired):
    seen = {}
    monkeypatch.setattr(bridge, "fetch_scores", fake_scores(GOOD, seen))
    run_main(monkeypatch, "--dry-run", "--no-ai")
    assert seen["persist"] is False


def test_a_score_read_failure_falls_back_to_plain_weights(monkeypatch, wired, spy):
    def boom(*a, **k):
        raise RuntimeError("firestore down")
    monkeypatch.setattr(bridge, "fetch_scores", boom)
    run_main(monkeypatch, "--no-ai")
    # reliability falls back to plain weights; only the value gate remains
    assert spy["node_p"] is None
    assert len(wired.collections["matches"]) == 1


@pytest.mark.parametrize("flag", ["off", "0", "false"])
def test_kill_switch(monkeypatch, wired, spy, flag):
    called = []
    monkeypatch.setattr(bridge, "fetch_scores",
                        lambda *a, **k: called.append(1) or {})
    monkeypatch.setenv("SWAP_RELIABILITY", flag)
    run_main(monkeypatch, "--no-ai")
    assert not called and spy["node_p"] is None
