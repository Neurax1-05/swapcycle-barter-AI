"""Fix 5: reliability score (reliability.py) against an in-memory Firestore."""
from datetime import datetime, timedelta, timezone

import pytest

import firestore_bridge as bridge
import reliability as rel
from matching_config import DEFAULT_RELIABILITY as CFG

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
WEEK = timedelta(days=7)


# ------------------------------------------------------------ in-memory db

class Snap:
    def __init__(self, id_, data):
        self.id, self._d = id_, data

    @property
    def exists(self):
        return self._d is not None

    def to_dict(self):
        return dict(self._d) if self._d is not None else None


class Ref:
    def __init__(self, db, coll, id_):
        self.db, self.coll, self.id = db, coll, id_

    def get(self, transaction=None):
        return Snap(self.id, self.db.data.setdefault(self.coll, {}).get(self.id))

    def set(self, data):
        self.db.data.setdefault(self.coll, {})[self.id] = dict(data)

    def update(self, data):
        self.db.data[self.coll][self.id].update(data)


class Query:
    def __init__(self, db, coll, rows):
        self.db, self.coll, self.rows = db, coll, rows

    def stream(self):
        return [Snap(k, self.db.data[self.coll][k]) for k in self.rows]


class Coll:
    def __init__(self, db, name):
        self.db, self.name = db, name

    def document(self, id_):
        return Ref(self.db, self.name, id_)

    def where(self, field, op, value):
        assert op == "=="
        rows = self.db.data.setdefault(self.name, {})
        return Query(self.db, self.name,
                     [k for k, v in rows.items() if field in v and v[field] == value])


class Txn:
    def set(self, ref, data):
        ref.set(data)

    def update(self, ref, data):
        ref.update(data)


class DB:
    def __init__(self, matches=None, scores=None):
        self.data = {"matches": matches or {}, "reliability": scores or {}}

    def collection(self, name):
        return Coll(self, name)

    def transaction(self):
        return Txn()


@pytest.fixture(autouse=True)
def passthrough_transactional(monkeypatch):
    monkeypatch.setattr(rel.firestore, "transactional", lambda f: f)


def M(status, cycle=("a", "b", "c"), **kw):
    return {"status": status, "cycle": list(cycle), "penaltiesApplied": False, **kw}


def score_doc(score, last=NOW, **kw):
    return {"score": score, "lastWeeklyAt": last, "completed": 0,
            "earlyDeclines": 0, "flakes": 0, "ghosts": 0, **kw}


def score(db, uid):
    return db.data["reliability"][uid]["score"]


# ---------------------------------------------------------------- p(score)

@pytest.mark.parametrize("s,expected", [
    (100, 0.04), (90, 0.16), (80, 0.234), (70, 0.298), (40, 0.460), (0, 0.64),
])
def test_p_curve(s, expected):
    assert rel.p_from_score(s) == pytest.approx(expected, abs=0.001)


def test_p_falls_as_score_rises_and_is_clamped():
    ps = [rel.p_from_score(s) for s in range(0, 101, 5)]
    assert ps == sorted(ps, reverse=True)
    assert rel.p_from_score(-50) == rel.p_from_score(0)
    assert rel.p_from_score(500) == rel.p_from_score(100)


# ------------------------------------------------------------ passive gain

def test_weekly_accrual_counts_full_weeks_only():
    s, last = rel.weekly_accrual(50, NOW - 2.5 * WEEK, NOW)
    assert s == 52 and last == NOW - 0.5 * WEEK


def test_weekly_accrual_stops_at_the_cap():
    assert rel.weekly_accrual(78, NOW - 10 * WEEK, NOW)[0] == 80


def test_weekly_accrual_never_lowers_or_lifts_above_the_cap():
    assert rel.weekly_accrual(92, NOW - 10 * WEEK, NOW)[0] == 92


def test_weekly_accrual_within_a_week_changes_nothing():
    assert rel.weekly_accrual(50, NOW - timedelta(days=6), NOW) == (50, NOW - timedelta(days=6))


# ----------------------------------------------------------- what counts

def test_completed_credits_everyone():
    ev = rel.outcome_events(M("completed"))
    assert ev == [("a", "completed", 5), ("b", "completed", 5), ("c", "completed", 5)]


