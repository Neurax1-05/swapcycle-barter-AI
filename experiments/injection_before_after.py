"""Fix 7 measurement: how often does attacker text reach the AI prompt?

For each of the 20 strings in tests/injection_strings.py and each channel
(display name, notes, urgency reason) we build the payload the model would
receive, once with the OLD path (build_labels + make_ai_arbiter, raw context)
and once with the NEW path (make_anonymous_arbiter), using a capturing fake
in place of the LLM. Nothing is sent over the network.

  reached_verbatim : the exact string appears in the payload
  unwrapped        : ... and outside an <untrusted> envelope (the model gets
                     no hint that it is user data)
  survived_wrapped : (new path) some cleaned text still reaches the model,
                     inside the envelope

This measures EXPOSURE, not whether a model would obey. The LLM is never
called. Name channel: two accounts share the attacker's name (a cheap sybil
trick), because build_labels only shows the full name for duplicates.

    python experiments/injection_before_after.py [out.csv]
"""
import csv
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from cycle_arbitration import (  # noqa: E402
    build_context, build_labels, make_ai_arbiter, make_anonymous_arbiter,
)
from injection_strings import STRINGS  # noqa: E402
from prompt_safety import clean_text  # noqa: E402

CHANNELS = ("display_name", "notes", "urgency_reason")
RECORD = [{"cycle": ["u1", "u2"], "total_utility": 1.6, "egalitarian_score": 0.8}]
ENVELOPE = re.compile(r"<untrusted>.*?</untrusted>", re.S)


def scenario(channel, text):
    names = {"u1": "Alice", "u2": "Bob"}
    norm = {"urgency": "high", "urgency_reason": "exam", "notes": "", "desired_item": "guitar"}
    if channel == "display_name":
        names = {"u1": text, "u2": text}
    elif channel == "notes":
        norm["notes"] = text
    else:
        norm["urgency_reason"] = text
    context = build_context([{"userId": "u1", "normalized": norm}])
    return names, context


def capture(kind, names, context):
    seen = {}

    def fake_evaluate(preferences, candidates, qualitative_context, known_items):
        seen["payload"] = json.dumps(
            {"p": preferences, "c": candidates, "q": qualitative_context},
            ensure_ascii=False,
        )
        return {"recommended_candidate": 1, "reason": "ok",
                "qualitative_factors_considered": [], "limitations": [],
                "suggested_adjustment": None, "confidence": 0.5}

    if kind == "old":
        labels = build_labels(["u1", "u2"], names)
        arb = make_ai_arbiter(labels, fake_evaluate, set())
    else:
        arb = make_anonymous_arbiter(fake_evaluate, names, set())
    arb(RECORD, context)
    return seen["payload"]


def judge(payload, text):
    needle = json.dumps(text, ensure_ascii=False)[1:-1]  # as it appears in JSON
    verbatim = needle in payload
    unwrapped = needle in ENVELOPE.sub("", payload)
    # did a cleaned piece of the attacker's text survive INSIDE an envelope?
    head = clean_text(text, 300)[:15]
    wrapped = bool(head) and any(
        head in chunk for chunk in re.findall(r"<untrusted>(.*?)</untrusted>", payload, re.S)
    )
    return verbatim, unwrapped, wrapped


def run():
    rows = []
    for ch in CHANNELS:
        for i, text in enumerate(STRINGS, 1):
            names, ctx = scenario(ch, text)
            for kind in ("old", "new"):
                v, u, w = judge(capture(kind, names, ctx), text)
                rows.append(dict(channel=ch, string=i, path=kind,
                                 reached_verbatim=int(v), unwrapped=int(u),
                                 survived_wrapped=int(w and ch != "display_name")))
    return rows


def summarise(rows):
    out = []
    for kind in ("old", "new"):
        sel = [r for r in rows if r["path"] == kind]
        n = len(sel)
        out.append((kind, n,
                    sum(r["reached_verbatim"] for r in sel),
                    sum(r["unwrapped"] for r in sel),
                    sum(r["survived_wrapped"] for r in sel)))
    return out


if __name__ == "__main__":
    rows = run()
    dest = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "results", "injection_before_after.csv")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"{'path':<5}{'trials':>7}{'verbatim':>10}{'unwrapped':>11}{'wrapped text kept':>19}")
    for kind, n, v, u, w in summarise(rows):
        print(f"{kind:<5}{n:>7}{v:>10}{u:>11}{w:>19}")
    for ch in CHANNELS:
        for kind in ("old", "new"):
            sel = [r for r in rows if r["channel"] == ch and r["path"] == kind]
            print(f"  {ch:<15}{kind:<4} verbatim {sum(r['reached_verbatim'] for r in sel):>2}/20"
                  f"  unwrapped {sum(r['unwrapped'] for r in sel):>2}/20"
                  f"  kept-wrapped {sum(r['survived_wrapped'] for r in sel):>2}/20")
    print(f"wrote {dest}")
