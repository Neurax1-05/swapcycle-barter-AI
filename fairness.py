"""Swap fairness, reference implementation (fix 6, flaw F15).

The app computes this in Dart (swapcycle_ui/lib/fairness.dart); this file is
the same formula in Python, and both are tested against the shared vectors in
tests/fairness_vectors.json so they cannot drift apart.

  value(listing)  = (valueMin + valueMax) / 2
  ratio(user)     = value(item received) / value(item given)
  fairness(cycle) = min over users of ratio(user)

A cycle is "balanced" when fairness >= BALANCED_AT. Any missing value makes
the result unknown (None); a number is never invented.
"""

BALANCED_AT = 0.7


def listing_value(listing):
    lo, hi = listing.get("valueMin"), listing.get("valueMax")
    if isinstance(lo, bool) or isinstance(hi, bool):
        return None
    if not isinstance(lo, (int, float)) or not isinstance(hi, (int, float)):
        return None
    if lo < 0 or hi < lo:
        return None
    return (lo + hi) / 2.0


def user_ratios(exchanges, listings_by_id):
    """{uid: received/given}, or None when anything needed is missing.

    exchanges follow the graph: fromUser is the BUYER and receives
    `listingId`, which belongs to toUser (the giver)."""
    received, given = {}, {}
    for e in exchanges:
        v = listing_value(listings_by_id.get(e.get("listingId"), {}))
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


def cycle_fairness(exchanges, listings_by_id):
    r = user_ratios(exchanges, listings_by_id)
    return None if r is None else min(r.values())


def is_balanced(fairness):
    return fairness is not None and fairness >= BALANCED_AT
