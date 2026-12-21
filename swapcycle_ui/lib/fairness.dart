// Swap fairness (fix 6). Same formula as fairness.py in the repo root; both
// are tested against tests/fairness_vectors.json so they cannot drift.
//
//   value(listing)  = (valueMin + valueMax) / 2
//   ratio(user)     = value(item received) / value(item given)
//   fairness(cycle) = min over users of ratio(user)
//
// A missing or invalid value makes the result unknown (null): a number is
// never invented.

const double kBalancedAt = 0.7;
const double kValueClampRatio = 1.5;

double? listingValue(Map<String, dynamic>? listing) {
  if (listing == null) return null;
  final lo = listing['valueMin'];
  final hi = listing['valueMax'];
  if (lo is! num || hi is! num) return null;
  if (lo < 0 || hi < lo) return null;
  return (lo + hi) / 2.0;
}

/// Anti-fraud listing value (mirrors fairness.py `trusted_listing_value`).
/// Uses AI baseline if present and clamps user-declared value to
/// [aiMid / clampRatio, aiMid * clampRatio]. Zero/invalid values return null.
double? trustedListingValue(
  Map<String, dynamic>? listing, {
  double clampRatio = kValueClampRatio,
}) {
  if (listing == null) return null;
  double? declared = listingValue(listing);
  if (declared != null && declared <= 0) declared = null;
  double? aiMid;
  if (listing['aiValueMin'] != null && listing['aiValueMax'] != null) {
    aiMid = listingValue({
      'valueMin': listing['aiValueMin'],
      'valueMax': listing['aiValueMax'],
    });
  } else if (listing['valueSource'] == 'ai') {
    aiMid = listingValue(listing);
  }
  if (aiMid != null && aiMid <= 0) aiMid = null;
  if (aiMid != null && declared != null) {
    final lo = aiMid / clampRatio;
    final hi = aiMid * clampRatio;
    if (declared < lo) return lo;
    if (declared > hi) return hi;
    return declared;
  }
  return aiMid ?? declared;
}

/// exchanges follow the matching graph: `fromUser` is the BUYER and receives
/// `listingId`, which belongs to `toUser` (the giver).
Map<String, double>? userRatios(
  List<dynamic> exchanges,
  Map<String, Map<String, dynamic>> listingsById,
) {
  final received = <String, double>{};
  final given = <String, double>{};
  for (final e in exchanges) {
    if (e is! Map) return null;
    final v = listingValue(listingsById[e['listingId']]);
    if (v == null) return null;
    received['${e['fromUser']}'] = v;
    given['${e['toUser']}'] = v;
  }
  final ratios = <String, double>{};
  for (final entry in received.entries) {
    final gave = given[entry.key];
    if (gave == null || gave <= 0) return null;
    ratios[entry.key] = entry.value / gave;
  }
  return ratios.isEmpty ? null : ratios;
}

double? cycleFairness(
  List<dynamic> exchanges,
  Map<String, Map<String, dynamic>> listingsById,
) {
  final r = userRatios(exchanges, listingsById);
  if (r == null) return null;
  return r.values.reduce((a, b) => a < b ? a : b);
}

bool isBalanced(double? fairness) => fairness != null && fairness >= kBalancedAt;
