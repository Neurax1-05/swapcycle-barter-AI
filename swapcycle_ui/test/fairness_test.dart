// Runs the shared vectors (../tests/fairness_vectors.json) against the Dart
// implementation. Run from swapcycle_ui:  flutter test test/fairness_test.dart
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:swapcycle_ui/fairness.dart';

void main() {
  final raw = File('../tests/fairness_vectors.json').readAsStringSync();
  final data = jsonDecode(raw) as Map<String, dynamic>;

  test('balanced threshold matches the vector file', () {
    expect(kBalancedAt, (data['balancedAt'] as num).toDouble());
  });

  for (final c in data['cases'] as List) {
    final name = c['name'] as String;
    test(name, () {
      final listings = <String, Map<String, dynamic>>{
        for (final e in (c['listings'] as Map).entries)
          e.key as String: Map<String, dynamic>.from(e.value as Map),
      };
      final exchanges = c['exchanges'] as List;

      final ratios = userRatios(exchanges, listings);
      if (c['ratios'] == null) {
        expect(ratios, isNull);
      } else {
        final want = c['ratios'] as Map;
        expect(ratios!.keys.toSet(), want.keys.toSet());
        for (final k in want.keys) {
          expect(ratios[k], closeTo((want[k] as num).toDouble(), 1e-9));
        }
      }

      final f = cycleFairness(exchanges, listings);
      if (c['fairness'] == null) {
        expect(f, isNull);
      } else {
        expect(f, closeTo((c['fairness'] as num).toDouble(), 1e-9));
      }
      expect(isBalanced(f), c['balanced'] as bool);
    });
  }
}
