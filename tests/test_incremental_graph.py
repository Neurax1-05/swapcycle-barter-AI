"""Fix 8: the incremental graph must equal a full rebuild, always."""
import contextlib
import io
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "experiments"))

import firestore_bridge as bridge
import incremental_graph as ig
from matching_config import DEFAULT_WEIGHTS
from synth import CATS, BRANDS, CONDS, marketplace
from test_bridge_integration import FakeDB


def quiet(fn, *a, **kw):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **kw)


def full(L, P, k):
    return quiet(bridge.build_graph, L, P, DEFAULT_WEIGHTS, max_edges_per_buyer=k)


def incr(L, P, k, cache):
    """-> graph, new_cache, stats (cache=None means first run)."""
    fp = bridge._graph_code_fingerprint()
    cfg = ig.config_signature(DEFAULT_WEIGHTS, k, fp)
    edges, new_cache, changed, stats = ig.incremental_edges(
        L, P, cache, DEFAULT_WEIGHTS, k, bridge._incremental_hooks(), cfg)
    G = quiet(bridge.assemble_graph, L, P, edges)
    return G, new_cache, changed, stats


def snapshot(L, P):
    return sorted(L, key=lambda l: l["id"]), list(P)


def new_pref(r, uid):
    w = r.choice(CATS)
    return {"userId": uid, "normalized": {
        "desired_item": r.choice([w, f"acoustic {w}", ""]),
        "item_category": w if r.random() < 0.85 else r.choice(CATS),
        "keywords": r.sample(CATS, r.randint(0, 2)),
        "acceptable_brands": r.sample(BRANDS, r.randint(0, 2)),
        "minimum_condition": r.choice(["any", "fair", "good", "like new"]),
        "flexibility": round(r.random(), 2)}}


def new_listing(r, lid, owner):
    c = r.choice(CATS)
    return {"id": lid, "ownerId": owner, "item": f"{r.choice(['red', 'used', ''])} {c}".strip(),
            "category": c, "brand": r.choice(BRANDS), "condition": r.choice(CONDS)}


def churn(r, L, P, counter):
    """Apply a random batch of changes in place."""
    for _ in range(r.randint(1, 8)):
        op = r.choice(["pref", "pref", "newlist", "dellist", "editlist",
                       "adduser", "deluser", "samecat"])
        users = [p["userId"] for p in P]
        if op == "pref" and P:
            i = r.randrange(len(P))
            P[i] = new_pref(r, P[i]["userId"])
        elif op == "newlist" and users:
            counter[0] += 1
            L.append(new_listing(r, f"x{counter[0]}", r.choice(users)))
        elif op == "samecat" and L and users:   # a rival listing from an existing seller
            counter[0] += 1
            base = r.choice(L)
            twin = dict(base, id=f"x{counter[0]}")
            L.append(twin)
        elif op == "dellist" and len(L) > 5:
            L.pop(r.randrange(len(L)))
        elif op == "editlist" and L:
            l = r.choice(L)
            l["category"] = r.choice(CATS)
            l["brand"] = r.choice(BRANDS)
        elif op == "adduser":
            counter[0] += 1
            uid = f"n{counter[0]}"
            P.append(new_pref(r, uid))
            L.append(new_listing(r, f"x{counter[0]}", uid))
        elif op == "deluser" and len(P) > 10:
            P.pop(r.randrange(len(P)))


@pytest.mark.parametrize("k", [None, 3, 12])
@pytest.mark.parametrize("seed", range(4))
def test_incremental_equals_full_rebuild_under_random_churn(seed, k):
    r = random.Random(seed * 100 + (k or 0))
    L, P = marketplace(120, seed)
    L, P = list(L), list(P)
    counter = [0]
    cache = None
    for step in range(10):
        Ls, Ps = snapshot(L, P)
        G, cache, _, stats = incr(Ls, Ps, k, cache)
        assert ig.graphs_equal(G, full(Ls, Ps, k)), (seed, k, step, stats)
        churn(r, L, P, counter)


def test_second_run_with_no_change_recomputes_nobody():
    L, P = snapshot(*marketplace(100, 7))
    _, cache, _, first = incr(L, P, 12, None)
    assert first["full_rebuild"] and first["recomputed"] == 100
    G, cache2, changed, second = incr(L, P, 12, cache)
    assert second["recomputed"] == 0 and second["reused"] == 100
    assert not changed["buyers"] and not changed["listings"]
    assert ig.graphs_equal(G, full(L, P, 12))


def test_one_changed_preference_recomputes_only_that_buyer():
    L, P = snapshot(*marketplace(100, 7))
    _, cache, _, _ = incr(L, P, 12, None)
    P[5] = new_pref(random.Random(1), P[5]["userId"])
    G, _, changed, st = incr(L, P, 12, cache)
    assert st["recomputed"] == 1 and changed["buyers"] == {P[5]["userId"]}
    assert ig.graphs_equal(G, full(L, P, 12))


