import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:swapcycle_ui/fairness_badge.dart';
import 'package:swapcycle_ui/main.dart' show Listing, ListingFeedScreen;

void main() {
  Widget wrap(Widget child) => MaterialApp(home: Scaffold(body: child));

  testWidgets('ListingFeedScreen displays core SwapCycle actions', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(const MaterialApp(home: ListingFeedScreen()));

    expect(find.text('Welcome to SwapCycle'), findsOneWidget);
    expect(find.text('I Want Something'), findsOneWidget);
    expect(find.text('Make a Listing'), findsOneWidget);
    expect(find.text('Browse Available Items'), findsOneWidget);
  });

  testWidgets('FairnessBadge shows balanced message for even 3-way cycle', (
    WidgetTester tester,
  ) async {
    const listings = [
      Listing(
        id: 'l1',
        owner: 'a',
        item: 'Guitar',
        category: 'guitar',
        brand: 'Yamaha',
        condition: 'good',
        valueMin: 250,
        valueMax: 350,
      ),
      Listing(
        id: 'l2',
        owner: 'b',
        item: 'Camera',
        category: 'camera',
        brand: 'Canon',
        condition: 'good',
        valueMin: 260,
        valueMax: 360,
      ),
      Listing(
        id: 'l3',
        owner: 'c',
        item: 'Bicycle',
        category: 'bicycle',
        brand: 'Giant',
        condition: 'good',
        valueMin: 240,
        valueMax: 340,
      ),
    ];
    const exchanges = [
      {'fromUser': 'b', 'toUser': 'a', 'listingId': 'l1'},
      {'fromUser': 'c', 'toUser': 'b', 'listingId': 'l2'},
      {'fromUser': 'a', 'toUser': 'c', 'listingId': 'l3'},
    ];

    await tester.pumpWidget(
      wrap(
        const FairnessBadge(
          exchanges: exchanges,
          listings: listings,
          myUid: 'a',
        ),
      ),
    );

    expect(find.textContaining('Fair swap:'), findsOneWidget);
    expect(find.byIcon(Icons.balance), findsOneWidget);
  });

  testWidgets('FairnessBadge warns when user receives far less value', (
    WidgetTester tester,
  ) async {
    const listings = [
      Listing(
        id: 'l1',
        owner: 'a',
        item: 'Laptop',
        category: 'electronics',
        brand: 'Dell',
        condition: 'good',
        valueMin: 1000,
        valueMax: 1000,
      ),
      Listing(
        id: 'l2',
        owner: 'b',
        item: 'Textbook',
        category: 'book',
        brand: 'Pearson',
        condition: 'good',
        valueMin: 200,
        valueMax: 200,
      ),
    ];
    const exchanges = [
      {'fromUser': 'b', 'toUser': 'a', 'listingId': 'l1'},
      {'fromUser': 'a', 'toUser': 'b', 'listingId': 'l2'},
    ];

    await tester.pumpWidget(
      wrap(
        const FairnessBadge(
          exchanges: exchanges,
          listings: listings,
          myUid: 'a',
        ),
      ),
    );

    expect(find.textContaining('Heads up: you get back only about 20%'),
        findsOneWidget);
    expect(find.byIcon(Icons.warning_amber_rounded), findsOneWidget);
  });

  testWidgets('FairnessBadge warns when value estimates are missing', (
    WidgetTester tester,
  ) async {
    const listings = [
      Listing(
        id: 'l1',
        owner: 'a',
        item: 'Guitar',
        category: 'guitar',
        brand: 'Yamaha',
        condition: 'good',
      ),
      Listing(
        id: 'l2',
        owner: 'b',
        item: 'Camera',
        category: 'camera',
        brand: 'Canon',
        condition: 'good',
      ),
    ];
    const exchanges = [
      {'fromUser': 'b', 'toUser': 'a', 'listingId': 'l1'},
      {'fromUser': 'a', 'toUser': 'b', 'listingId': 'l2'},
    ];

    await tester.pumpWidget(
      wrap(
        const FairnessBadge(
          exchanges: exchanges,
          listings: listings,
          myUid: 'a',
        ),
      ),
    );

    expect(find.textContaining('Value estimate missing'), findsOneWidget);
    expect(find.byIcon(Icons.help_outline), findsOneWidget);
  });
}
