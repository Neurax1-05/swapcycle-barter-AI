"""Incremental exchange-graph build (fix 8, flaws F11/F13).

A full build scores every preference against every plausible listing on every
run (26 s at 5,000 users). Between two runs almost nothing changes, so the
edges of a buyer are cached and only buyers that a change can affect are
recomputed. The result is EXACTLY the graph a full rebuild gives (same edges,
weights, attributes and insertion order); tests/test_incremental_graph.py
checks this on random sequences of changes.

A buyer is recomputed when
  1. their preference changed (or they are new),
  2. one of their cached edges points at a listing that changed or vanished,
  3. a new or changed listing from a seller they already have an edge to
     would replace or tie with it.
A new or changed listing from a NEW seller that beats the buyer's worst
cached edge is simply merged into their top-k (exact, no rescoring). Which
buyers a listing can reach is found with ONE edge-weight call per (dirty
listing, candidate buyer), the candidates coming from an inverted index over
preferences. `listings` must be sorted by id (ties go to the first listing).

The cache lives in backend-only Firestore docs (graphCache/*), sharded so a
run reads about 2 x SHARDS documents instead of one per user. It is keyed by
a fingerprint of the weights AND the source of the scoring code, so changing
either invalidates it and the next run does one full rebuild.

Write order is buyers -> listings -> meta. A crash part-way can then only
leave the cache looking OLDER than the data (extra recomputation), never
newer (missed updates).
"""
import hashlib
import inspect
import json
import os
from dataclasses import dataclass, asdict
from datetime import datetime, timezone

CACHE_VERSION = 1
COLLECTION = "graphCache"
SHARDS = int(os.getenv("SWAP_GRAPH_SHARDS", "64"))


# ------------------------------------------------------------------
# signatures
# ------------------------------------------------------------------
def _h(obj):
    return hashlib.sha1(
        json.dumps(obj, sort_keys=True, default=str).encode()
    ).hexdigest()[:16]


def pref_signature(preference):
    return _h(preference.get("normalized"))


def listing_signature(listing):
    return _h({k: v for k, v in listing.items() if k != "id"})


def config_signature(w, max_edges, code_fingerprint):
    return _h(
        {"v": CACHE_VERSION, "w": asdict(w), "k": max_edges,
         "code": code_fingerprint}
    )


def code_fingerprint(*functions):
    """Hash of the source of the scoring functions, or None if unavailable
    (then the caller must not use the cache)."""
    try:
        return hashlib.sha1(
            "\n".join(inspect.getsource(f) for f in functions).encode()
        ).hexdigest()[:16]
    except (OSError, TypeError):
        return None


# ------------------------------------------------------------------
# hooks into firestore_bridge (kept as parameters to avoid a cycle)
# ------------------------------------------------------------------
@dataclass
class Hooks:
    buyer_edges: callable      # (pref, listings, index, w, use_index, k) -> list|None
    edge_weight: callable      # (normalized, listing, w) -> float
    build_index: callable      # (listings) -> index
    candidate_ids: callable    # (normalized, index, n, w) -> set|None
    tokens: callable           # (text) -> set
    listing_tokens: callable   # (listing) -> set
    tiebreak: callable         # (buyer, seller) -> sortable


def empty_cache(config=""):
    return {"config": config, "buyers": {}, "listings": {}}


# ------------------------------------------------------------------
# reverse index: which buyers could a listing reach?
# ------------------------------------------------------------------
def _buyer_index(buyers, hooks, w):
    """{category: {uid}}, {token: {uid}}, {uid scanned against everything}.
    Mirrors firestore_bridge._candidate_listing_ids from the buyer side."""
    by_cat, by_tok, always = {}, {}, set()
    for uid, norm in buyers.items():
        if hooks.candidate_ids(norm, ({}, {}), 0, w) is None:
            always.add(uid)
            continue
        cat = str(norm.get("item_category", "")).strip().lower()
        if cat:
            by_cat.setdefault(cat, set()).add(uid)
        keywords = norm.get("keywords", [])
        phrases = [str(norm.get("desired_item", ""))]
        phrases += [str(k) for k in keywords]
        for phrase in phrases:
            for tok in hooks.tokens(phrase):
                by_tok.setdefault(tok, set()).add(uid)
    return by_cat, by_tok, always