def test_removed_listing_recomputes_buyers_pointing_at_it():
    L, P = snapshot(*marketplace(100, 7))
    G0, cache, _, _ = incr(L, P, 12, None)
    victim = next(d["listingId"] for _, _, d in G0.edges(data=True))
    L2 = [l for l in L if l["id"] != victim]
    G, _, _, st = incr(L2, P, 12, cache)
    assert st["edge_listing"] >= 1
    assert all(d["listingId"] != victim for _, _, d in G.edges(data=True))
    assert ig.graphs_equal(G, full(L2, P, 12))


def test_new_listing_that_beats_a_buyers_worst_edge_is_picked_up():
    L, P = snapshot(*marketplace(100, 7))
    _, cache, _, _ = incr(L, P, 3, None)
    buyer = P[0]
    want = buyer["normalized"]["item_category"]
    owner = P[1]["userId"] if P[1]["userId"] != buyer["userId"] else P[2]["userId"]
    L2 = L + [{"id": "zz-new", "ownerId": owner, "item": f"{want}",
               "category": want, "brand": "", "condition": "new"}]
    G, _, _, st = incr(sorted(L2, key=lambda l: l["id"]), P, 3, cache)
    assert ig.graphs_equal(G, full(sorted(L2, key=lambda l: l["id"]), P, 3))


def test_weak_new_listing_does_not_force_a_recompute():
    L, P = snapshot(*marketplace(100, 7))
    _, cache, _, _ = incr(L, P, 3, None)
    junk = {"id": "zz-junk", "ownerId": P[0]["userId"], "item": "zzz qqq",
            "category": "other", "brand": "", "condition": "poor"}
    L2 = sorted(L + [junk], key=lambda l: l["id"])
    G, _, _, st = incr(L2, P, 3, cache)
    assert st["new_edge"] == 0 and st["recomputed"] == 0
    assert ig.graphs_equal(G, full(L2, P, 3))


def test_changed_weights_or_scoring_code_invalidate_the_cache():
    L, P = snapshot(*marketplace(60, 3))
    _, cache, _, _ = incr(L, P, 12, None)
    other = ig.config_signature(DEFAULT_WEIGHTS, 12, "different-code")
    _, _, changed, st = ig.incremental_edges(
        L, P, cache, DEFAULT_WEIGHTS, 12, bridge._incremental_hooks(), other)
    assert st["full_rebuild"] and st["recomputed"] == 60 and changed["all"]


def test_fingerprint_exists_and_is_stable():
    a, b = bridge._graph_code_fingerprint(), bridge._graph_code_fingerprint()
    assert a and a == b


# ---- Firestore persistence ------------------------------------------------
def test_cache_roundtrips_through_sharded_docs():
    L, P = snapshot(*marketplace(80, 2))
    _, cache, changed, _ = incr(L, P, 12, None)
    db = FakeDB()
    writes = ig.save_cache(db, cache, changed, shards=8)
    assert writes == 8 + 8 + 1
    loaded = ig.load_cache(db, shards=8)
    assert loaded == cache


def test_only_touched_shards_are_rewritten():
    L, P = snapshot(*marketplace(200, 2))
    _, cache, changed, _ = incr(L, P, 12, None)
    db = FakeDB()
    ig.save_cache(db, cache, changed, shards=16)
    P[3] = new_pref(random.Random(9), P[3]["userId"])
    _, cache2, changed2, st = incr(L, P, 12, cache)
    writes = ig.save_cache(db, cache2, changed2, shards=16)
    assert writes <= 1 + st["recomputed"] + len(changed2["listings"]) + 1
    assert ig.load_cache(db, shards=16) == cache2


def test_shard_count_change_discards_the_cache():
    L, P = snapshot(*marketplace(40, 2))
    _, cache, changed, _ = incr(L, P, 12, None)
    db = FakeDB()
    ig.save_cache(db, cache, changed, shards=8)
    assert ig.load_cache(db, shards=16) is None
    assert ig.load_cache(FakeDB(), shards=8) is None


# ---- bridge wiring ---------------------------------------------------------
def test_build_graph_cached_matches_build_graph_and_persists(monkeypatch):
    L, P = snapshot(*marketplace(80, 5))
    db = FakeDB()
    G1 = quiet(bridge.build_graph_cached, db, L, P, DEFAULT_WEIGHTS, 12)
    assert ig.graphs_equal(G1, full(L, P, 12))
    assert db.collections["graphCache"]["meta"]["config"]
    # second run reads the cache back and still agrees
    P[0] = new_pref(random.Random(4), P[0]["userId"])
    G2 = quiet(bridge.build_graph_cached, db, L, P, DEFAULT_WEIGHTS, 12)
    assert ig.graphs_equal(G2, full(L, P, 12))


