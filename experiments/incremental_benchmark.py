"""Fix 8 benchmark: full graph rebuild vs incremental, at several churn rates.

    python experiments/incremental_benchmark.py [--sizes 1000,5000] [--out results/incremental_benchmark.csv]

For each size: build once (cold, cache empty), then apply `churn` fraction of
changes (preferences edited, listings added/removed/edited) and time (a) a
full build_graph and (b) the incremental build from the cached edges. Every
incremental graph is checked equal to the full one. In-memory cache only (no
Firestore), so this times the computation, not the reads.
"""
import argparse, contextlib, csv, io, random, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "experiments"))
import firestore_bridge as bridge
import incremental_graph as ig
from matching_config import DEFAULT_WEIGHTS
from synth import CATS, BRANDS, CONDS, marketplace

K = 12


def quiet(fn, *a, **kw):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **kw)


def mutate(L, P, frac, seed):
    r = random.Random(seed)
    L, P = [dict(l) for l in L], [dict(p) for p in P]
    n = max(1, int(len(P) * frac))
    for i in r.sample(range(len(P)), n):                      # edited preferences
        w = r.choice(CATS)
        P[i]["normalized"] = dict(P[i]["normalized"], item_category=w, desired_item=w)
    for i in r.sample(range(len(L)), n):                      # edited listings
        L[i]["category"] = r.choice(CATS); L[i]["brand"] = r.choice(BRANDS)
    for i in sorted(r.sample(range(len(L)), max(1, n // 2)), reverse=True):
        L.pop(i)                                              # removed listings
    owners = [p["userId"] for p in P]
    for j in range(max(1, n // 2)):                           # new listings
        c = r.choice(CATS)
        L.append({"id": f"new{seed}-{j}", "ownerId": r.choice(owners), "item": c,
                  "category": c, "brand": r.choice(BRANDS), "condition": r.choice(CONDS)})
    return sorted(L, key=lambda l: l["id"]), P


def timed(fn):
    t = time.perf_counter(); out = fn(); return out, time.perf_counter() - t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sizes", default="1000,5000")
    ap.add_argument("--churn", default="0.0,0.005,0.02,0.10")
    ap.add_argument("--out", default=str(ROOT / "results" / "incremental_benchmark.csv"))
    a = ap.parse_args()
    fp = bridge._graph_code_fingerprint()
    cfg = ig.config_signature(DEFAULT_WEIGHTS, K, fp)
    hooks = bridge._incremental_hooks()
    rows = []
    for n in map(int, a.sizes.split(",")):
        L0, P0 = marketplace(n, 1)
        L0 = sorted(L0, key=lambda l: l["id"])
        (e0, cache, _, st0), t_cold = timed(lambda: ig.incremental_edges(L0, P0, None, DEFAULT_WEIGHTS, K, hooks, cfg))
        for frac in map(float, a.churn.split(",")):
            L, P = mutate(L0, P0, frac, 7) if frac else (L0, P0)
            G_full, t_full = timed(lambda: quiet(bridge.build_graph, L, P, DEFAULT_WEIGHTS, max_edges_per_buyer=K))
            def inc():
                e, c, ch, st = ig.incremental_edges(L, P, cache, DEFAULT_WEIGHTS, K, hooks, cfg)
                return quiet(bridge.assemble_graph, L, P, e), st
            (G_inc, st), t_inc = timed(inc)
            ok = ig.graphs_equal(G_full, G_inc)
            rows.append(dict(users=n, churn=frac, full_s=round(t_full, 2), incremental_s=round(t_inc, 2),
                             speedup=round(t_full / max(t_inc, 1e-9), 1), recomputed=st["recomputed"],
                             reused=st["reused"], dirty_listings=st["dirty_listings"], identical=ok))
            print(rows[-1], flush=True)
            assert ok, "incremental graph differs from full rebuild"
    Path(a.out).parent.mkdir(exist_ok=True)
    with open(a.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys()); w.writeheader(); w.writerows(rows)


if __name__ == "__main__":
    main()