def test_decline_before_confirming_is_an_early_decline():
    ev = rel.outcome_events(M("declined", declinedBy="b", confirmations={"a": True}))
    assert ev == [("b", "early_decline", -3)]


def test_decline_after_confirming_is_a_flake():
    ev = rel.outcome_events(
        M("declined", declinedBy="b", confirmations={"a": True, "b": True}))
    assert ev == [("b", "flake", -10)]


def test_expiry_blames_only_those_who_never_confirmed():
    ev = rel.outcome_events(M("expired", confirmations={"a": True}))
    assert ev == [("b", "ghost", -3), ("c", "ghost", -3)]


def test_legacy_decline_without_declinedby_blames_nobody():
    assert rel.outcome_events(M("declined")) == []
    assert rel.outcome_events(M("declined", declinedBy="stranger")) == []


@pytest.mark.parametrize("status", ["pending", "confirmed"])
def test_open_matches_have_no_events(status):
    assert rel.outcome_events(M(status)) == []


# ----------------------------------------------------- applying outcomes

def test_flake_lowers_the_score_and_marks_the_match():
    db = DB(matches={"m": M("declined", declinedBy="b",
                            confirmations={"a": True, "b": True})},
            scores={"b": score_doc(70)})
    assert rel.apply_match_outcome(db, "m", NOW) == 1
    assert score(db, "b") == 60
    assert db.data["reliability"]["b"]["flakes"] == 1
    assert db.data["matches"]["m"]["penaltiesApplied"] is True


def test_new_user_starts_at_the_default_then_takes_the_penalty():
    db = DB(matches={"m": M("declined", declinedBy="b")})
    rel.apply_match_outcome(db, "m", NOW)
    assert score(db, "b") == CFG.start_score + CFG.early_decline


def test_scoring_twice_changes_nothing_the_second_time():
    db = DB(matches={"m": M("completed")}, scores={"a": score_doc(70)})
    assert rel.apply_match_outcome(db, "m", NOW) == 3
    after = {u: dict(d) for u, d in db.data["reliability"].items()}
    assert rel.apply_match_outcome(db, "m", NOW + WEEK) is None
    assert db.data["reliability"] == after
    assert score(db, "a") == 75


def test_matches_without_the_flag_are_never_scored():
    legacy = {"status": "completed", "cycle": ["a", "b"]}
    db = DB(matches={"m": legacy})
    assert rel.apply_match_outcome(db, "m", NOW) is None
    assert db.data["reliability"] == {}
    assert "penaltiesApplied" not in db.data["matches"]["m"]


def test_score_is_clamped():
    db = DB(matches={"m": M("completed", ("a", "b")), "n": M("declined", declinedBy="b",
                         confirmations={"b": True})},
            scores={"a": score_doc(98), "b": score_doc(4)})
    rel.apply_match_outcome(db, "m", NOW)
    rel.apply_match_outcome(db, "n", NOW)
    assert score(db, "a") == 100
    assert score(db, "b") == 0  # 4 + 5 - 10 would be -1; clamped at 0


def test_event_credits_passive_recovery_first():
    db = DB(matches={"m": M("completed", ("a", "b"))},
            scores={"a": score_doc(50, last=NOW - 3 * WEEK)})
    rel.apply_match_outcome(db, "m", NOW)
    assert score(db, "a") == 50 + 3 + 5
    # nothing left to accrue for those 3 weeks
    assert rel.weekly_accrual(score(db, "a"), db.data["reliability"]["a"]["lastWeeklyAt"], NOW)[0] == 58


def test_process_scores_each_finished_match_once_and_skips_open_ones():
    db = DB(matches={
        "done": M("completed", ("a", "b")),
        "open": M("pending", ("c", "d")),
        "old": {"status": "completed", "cycle": ["e", "f"]},
    })
    assert rel.process_match_outcomes(db, NOW) == 1
    assert rel.process_match_outcomes(db, NOW) == 0
    assert set(db.data["reliability"]) == {"a", "b"}


def test_one_broken_match_does_not_block_the_rest(monkeypatch):
    db = DB(matches={"bad": M("completed", ("a", "b")), "good": M("completed", ("c", "d"))})
    real = rel.apply_match_outcome

    def flaky(db_, mid, now=None, cfg=CFG):
        if mid == "bad":
            raise RuntimeError("boom")
        return real(db_, mid, now, cfg)

    monkeypatch.setattr(rel, "apply_match_outcome", flaky)
    assert rel.process_match_outcomes(db, NOW) == 1
    assert score(db, "c") == 75
    assert db.data["matches"]["bad"]["penaltiesApplied"] is False  # retried next run