def test_dry_run_does_not_write_the_cache():
    L, P = snapshot(*marketplace(30, 5))
    db = FakeDB()
    quiet(bridge.build_graph_cached, db, L, P, DEFAULT_WEIGHTS, 12, persist=False)
    assert "graphCache" not in db.collections or not db.collections["graphCache"]


def test_switch_off_uses_the_full_build(monkeypatch):
    monkeypatch.setenv("SWAP_INCREMENTAL", "off")
    L, P = snapshot(*marketplace(30, 5))
    db = FakeDB()
    G = quiet(bridge.build_graph_cached, db, L, P, DEFAULT_WEIGHTS, 12)
    assert ig.graphs_equal(G, full(L, P, 12))
    assert not db.collections.get("graphCache")


def test_unreadable_cache_falls_back_to_full_rebuild(monkeypatch):
    L, P = snapshot(*marketplace(30, 5))
    monkeypatch.setattr(bridge, "load_cache", lambda db: (_ for _ in ()).throw(RuntimeError("boom")))
    G = quiet(bridge.build_graph_cached, FakeDB(), L, P, DEFAULT_WEIGHTS, 12)
    assert ig.graphs_equal(G, full(L, P, 12))


def test_duplicate_users_fall_back_to_the_full_build():
    L, P = snapshot(*marketplace(30, 5))
    P = P + [P[0]]
    db = FakeDB()
    G = quiet(bridge.build_graph_cached, db, L, P, DEFAULT_WEIGHTS, 12)
    assert ig.graphs_equal(G, full(L, P, 12)) and not db.collections.get("graphCache")


def test_verify_mode_repairs_a_corrupted_cache():
    L, P = snapshot(*marketplace(60, 5))
    db = FakeDB()
    quiet(bridge.build_graph_cached, db, L, P, DEFAULT_WEIGHTS, 12)
    cache = ig.load_cache(db)
    uid = P[0]["userId"]
    cache["buyers"][uid]["edges"] = []          # poisoned: pretends no edges
    G = quiet(bridge.build_graph_cached, db, L, P, DEFAULT_WEIGHTS, 12,
              cache=cache, verify=True)
    assert ig.graphs_equal(G, full(L, P, 12))


def test_new_listing_from_a_new_seller_is_merged_without_recomputing():
    L, P = snapshot(*marketplace(150, 11))
    G0, cache, _, _ = incr(L, P, 3, None)
    # a perfect-match listing for P[0], owned by someone with no edge from P[0]
    buyer = P[0]
    have = set(G0.successors(buyer["userId"])) | {buyer["userId"]}
    owner = next(p["userId"] for p in P if p["userId"] not in have)
    want = buyer["normalized"]["item_category"]
    L2 = sorted(L + [{"id": "zz-perfect", "ownerId": owner, "item": want,
                      "category": want, "brand": "", "condition": "new"}],
                key=lambda l: l["id"])
    G, new_cache, changed, st = incr(L2, P, 3, cache)
    assert st["merged"] >= 1 and st["new_edge"] == 0
    assert ig.graphs_equal(G, full(L2, P, 3))
    # every merged cache entry is what a recompute would have stored
    _, fresh, _, _ = incr(L2, P, 3, None)
    assert new_cache["buyers"] == fresh["buyers"]


# ---- superseding old preferences ------------------------------------------
def _prefs_db(rows):
    db = FakeDB()
    for r in rows:
        db.collection("preferences").document(r["id"]).set(dict(r))
    return db


def test_only_the_latest_processed_preference_per_user_survives():
    rows = [
        {"id": "p1", "userId": "a", "status": "processed", "submittedAt": 1},
        {"id": "p2", "userId": "a", "status": "processed", "submittedAt": 3},
        {"id": "p3", "userId": "a", "status": "processed", "submittedAt": 2},
        {"id": "p4", "userId": "b", "status": "processed", "submittedAt": 1},
    ]
    db = _prefs_db(rows)
    n = quiet(bridge.supersede_old_preferences, db, rows)
    docs = db.collections["preferences"]
    assert n == 2
    assert docs["p2"]["status"] == "processed" and docs["p4"]["status"] == "processed"
    assert docs["p1"]["status"] == "superseded" and docs["p3"]["status"] == "superseded"


def test_supersede_is_idempotent_and_batches():
    rows = [{"id": f"p{i}", "userId": "a", "status": "processed", "submittedAt": i}
            for i in range(1000)]
    db = _prefs_db(rows)
    assert quiet(bridge.supersede_old_preferences, db, rows, 400) == 999
    live = [r for r in db.collections["preferences"].values() if r["status"] == "processed"]
    assert len(live) == 1 and live[0]["submittedAt"] == 999
    assert quiet(bridge.supersede_old_preferences, db, [dict(live[0], id="p999")]) == 0


def test_dry_run_does_not_supersede(monkeypatch):
    # the pipeline guards the call with `if not dry_run`
    import inspect
    src = inspect.getsource(bridge._run_matching_once)
    assert "if not dry_run:\n        try:\n            superseded" in src
