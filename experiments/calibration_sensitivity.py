"""Does survey noise change the matching? (fix 9, flaw F16)

    python experiments/calibration_sensitivity.py survey/responses.csv [--boot 200] [--out results/calibration_sensitivity.csv]

1. Calibrate EdgeWeights from the survey (calibrate_weights.py).
2. Bootstrap the respondents: each resample gives another plausible set of
   weights.
3. For each, build the exchange graph on the same synthetic marketplaces and
   run the matcher, then compare with the point-estimate weights and with the
   hand-picked defaults.

Reported per comparison (mean and 5-95% range over bootstrap draws and seeds):
  matched users, edges, and Jaccard overlap of the matched-user set with the
  point-estimate run. A Jaccard near 1 means survey noise barely matters; a
  low one means the weights need more respondents before they can be trusted.

The marketplace is synthetic (experiments/synth.py): this measures how much
the OUTCOME depends on the weights, not whether the weights are right.
"""
import argparse, contextlib, csv, io, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "experiments"))
import calibrate_weights as cw
import firestore_bridge as bridge
from cycle_arbitration import select_cycles
from matching_config import DEFAULT_WEIGHTS
from synth import marketplace

N, SEEDS = 300, range(4)


def run(weights, seed):
    L, P = marketplace(N, seed)
    with contextlib.redirect_stdout(io.StringIO()):
        G = bridge.build_graph(L, P, weights, max_edges_per_buyer=12)
    cycles, _, _ = select_cycles(G, 4, log=lambda *a: None)
    return {u for c in cycles for u in c}, G.number_of_edges()


def pct(vals, q):
    v = sorted(vals)
    return v[int(round(q * (len(v) - 1)))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--boot", type=int, default=200)
    ap.add_argument("--out", default=str(ROOT / "results" / "calibration_sensitivity.csv"))
    a = ap.parse_args()
    rows = cw.read(a.csv)
    point, used, dropped = cw.weights_from_rows(rows)
    samples = cw.bootstrap_weights(rows, a.boot)
    base = {s: run(point, s) for s in SEEDS}
    out = []
    for label, ws in (("bootstrap vs point estimate", samples), ("hand-picked defaults vs point estimate", [DEFAULT_WEIGHTS])):
        jac, matched, edges = [], [], []
        for w in ws:
            for s in SEEDS:
                m, e = run(w, s); bm, _ = base[s]
                u = m | bm
                jac.append(len(m & bm) / len(u) if u else 1.0)
                matched.append(len(m)); edges.append(e)
        out.append(dict(comparison=label, respondents=len(rows), answer_sets_used=used, draws=len(ws),
                        jaccard_mean=round(sum(jac) / len(jac), 3), jaccard_p05=round(pct(jac, .05), 3),
                        matched_mean=round(sum(matched) / len(matched), 1),
                        matched_p05=pct(matched, .05), matched_p95=pct(matched, .95),
                        edges_mean=round(sum(edges) / len(edges)),
                        point_matched_mean=round(sum(len(base[s][0]) for s in SEEDS) / len(SEEDS), 1)))
        print(out[-1], flush=True)
    Path(a.out).parent.mkdir(exist_ok=True)
    with open(a.out, "w", newline="") as f:
        w_ = csv.DictWriter(f, fieldnames=out[0].keys()); w_.writeheader(); w_.writerows(out)


if __name__ == "__main__":
    main()