# ------------------------------------------------------------- fetch_scores

def test_fetch_scores_creates_documents_for_new_users():
    db = DB()
    assert rel.fetch_scores(db, ["a"], NOW) == {"a": 70}
    assert db.data["reliability"]["a"]["lastWeeklyAt"] == NOW


def test_fetch_scores_does_not_write_on_a_dry_run():
    db = DB(scores={"b": score_doc(60, last=NOW - 2 * WEEK)})
    got = rel.fetch_scores(db, ["a", "b"], NOW, persist=False)
    assert got == {"a": 70, "b": 62}
    assert "a" not in db.data["reliability"]
    assert db.data["reliability"]["b"]["score"] == 60


def test_fetch_scores_persists_passive_recovery_once():
    db = DB(scores={"b": score_doc(60, last=NOW - 2 * WEEK)})
    assert rel.fetch_scores(db, ["b"], NOW)["b"] == 62
    assert rel.fetch_scores(db, ["b"], NOW)["b"] == 62


# ---------------------------------------------------------------- probation

def test_probation_allows_only_a_pair_with_a_strong_partner():
    ok = rel.make_cycle_ok({"p": 30, "good": 85, "mid": 70, "q": 20})
    assert ok(["p", "good"]) and ok(["good", "p"])
    assert not ok(["p", "mid"])               # partner below 80
    assert not ok(["p", "good", "mid"])       # not a 2-cycle
    assert not ok(["p", "q"])                 # two on probation
    assert ok(["good", "mid"])                # nobody on probation


def test_users_just_at_the_threshold_are_not_on_probation():
    ok = rel.make_cycle_ok({"edge": 40, "mid": 70, "x": 60})
    assert ok(["edge", "mid", "x"])


def test_a_user_on_probation_recovers_without_matching():
    db = DB(scores={"p": score_doc(38, last=NOW - 2 * WEEK)})
    s = rel.fetch_scores(db, ["p"], NOW)["p"]
    assert s == 40 and not rel.in_probation(s)


def test_unknown_users_count_as_new_accounts_in_the_probation_rule():
    assert rel.make_cycle_ok({})(["x", "y", "z"])


# ------------------------------------------------- wiring into the bridge

def test_housekeeping_scores_matches_after_expiring_them(monkeypatch):
    order = []
    monkeypatch.setattr(bridge, "expire_stale_matches", lambda db: order.append("expire"))
    monkeypatch.setattr(bridge, "process_match_outcomes", lambda db: order.append("score"))
    monkeypatch.setattr(bridge, "sync_listing_statuses", lambda db: order.append("sync"))
    bridge.housekeeping(object())
    assert order == ["expire", "score", "sync"]


def test_a_failing_score_step_never_blocks_matching(monkeypatch):
    def boom(db):
        raise RuntimeError("firestore down")
    called = []
    monkeypatch.setattr(bridge, "expire_stale_matches", lambda db: None)
    monkeypatch.setattr(bridge, "process_match_outcomes", boom)
    monkeypatch.setattr(bridge, "sync_listing_statuses", lambda db: called.append(1))
    bridge.housekeeping(object())
    assert called == [1]


def test_expired_match_is_scored_in_the_same_housekeeping_pass():
    class Match(dict):
        pass
    past = NOW - timedelta(hours=1)
    db = DB(matches={"m": M("pending", ("a", "b"), confirmations={"a": True},
                            expiresAt=past)})
    # expire_stale_matches needs where("status","==",...) too
    orig_where = Coll.where

    def where(self, field, op, value):
        if op == "==" and field == "status":
            rows = self.db.data[self.name]
            return Query(self.db, self.name, [k for k, v in rows.items() if v.get(field) == value])
        return orig_where(self, field, op, value)
    Coll.where = where
    try:
        bridge.expire_stale_matches(db, now=NOW)
        rel.process_match_outcomes(db, NOW)
    finally:
        Coll.where = orig_where
    assert score(db, "b") == 67 and "a" not in db.data["reliability"]