def _buyers_for_listing(listing, bindex, hooks):
    by_cat, by_tok, always = bindex
    found = set(always)
    found |= by_cat.get(str(listing.get("category", "")).strip().lower(), set())
    for t in hooks.listing_tokens(listing):
        # listing token t is hit by a buyer token `tok` when
        # t in {tok, tok + "s", tok + "es"}
        found |= by_tok.get(t, set())
        if t.endswith("s"):
            found |= by_tok.get(t[:-1], set())
        if t.endswith("es"):
            found |= by_tok.get(t[:-2], set())
    return found


# ------------------------------------------------------------------
# the incremental build
# ------------------------------------------------------------------
def incremental_edges(listings, preferences, cache, w, max_edges, hooks, config):
    """-> (edges_by_buyer, new_cache, changed, stats).

    edges_by_buyer matches what a full build produces. `changed` lists what
    differs from the old cache, for writing back only the touched shards."""
    prev = cache if cache and cache.get("config") == config else empty_cache(config)
    full = prev is not cache

    cur_l = {l["id"]: listing_signature(l) for l in listings}
    by_id = {l["id"]: l for l in listings}
    new_or_changed = {i for i, sig in cur_l.items() if prev["listings"].get(i) != sig}
    removed = set(prev["listings"]) - set(cur_l)
    dirty = new_or_changed | removed

    prefs = {p["userId"]: p for p in preferences}
    recompute = set()
    merges = {}   # uid -> {seller: (weight, listing)} to merge into the top-k
    reasons = {"pref": 0, "edge_listing": 0, "new_edge": 0, "merged": 0}

    for uid, p in prefs.items():
        c = prev["buyers"].get(uid)
        if c is None or c["sig"] != pref_signature(p):
            recompute.add(uid)
            reasons["pref"] += 1
        elif any(e[1] in dirty for e in c["edges"]):
            recompute.add(uid)
            reasons["edge_listing"] += 1

    # new / changed listings that might enter a reused buyer's top-k
    reused = {
        uid: p["normalized"] for uid, p in prefs.items()
        if uid not in recompute and isinstance(p.get("normalized"), dict)
    }
    if reused and new_or_changed:
        bindex = _buyer_index(reused, hooks, w)
        # sorted: on equal weights the first listing in id order wins, as in
        # a full scan of the (id-sorted) listings
        for lid in sorted(new_or_changed):
            listing = by_id[lid]
            seller = listing.get("ownerId", "")
            if not seller:
                continue
            for uid in _buyers_for_listing(listing, bindex, hooks):
                if uid in recompute or uid == seller:
                    continue
                wt = hooks.edge_weight(reused[uid], listing, w)
                if wt < w.threshold:
                    continue
                edges = prev["buyers"][uid]["edges"]
                if not max_edges:
                    # unsorted, unbounded edge list: cheapest exact answer
                    recompute.add(uid)
                    reasons["new_edge"] += 1
                    continue
                if any(e[0] == seller for e in edges):
                    # would replace or tie with an existing edge to this seller
                    recompute.add(uid)
                    reasons["new_edge"] += 1
                    continue
                if len(edges) >= max_edges:
                    worst = edges[-1]
                    if not (-wt, hooks.tiebreak(uid, seller)) < (
                        -worst[2], hooks.tiebreak(uid, worst[0])
                    ):
                        continue  # cannot enter the top-k
                slot = merges.setdefault(uid, {})
                if seller not in slot or wt > slot[seller][0]:
                    slot[seller] = (wt, listing)

    index = hooks.build_index(listings) if recompute else None
    edges_by_buyer, buyers = {}, {}
    for pref in preferences:
        uid = pref["userId"]
        if uid in recompute:
            edges = hooks.buyer_edges(pref, listings, index, w, True, max_edges)
            if edges is None:
                continue
            buyers[uid] = {
                "sig": pref_signature(pref),
                "edges": [[s, l.get("id", ""), wt] for s, wt, l in edges],
            }
            edges_by_buyer[uid] = edges
        else:
            c = prev["buyers"][uid]
            edges = [(s, wt, by_id[lid]) for s, lid, wt in c["edges"]]
            if uid in merges:
                # exact: the sellers added are not among the cached ones, so
                # the new top-k is the best k of cached + added
                edges += [(sel, wt, l) for sel, (wt, l) in merges[uid].items()]
                edges.sort(key=lambda e: (-e[1], hooks.tiebreak(uid, e[0])))
                edges = edges[:max_edges]
                buyers[uid] = {
                    "sig": c["sig"],
                    "edges": [[s, l.get("id", ""), wt] for s, wt, l in edges],
                }
                reasons["merged"] += 1
            else:
                buyers[uid] = c
            edges_by_buyer[uid] = edges

    new_cache = {"config": config, "buyers": buyers, "listings": cur_l}
    changed = {
        "all": full,
        "buyers": recompute | set(merges) | (set(prev["buyers"]) - set(buyers)),
        "listings": dirty,
    }
    stats = {
        "buyers": len(prefs), "recomputed": len(recompute),
        "reused": len(prefs) - len(recompute) - len(merges),
        "dirty_listings": len(dirty), "full_rebuild": full, **reasons,
    }
    return edges_by_buyer, new_cache, changed, stats


