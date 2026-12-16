"""Tests for: declined/expired cycles no longer strand innocent members,
AI keywords are grounded in the user's own text, vague wants are refused."""
import networkx as nx
import pytest

import ai_preference as ap
from cycle_arbitration import select_cycles


def graph():
    G = nx.DiGraph()
    for u, v, w in [("A", "B", .9), ("B", "C", .9), ("C", "A", .9),
                    ("B", "D", .7), ("D", "A", .7)]:
        G.add_edge(u, v, weight=w)
    return G


def quiet(*a, **k):
    pass


def test_without_forbidden_the_declined_cycle_is_repicked():
    chosen, _, _ = select_cycles(graph(), solver="greedy", log=quiet)
    assert [frozenset(c) for c in chosen] == [frozenset("ABC")]


def test_forbidden_cycle_frees_innocent_members_for_another_cycle():
    chosen, remaining, _ = select_cycles(
        graph(), solver="greedy", log=quiet, forbidden={frozenset("ABC")}
    )
    assert [frozenset(c) for c in chosen] == [frozenset("ABD")]
    assert "C" in remaining          # the decliner is simply left out this round


def test_forbidden_is_respected_by_the_ilp_path_too():
    pytest.importorskip("pulp")
    chosen, _, _ = select_cycles(
        graph(), solver="ilp", log=quiet, forbidden={frozenset("ABC")}
    )
    assert all(frozenset(c) != frozenset("ABC") for c in chosen)


class FakeDoc:
    def __init__(self, d): self._d = d
    def to_dict(self): return self._d


class FakeDB:
    def __init__(self, matches): self.matches = matches
    def collection(self, name): return self
    def where(self, f, op, vals):
        if f == "status":
            self.vals = vals
        return self
    def stream(self):
        return [FakeDoc(m) for m in self.matches if m["status"] in self.vals]


def test_fetch_forbidden_cycles_reads_declined_and_expired_only():
    import firestore_bridge as fb
    db = FakeDB([
        {"status": "declined", "cycle": ["A", "B", "C"]},
        {"status": "expired", "cycle": ["X", "Y"]},
        {"status": "pending", "cycle": ["P", "Q"]},
    ])
    assert fb.fetch_forbidden_cycles(db) == {frozenset("ABC"), frozenset("XY")}


def test_keywords_not_in_users_text_are_dropped_and_capped():
    result = {"keywords": ["guitar", "yamaha", "laptop", "camera", "bicycle",
                           "phone", "tablet", "speaker"]}
    dropped = ap.ground_keywords(result, "I want a Yamaha guitar, acoustic")
    assert result["keywords"] == ["guitar", "yamaha"]
    assert "laptop" in dropped and "camera" in dropped


def test_keyword_cap_applies_to_grounded_keywords():
    text = "guitar amp pedal strap case tuner capo"
    result = {"keywords": text.split()}
    ap.ground_keywords(result, text)
    assert len(result["keywords"]) == ap.MAX_KEYWORDS


@pytest.mark.parametrize("item", ["any electronics", "anything", "something cool",
                                  "", "stuff", "whatever"])
def test_vague_wants_need_clarification(item):
    with pytest.raises(ap.NeedsClarification):
        ap.check_specific({"desired_item": item, "item_category": "electronics"})


@pytest.mark.parametrize("item", ["phone", "electronic keyboard", "acoustic guitar"])
def test_specific_wants_pass(item):
    ap.check_specific({"desired_item": item, "item_category": "electronics"})


def test_normalize_pending_marks_vague_request_needs_clarification(monkeypatch):
    import firestore_bridge as fb

    def fake_normalize(text):
        raise ap.NeedsClarification("Please say what kind of electronics you want.")
    monkeypatch.setattr(fb, "normalize_preference", fake_normalize)

    updates = {}

    class Ref:
        def update(self, d): updates.update(d)

    class DB:
        def collection(self, n): return self
        def document(self, i): return Ref()

    out = fb.normalize_pending(DB(), [{"id": "p1", "rawText": "any electronics"}])
    assert out == []
    assert updates["status"] == "needs_clarification"
    assert "electronics" in updates["clarification"]
    assert "normalizeAttempts" not in updates      # not counted as a failure
