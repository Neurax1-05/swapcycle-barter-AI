"""Swap fairness, reference implementation (fix 6, flaw F15 + FYP2 P0.2).

The app computes baseline fairness in Dart (swapcycle_ui/lib/fairness.dart);
this file is the same formula in Python, and both are tested against the shared
vectors in tests/fairness_vectors.json so they cannot drift apart.

  value(listing)  = (valueMin + valueMax) / 2
  ratio(user)     = value(item received) / value(item given)
  fairness(cycle) = min over users of ratio(user)

P0.2 anti-fraud additions:
  * trusted_listing_value(): uses AI-estimated baseline when available and
    clamps user-declared midpoints to [ai_mid / clamp_ratio, ai_mid * clamp_ratio]
    (default 1.5x) so colluding sellers cannot make junk appear valuable.
  * imbalance_penalty(): soft cost subtracted from cycle value for uneven swaps.
  * value_gate_ok(): hard-blocks extreme imbalances (default >3x, i.e.,
    fairness < 1/3) while preserving marketplace liquidity above that line.

A cycle is "balanced" when fairness >= BALANCED_AT. Any missing value makes
the result unknown (None); a number is never invented.
"""

BALANCED_AT = 0.7
DEFAULT_CLAMP_RATIO = 1.5
DEFAULT_HARD_BLOCK_RATIO = 3.0
DEFAULT_IMBALANCE_WEIGHT = 0.5


def listing_value(listing):
    lo, hi = listing.get("valueMin"), listing.get("valueMax")
    if isinstance(lo, bool) or isinstance(hi, bool):
        return None
    if not isinstance(lo, (int, float)) or not isinstance(hi, (int, float)):
        return None
    if lo < 0 or hi < lo:
        return None
    return (lo + hi) / 2.0


def _ai_baseline(listing):
    """Return AI midpoint estimate if stored on the listing."""
    if listing.get("aiValueMin") is not None and listing.get("aiValueMax") is not None:
        return listing_value({
            "valueMin": listing.get("aiValueMin"),
            "valueMax": listing.get("aiValueMax"),
        })
    if listing.get("valueSource") == "ai":
        return listing_value(listing)
    return None


def trusted_listing_value(listing, clamp_ratio=DEFAULT_CLAMP_RATIO):
    """Anti-fraud listing value (RM) used for fairness checks and matching.

    - Zero or invalid declared values return None (treated as unknown/warning).
    - If an AI baseline exists, user-declared values are clamped to
      [ai_mid / clamp_ratio, ai_mid * clamp_ratio].
    - If only an AI estimate exists, that AI midpoint is used.
    """
    if not isinstance(listing, dict):
        return None
    declared = listing_value(listing)
    if declared is not None and declared <= 0:
        declared = None
    ai_mid = _ai_baseline(listing)
    if ai_mid is not None and ai_mid <= 0:
        ai_mid = None

    if ai_mid is not None and declared is not None:
        lo = ai_mid / clamp_ratio
        hi = ai_mid * clamp_ratio
        return max(lo, min(hi, declared))
    if ai_mid is not None:
        return ai_mid
    return declared


def user_ratios(exchanges, listings_by_id, value_fn=listing_value):
    """{uid: received/given}, or None when anything needed is missing.

    exchanges follow the graph: fromUser is the BUYER and receives
    `listingId`, which belongs to toUser (the giver)."""
    received, given = {}, {}
    for e in exchanges:
        v = value_fn(listings_by_id.get(e.get("listingId"), {}))
        if v is None:
            return None
        received[e.get("fromUser")] = v
        given[e.get("toUser")] = v
    ratios = {}
    for uid, rec in received.items():
        gave = given.get(uid)
        if gave is None or gave <= 0:
            return None
        ratios[uid] = rec / gave
    return ratios or None


def trusted_user_ratios(exchanges, listings_by_id, clamp_ratio=DEFAULT_CLAMP_RATIO):
    return user_ratios(
        exchanges,
        listings_by_id,
        value_fn=lambda l: trusted_listing_value(l, clamp_ratio=clamp_ratio),
    )


def cycle_fairness(exchanges, listings_by_id, value_fn=listing_value):
    r = user_ratios(exchanges, listings_by_id, value_fn=value_fn)
    return None if r is None else min(r.values())


def trusted_cycle_fairness(exchanges, listings_by_id, clamp_ratio=DEFAULT_CLAMP_RATIO):
    return cycle_fairness(
        exchanges,
        listings_by_id,
        value_fn=lambda l: trusted_listing_value(l, clamp_ratio=clamp_ratio),
    )


def is_balanced(fairness):
    return fairness is not None and fairness >= BALANCED_AT


def imbalance_penalty(
    fairness,
    weight=DEFAULT_IMBALANCE_WEIGHT,
    unknown_penalty=0.15,
):
    """Soft cost subtracted from cycle value so fairer cycles beat lopsided ones.

    - fairness == 1.0 -> 0.0 penalty
    - fairness < 1.0  -> weight * (1.0 - fairness)
    - unknown (None)  -> small non-zero penalty (`unknown_penalty`) so valued,
                         fair swaps are preferred over unvalued ones.
    """
    if fairness is None:
        return unknown_penalty
    return weight * max(0.0, 1.0 - min(1.0, float(fairness)))


def value_gate_ok(
    exchanges,
    listings_by_id,
    hard_block_ratio=DEFAULT_HARD_BLOCK_RATIO,
    clamp_ratio=DEFAULT_CLAMP_RATIO,
    allow_unknown=True,
):
    """True unless a participant receives less than 1 / hard_block_ratio of
    what they give (using AI-clamped trusted values)."""
    f = trusted_cycle_fairness(exchanges, listings_by_id, clamp_ratio=clamp_ratio)
    if f is None:
        return allow_unknown
    return f >= (1.0 / hard_block_ratio) - 1e-9