# ------------------------------------------------------------------
# graph equality (used by the optional self-check)
# ------------------------------------------------------------------
def graph_signature(G):
    return (
        list(G.nodes()),
        [(u, v, tuple(sorted(d.items()))) for u, v, d in G.edges(data=True)],
    )


def graphs_equal(a, b):
    return graph_signature(a) == graph_signature(b)


# ------------------------------------------------------------------
# Firestore persistence (sharded, backend-only)
# ------------------------------------------------------------------
def shard_of(key, shards=None):
    shards = shards or SHARDS
    return int(hashlib.sha1(str(key).encode()).hexdigest()[:8], 16) % shards


def load_cache(db, shards=None):
    """Whole cache from Firestore, or None when absent / unusable."""
    shards = shards or SHARDS
    coll = db.collection(COLLECTION)
    meta = coll.document("meta").get()
    if not meta.exists:
        return None
    m = meta.to_dict() or {}
    if m.get("version") != CACHE_VERSION or m.get("shards") != shards:
        return None
    cache = empty_cache(m.get("config", ""))
    for i in range(shards):
        snap = coll.document(f"b{i}").get()
        if snap.exists:
            cache["buyers"].update((snap.to_dict() or {}).get("buyers", {}))
        snap = coll.document(f"l{i}").get()
        if snap.exists:
            cache["listings"].update((snap.to_dict() or {}).get("listings", {}))
    return cache


def save_cache(db, cache, changed, shards=None, now=None):
    """Write back only the touched shards (everything after a full rebuild).
    Order: buyer shards, listing shards, meta (see module docstring)."""
    shards = shards or SHARDS
    coll = db.collection(COLLECTION)
    if changed.get("all"):
        b_shards = set(range(shards))
        l_shards = set(range(shards))
    else:
        b_shards = {shard_of(u, shards) for u in changed["buyers"]}
        l_shards = {shard_of(i, shards) for i in changed["listings"]}
    buyers_by, listings_by = {}, {}
    for uid, c in cache["buyers"].items():
        s = shard_of(uid, shards)
        if s in b_shards:
            buyers_by.setdefault(s, {})[uid] = c
    for lid, sig in cache["listings"].items():
        s = shard_of(lid, shards)
        if s in l_shards:
            listings_by.setdefault(s, {})[lid] = sig
    for s in sorted(b_shards):
        coll.document(f"b{s}").set({"buyers": buyers_by.get(s, {})})
    for s in sorted(l_shards):
        coll.document(f"l{s}").set({"listings": listings_by.get(s, {})})
    coll.document("meta").set({
        "version": CACHE_VERSION, "shards": shards,
        "config": cache["config"],
        "updatedAt": now or datetime.now(timezone.utc),
    })
    return len(b_shards) + len(l_shards) + 1
