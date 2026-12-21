"""The anti-abuse functions must be wired into the live pipeline, not only
exist as helpers: value guards in matching, mutual handover on new matches,
and farming/ghost adjustments in reliability scoring."""
from datetime import datetime, timedelta, timezone

import networkx as nx

import firestore_bridge as bridge
import reliability as rel
from cycle_arbitration import select_cycles

NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)


def _graph(values):
    """3-cycle a->b->c->a; each buyer receives the next user's listing."""
    G = nx.DiGraph()
    users = ["a", "b", "c"]
    listings = []
    for i, u in enumerate(users):
        lid = f"L{u}"
        lo, hi = values[u]
        listings.append({"id": lid, "valueMin": lo, "valueMax": hi,
                         "aiValueMin": 8, "aiValueMax": 12})
    owner = {"a": "La", "b": "Lb", "c": "Lc"}
    for i, u in enumerate(users):
        seller = users[(i + 1) % 3]
        G.add_edge(u, seller, weight=0.8, listingId=owner[seller])
    return G, listings


def test_colluding_inflated_values_do_not_make_lopsided_cycle_fair():
    # b and c declare 1000 for a RM10 item; a gives a real RM1000-ish item.
    # AI estimate is ~RM10, so declared values are clamped to 1.5x.
    G, listings = _graph({"a": (900, 1100), "b": (900, 1100), "c": (900, 1100)})
    for l in listings[1:]:
        l["aiValueMin"], l["aiValueMax"] = 8, 12
    listings[0]["aiValueMin"], listings[0]["aiValueMax"] = 900, 1100
    imb, ok = bridge.make_value_guards(G, listings)
    cycle = ["a", "b", "c"]
    assert imb(cycle) > 0
    assert ok(cycle) is False  # gap far above 3x is hard-blocked
    cycles, _, _ = select_cycles(G, cycle_ok=ok, imbalance_fn=imb, log=lambda *a: None)
    assert cycles == []


def test_fair_cycle_still_matches():
    G, listings = _graph({"a": (90, 110), "b": (90, 110), "c": (90, 110)})
    for l in listings:
        l["aiValueMin"], l["aiValueMax"] = 90, 110
    imb, ok = bridge.make_value_guards(G, listings)
    cycles, _, _ = select_cycles(G, cycle_ok=ok, imbalance_fn=imb, log=lambda *a: None)
    assert len(cycles) == 1


def test_unknown_value_is_a_warning_not_a_block():
    G, listings = _graph({"a": (0, 0), "b": (0, 0), "c": (0, 0)})
    for l in listings:
        l.pop("aiValueMin"); l.pop("aiValueMax")
    imb, ok = bridge.make_value_guards(G, listings)
    assert ok(["a", "b", "c"]) is True
    assert imb(["a", "b", "c"]) > 0


def test_repeat_partner_credit_halves_and_weekly_cap_applies():
    doc = {}
    cycle = ["a", "b"]
    gains = [rel._adjust_delta(doc, "completed", 5.0, "a", cycle, NOW) for _ in range(6)]
    assert gains[0] == 5.0
    assert gains[1] == 2.5
    assert sum(gains) <= 10.0  # weekly cap
    # a new week resets the cap
    g = rel._adjust_delta(doc, "completed", 5.0, "a", ["a", "z"], NOW + timedelta(days=8))
    assert g == 5.0


def test_six_self_confirmed_swaps_cannot_reach_100():
    doc, score = {}, 70.0
    for i in range(6):
        score += rel._adjust_delta(doc, "completed", 5.0, "a", ["a", "b"], NOW + timedelta(hours=i))
    assert score < 85


def test_ghost_penalty_escalates_and_completion_resets_streak():
    doc = {}
    pens = [rel._adjust_delta(doc, "ghost", -3.0, "a", ["a", "b"], NOW) for _ in range(4)]
    assert pens == [-3.0, -6.0, -12.0, -12.0]
    rel._adjust_delta(doc, "completed", 5.0, "a", ["a", "b"], NOW)
    assert rel._adjust_delta(doc, "ghost", -3.0, "a", ["a", "b"], NOW) == -3.0


def test_new_matches_require_mutual_handover():
    import inspect
    src = inspect.getsource(bridge)
    assert '"requireMutual": True' in src and '"handovers": {}' in src
