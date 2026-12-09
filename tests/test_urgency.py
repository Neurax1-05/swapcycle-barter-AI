"""Fix 3: urgency is a bounded edge multiplier; the exact solver always runs;
the AI only explains."""
from datetime import datetime, timedelta, timezone

import networkx as nx
import pytest

from cycle_arbitration import explain_cycles, select_cycles
from matching_config import UrgencyConfig
from test_bridge_integration import FakeDB
from urgency import (
    apply_urgency,
    effective_levels,
    record_high_use,
    recent_high_users,
    urgency_levels,
)

NOW = datetime(2026, 12, 8, tzinfo=timezone.utc)


def ring(w_ab=0.8, w_bc=0.8, w_ca=0.8):
    G = nx.DiGraph()
    G.add_edge("a", "b", weight=w_ab)
    G.add_edge("b", "c", weight=w_bc)
    G.add_edge("c", "a", weight=w_ca)
    return G


def test_levels_ignore_none_and_junk():
    prefs = [
        {"userId": "a", "normalized": {"urgency": "HIGH"}},
        {"userId": "b", "normalized": {"urgency": "none"}},
        {"userId": "c", "normalized": {"urgency": "ASAP!!!"}},
        {"userId": "d", "normalized": "not a dict"},
    ]
    assert urgency_levels(prefs) == {"a": "high"}


@pytest.mark.parametrize("level,frac", [("low", 0.33), ("medium", 0.67), ("high", 1.0)])
def test_boost_is_at_most_ten_percent(level, frac):
    G = ring()
    apply_urgency(G, {"a": level})
    assert G["a"]["b"]["weight"] == pytest.approx(0.8 * (1 + 0.10 * frac))
    assert G["a"]["b"]["base_weight"] == 0.8
    assert G["b"]["c"]["weight"] == 0.8  # others untouched


def test_boost_is_not_compounded_on_repeat():
    G = ring()
    apply_urgency(G, {"a": "high"})
    apply_urgency(G, {"a": "high"})
    assert G["a"]["b"]["weight"] == pytest.approx(0.88)


def test_unknown_user_or_no_edges_is_ignored():
    G = ring()
    assert apply_urgency(G, {"zzz": "high"}) == {}


def test_urgency_breaks_a_near_tie_in_the_ilp():
    # two 2-cycles compete for x; y's is slightly worse on paper
    G = nx.DiGraph()
    for u, v, w in [("x", "y", .80), ("y", "x", .80), ("x", "z", .81), ("z", "x", .81)]:
        G.add_edge(u, v, weight=w)
    plain, _, _ = select_cycles(G, 2, solver="ilp", log=lambda *_: None)
    assert set(plain[0]) == {"x", "z"}
    apply_urgency(G, {"y": "high"})
    urgent, _, _ = select_cycles(G, 2, solver="ilp", log=lambda *_: None)
    assert set(urgent[0]) == {"x", "y"}


def test_urgency_cannot_beat_a_clearly_better_cycle():
    G = nx.DiGraph()
    for u, v, w in [("x", "y", .60), ("y", "x", .60), ("x", "z", .90), ("z", "x", .90)]:
        G.add_edge(u, v, weight=w)
    apply_urgency(G, {"y": "high"})
    (cycle,), _, _ = select_cycles(G, 2, solver="ilp", log=lambda *_: None)
    assert set(cycle) == {"x", "z"}


def test_urgency_never_creates_a_cycle():
    G = nx.DiGraph()
    G.add_edge("a", "b", weight=0.9)  # no way back
    apply_urgency(G, {"a": "high", "b": "high"})
    cycles, _, _ = select_cycles(G, 3, solver="ilp", log=lambda *_: None)
    assert cycles == []


def test_high_is_rate_limited_to_once_per_window():
    db = FakeDB()
    levels = {"a": "high", "b": "high", "c": "medium"}
    record_high_use(db, ["a"], now=NOW - timedelta(days=10))
    record_high_use(db, ["b"], now=NOW - timedelta(days=45))
    limited = recent_high_users(db, levels, now=NOW)
    assert limited == {"a"}
    eff = effective_levels(levels, limited)
    assert eff == {"a": "medium", "b": "high", "c": "medium"}


def test_rate_limit_ignores_users_without_a_document():
    assert recent_high_users(FakeDB(), {"a": "high"}, now=NOW) == set()


def test_window_is_configurable():
    db = FakeDB()
    record_high_use(db, ["a"], now=NOW - timedelta(days=10))
    cfg = UrgencyConfig(high_cooldown_days=7)
    assert recent_high_users(db, {"a": "high"}, now=NOW, cfg=cfg) == set()


def test_record_high_use_keeps_the_reliability_score():
    db = FakeDB()
    db.collection("reliability").document("a").set({"score": 55})
    record_high_use(db, ["a"], now=NOW)
    doc = db.collections["reliability"]["a"]
    assert doc["score"] == 55 and doc["highUrgencyAt"] == NOW


def test_explainer_sees_one_candidate_and_cannot_change_selection():
    G = ring()
    seen = []

    def explainer(records, context):
        seen.append(records)
        return {"recommended_candidate": 1, "reason": "b needs it",
                "qualitative_factors_considered": ["urgency"],
                "limitations": [], "suggested_adjustment": None,
                "confidence": 0.8}

    cycle = ["a", "b", "c"]
    out = explain_cycles(G, [cycle], {"b": {"urgency": "high"}}, explainer,
                         log=lambda *_: None)
    assert len(seen) == 1 and len(seen[0]) == 1
    assert out[frozenset(cycle)]["reason"] == "b needs it"
    assert out[frozenset(cycle)]["alternatives_considered"] == 0


def test_cycles_without_context_are_not_sent_to_the_ai():
    def explainer(records, context):
        raise AssertionError("should not be called")

    assert explain_cycles(ring(), [["a", "b", "c"]], {}, explainer) == {}


def test_explainer_failure_just_means_no_explanation():
    def explainer(records, context):
        raise RuntimeError("down")

    out = explain_cycles(ring(), [["a", "b", "c"]], {"a": {"urgency": "low"}},
                         explainer, log=lambda *_: None)
    assert out == {}
