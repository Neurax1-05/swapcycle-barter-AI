"""Regression tests for the review fixes (confirmed timeout, token-based
keyword grounding, one LLM call per user)."""
import reliability as rel
import ai_preference as ap


def test_keywords_are_grounded_by_whole_word():
    r = {"keywords": ["car", "hone", "a", "phone", "phones"]}
    ap.ground_keywords(r, "I want a scarf or phone")
    assert "phone" in r["keywords"]
    assert "car" not in r["keywords"] and "hone" not in r["keywords"]


def test_confirmed_expiry_blames_only_members_without_receipt():
    match = {
        "status": "expired", "expiredFrom": "confirmed",
        "cycle": ["a", "b", "c"], "receipts": {"a": True},
    }
    ev = rel.outcome_events(match)
    assert [(u, k) for u, k, _ in ev] == [("b", "ghost"), ("c", "ghost")]


def test_pending_expiry_is_unchanged():
    ev = rel.outcome_events(
        {"status": "expired", "cycle": ["a", "b"], "confirmations": {"a": True}})
    assert [(u, k) for u, k, _ in ev] == [("b", "ghost")]


# ---------------- 5A: listings are locked inside the claim ----------------
from datetime import datetime, timedelta, timezone

import pytest

import firestore_bridge as bridge
from test_atomic_claim import DB


@pytest.fixture
def plain_txn(monkeypatch):
    monkeypatch.setattr(bridge.firestore, "transactional", lambda f: f)


def _claim(db, mid, cycle, listings):
    ref = db.collection("matches").document(mid)
    data = {"cycle": cycle, "status": "pending", "listingIds": listings}
    return bridge.claim_and_write_match(db, ref, data, cycle)


def test_claim_flips_listings_to_in_trade(plain_txn):
    db = DB()
    db.data["listings"] = {"l1": {"status": "active"}, "l2": {"status": "active"}}
    assert _claim(db, "M1", ["a", "b"], ["l1", "l2"]) == "saved"
    assert db.data["listings"]["l1"]["status"] == "in_trade"
    assert db.data["listings"]["l2"]["status"] == "in_trade"


@pytest.mark.parametrize("state", [None, {"status": "in_trade"}, {"status": "traded"}])
def test_claim_refuses_a_listing_that_is_gone_or_taken(plain_txn, state):
    db = DB()
    db.data["listings"] = {"l1": {"status": "active"}}
    if state is not None:
        db.data["listings"]["l2"] = state
    assert _claim(db, "M1", ["a", "b"], ["l1", "l2"]) == "stale"
    assert "M1" not in db.data.get("matches", {})
    assert db.data["listings"]["l1"]["status"] == "active"   # nothing half-done


# ---------------- 7B: who may review whom ----------------
def test_review_pairs_are_neighbours_only():
    assert set(bridge.review_pairs(["a", "b", "c", "d"])) == {
        "a>b", "b>a", "b>c", "c>b", "c>d", "d>c", "d>a", "a>d"}
    assert "a>c" not in bridge.review_pairs(["a", "b", "c", "d"])
    assert sorted(bridge.review_pairs(["a", "b"])) == ["a>b", "b>a"]
    assert len(bridge.review_pairs(["a", "b", "c"])) == 6


# ---------------- 10D: chat purge ----------------
class _Msg:
    def __init__(self, store, key):
        self.store, self.key = store, key
        self.reference = self

    def delete(self):
        self.store.pop(self.key)


class _PurgeDB:
    def __init__(self, matches, messages):
        self.matches, self.messages = matches, messages   # messages: {match: {key: data}}
        self.updated = {}

    def collection(self, name):
        assert name == "matches"
        return self

    def where(self, *a):
        return self

    def limit(self, n):
        return self

    def stream(self):
        return [type("D", (), {"id": k, "to_dict": lambda s, v=v: v})()
                for k, v in self.matches.items()]

    def document(self, mid):
        db = self

        class R:
            def collection(self, _):
                return self

            def list_documents(self):
                return [self]

            def update(self, data):
                db.updated[mid] = data

            # chat doc -> messages subcollection
            def collection_messages(self):
                return None

        r = R()
        r.collection = lambda name: _Chats(db, mid) if name == "chats" else None
        return r


class _Chats:
    def __init__(self, db, mid):
        self.db, self.mid = db, mid

    def list_documents(self):
        class Chat:
            def __init__(s, db, mid):
                s.db, s.mid = db, mid

            def collection(s, _):
                class M:
                    def stream(_s):
                        store = s.db.messages[s.mid]
                        return [_Msg(store, k) for k in list(store)]
                return M()
        return [Chat(self.db, self.mid)]


def test_purge_deletes_messages_of_closed_matches_only():
    db = _PurgeDB(
        {"done": {"status": "completed"}, "live": {"status": "confirmed"}},
        {"done": {"m1": 1, "m2": 2}, "live": {"m3": 3}},
    )
    n = bridge.purge_old_chats(db, now=datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert n == 2
    assert db.messages["done"] == {} and db.messages["live"] == {"m3": 3}
    assert db.updated["done"]["chatPurged"] is True and "live" not in db.updated
