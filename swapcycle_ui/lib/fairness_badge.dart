import 'package:flutter/material.dart';

import 'fairness.dart';
import 'main.dart' show Listing;

/// One line under a match: how even the swap is by the listings' value
/// ranges, and what this user gives and receives. Shows nothing when any
/// value is missing (older listings, or the backend has not suggested one yet).
class FairnessBadge extends StatelessWidget {
  final List<dynamic> exchanges;
  final List<Listing> listings;
  final String myUid;

  const FairnessBadge({
    super.key,
    required this.exchanges,
    required this.listings,
    required this.myUid,
  });

  @override
  Widget build(BuildContext context) {
    final byId = <String, Map<String, dynamic>>{
      for (final l in listings) l.id: l.valueMap(),
    };
    final ratios = userRatios(exchanges, byId);
    if (ratios == null) return const SizedBox.shrink();

    final fairness = ratios.values.reduce((a, b) => a < b ? a : b);
    final balanced = isBalanced(fairness);
    final mine = ratios[myUid];

    final color = balanced ? Colors.green : Colors.orange;
    final text = StringBuffer(
      balanced ? 'Balanced swap' : 'Uneven swap',
    )..write(' (value ratio ${fairness.toStringAsFixed(2)})');
    if (mine != null) {
      text.write(' · you receive ${(mine * 100).round()}% of what you give');
    }
    text.write('. Values are estimates.');

    return Padding(
      padding: const EdgeInsets.only(top: 6),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(balanced ? Icons.balance : Icons.warning_amber_rounded,
              size: 18, color: color),
          const SizedBox(width: 6),
          Expanded(child: Text(text.toString())),
        ],
      ),
    );
  }
}
