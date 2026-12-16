"""Hardening: bounded reads, idle sweeps, race fixes, listing cap."""
from datetime import datetime, timedelta, timezone

import pytest

import firestore_bridge as bridge
import reliability as rel
from test_atomic_claim import DB as LockDB

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


# ---------------- 12: queries are bounded by recency ----------------
class Recorder:
    """Records every where() so a test can see the shape of the query."""
    def __init__(self):
        self.calls = []

    def collection(self, name):
        self.name = name
        return self

    def where(self, *args):
        self.calls.append(args)
        return self

    def stream(self):
        return []


def test_locked_state_and_sync_and_forbidden_use_a_recency_window():
    for fn in (bridge.fetch_locked_state, bridge.sync_listing_statuses,
               bridge.fetch_forbidden_cycles):
        db = Recorder()
        fn(db)
        assert any(c[0] == "createdAt" and c[1] == ">" for c in db.calls), fn.__name__


def test_window_is_longer_than_any_open_match():
    assert bridge.COMPLETED_LOOKBACK_DAYS > bridge.CONFIRMED_TTL_DAYS
    assert bridge.COMPLETED_LOOKBACK_DAYS * 24 > bridge.MATCH_TTL_HOURS


def test_cap_listings_keeps_each_owners_oldest():
    ls = [{"id": f"a{i}", "ownerId": "a", "createdAt": NOW + timedelta(minutes=i)}
          for i in range(5)] + [{"id": "b1", "ownerId": "b"}]
    kept = bridge.cap_listings_per_owner(ls, cap=3)
    assert sorted(l["id"] for l in kept) == ["a0", "a1", "a2", "b1"]
    assert bridge.cap_listings_per_owner(ls, cap=0) == ls   # 0 = off


# ---------------- completed trades retire the wants they fulfilled ----------------
class _Snap:
    def __init__(self, id_, d):
        self.id, self._d = id_, d

    def to_dict(self):
        return self._d


class PrefDB:
    def __init__(self, prefs):
        self.prefs, self.filters = prefs, []

    def collection(self, name):
        assert name == "preferences"
        return self

    def where(self, f, op, v):
        self.filters.append((f, v))
        return self

    def stream(self):
        out = [(k, v) for k, v in self.prefs.items()
               if all(v.get(f) == val for f, val in self.filters)]
        self.filters = []
        return [_Snap(k, v) for k, v in out]

    def document(self, id_):
        db = self

        class R:
            def update(self, data):
                db.prefs[id_].update(data)
        return R()


def test_retire_only_wants_submitted_before_completion():
    done = NOW
    db = PrefDB({
        "old": {"userId": "a", "status": "processed", "submittedAt": done - timedelta(days=1)},
        "new": {"userId": "a", "status": "processed", "submittedAt": done + timedelta(days=1)},
        "other": {"userId": "z", "status": "processed", "submittedAt": done - timedelta(days=1)},
    })
    assert rel.retire_fulfilled_preferences(db, ["a"], done) == 1
    assert db.prefs["old"]["status"] == "fulfilled"
    assert db.prefs["new"]["status"] == "processed"
    assert db.prefs["other"]["status"] == "processed"


def test_retire_without_a_completion_time_does_nothing():
    db = PrefDB({"p": {"userId": "a", "status": "processed", "submittedAt": NOW}})
    assert rel.retire_fulfilled_preferences(db, ["a"], None) == 0


# ---------------- 13: expiry never overwrites a newer write ----------------
class _Doc:
    def __init__(self, id_, update_time):
        self.id, self.update_time = id_, update_time


class _GuardDB:
    def __init__(self, fail):
        self.fail, self.updates = fail, []

    def collection(self, _):
        return self

    def document(self, id_):
        db = self

        class R:
            def update(self, data, option=None):
                if db.fail:
                    raise type("FailedPrecondition", (Exception,), {})("changed")
                db.updates.append((id_, data, option))
        return R()

    def write_option(self, last_update_time):
        return ("opt", last_update_time)


