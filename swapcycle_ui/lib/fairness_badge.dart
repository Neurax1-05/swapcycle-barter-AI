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
    // P0.2: missing/unknown values trigger an explicit warning instead of
    // silently disappearing (stops declaring 0-0 to hide the badge).
    if (ratios == null) {
      return const Padding(
        padding: EdgeInsets.only(top: 6),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(Icons.help_outline, size: 18, color: Colors.orange),
            SizedBox(width: 6),
            Expanded(
              child: Text(
                'Value estimate missing for one or more items. Verify value '
                'and condition before confirming.',
              ),
            ),
          ],
        ),
      );
    }

    final fairness = ratios.values.reduce((a, b) => a < b ? a : b);
    final balanced = isBalanced(fairness);
    final mine = ratios[myUid];

    final color = balanced ? Colors.green : Colors.orange;
    // Plain language instead of ratios and percentages.
    final text = StringBuffer();
    if (balanced) {
      text.write('Fair swap: everyone gets roughly what they give.');
    } else if (mine != null && mine >= 1.3) {
      text.write(
        'Good deal for you: you get about ${mine.toStringAsFixed(1)}x the '
        'value you give. Someone else in this swap gets less, so they '
        'might say no.',
      );
    } else if (mine != null && mine < 0.7) {
      text.write(
        'Heads up: you get back only about ${(mine * 100).round()}% of the '
        'value you give.',
      );
    } else {
      text.write('Not perfectly even, but fairly close.');
    }
    text.write(' Values are rough estimates.');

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