def test_guarded_update_uses_the_read_time_as_precondition():
    db = _GuardDB(fail=False)
    assert bridge._guarded_update(db, _Doc("m", NOW), {"status": "expired"}) is True
    assert db.updates[0][2] == ("opt", NOW)


def test_guarded_update_backs_off_when_the_match_changed():
    db = _GuardDB(fail=True)
    assert bridge._guarded_update(db, _Doc("m", NOW), {"status": "expired"}) is False


def test_other_errors_are_not_swallowed():
    class Boom(_GuardDB):
        def document(self, id_):
            class R:
                def update(self, data, option=None):
                    raise RuntimeError("network down")
            return R()
    with pytest.raises(RuntimeError):
        bridge._guarded_update(Boom(False), _Doc("m", NOW), {})


# ---------------- 13: a re-run request is never silently dropped ----------------
@pytest.fixture
def plain_txn(monkeypatch):
    monkeypatch.setattr(bridge.firestore, "transactional", lambda f: f)


def test_release_keeps_an_unserved_request_visible(plain_txn):
    db = LockDB()
    bridge.acquire_run_lock(db, "A", now=NOW)
    bridge.acquire_run_lock(db, "late", now=NOW)           # asks for a re-run
    assert bridge.release_run_lock(db, "A", keep_request=True) is True
    doc = db.data["system"]["matchingRun"]
    assert doc["owner"] is None and doc["rerunRequested"] is True


def test_release_clears_a_served_request(plain_txn):
    db = LockDB()
    bridge.acquire_run_lock(db, "A", now=NOW)
    bridge.acquire_run_lock(db, "late", now=NOW)
    bridge.release_run_lock(db, "A")
    assert db.data["system"]["matchingRun"]["rerunRequested"] is False


def test_run_matching_flags_work_it_ran_out_of_budget_for(plain_txn, monkeypatch):
    db = LockDB()

    def once(db_, **k):
        bridge.acquire_run_lock(db_, "trigger-" + str(len(calls)))   # always another
        calls.append(1)
        return {"status": "ok", "matched_cycles": 0}

    calls = []
    monkeypatch.setattr(bridge, "_run_matching_once", once)
    bridge.run_matching(db, max_reruns=1)
    assert len(calls) == 2
    assert db.data["system"]["matchingRun"]["rerunRequested"] is True


# ---------------- 12: idle sweeps do no matching ----------------
def test_sweep_is_idle_when_nothing_needs_doing(plain_txn, monkeypatch):
    db = LockDB()
    ran = []
    monkeypatch.setattr(bridge, "housekeeping", lambda d: 0)
    monkeypatch.setattr(bridge, "_has_pending_work", lambda d: False)
    monkeypatch.setattr(bridge, "_run_matching_once", lambda *a, **k: ran.append(1) or {})
    assert bridge.run_sweep(db)["status"] == "idle"
    assert not ran
    assert db.data["system"]["matchingRun"]["owner"] is None   # lock released


@pytest.mark.parametrize("freed,pending", [(1, False), (0, True)])
def test_sweep_runs_when_a_match_expired_or_work_is_waiting(plain_txn, monkeypatch, freed, pending):
    db = LockDB()
    ran = []
    monkeypatch.setattr(bridge, "housekeeping", lambda d: freed)
    monkeypatch.setattr(bridge, "_has_pending_work", lambda d: pending)
    monkeypatch.setattr(bridge, "_run_matching_once",
                        lambda *a, **k: ran.append(k) or {"status": "ok"})
    bridge.run_sweep(db)
    assert ran and ran[0]["skip_housekeeping"] is True


def test_sweep_skips_when_another_run_holds_the_lock(plain_txn, monkeypatch):
    db = LockDB()
    bridge.acquire_run_lock(db, "other", now=datetime.now(timezone.utc))
    monkeypatch.setattr(bridge, "_has_pending_work", lambda d: False)
    assert bridge.run_sweep(db)["status"] == "skipped_locked"
