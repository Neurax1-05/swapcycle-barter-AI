import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:qr_flutter/qr_flutter.dart';

import 'package:swapcycle_ui/handover_qr.dart';

void main() {
  test('HandoverQrPayload round-trips and validates link fields', () {
    const payload = HandoverQrPayload(
      matchId: 'm1',
      giverUid: 'alice',
      receiverUid: 'bob',
      listingId: 'l_guitar',
      nonce: '0123456789abcdef',
    );
    final parsed = HandoverQrPayload.tryParse(payload.encode());
    expect(parsed, isNotNull);
    expect(
      parsed!.validateForLink(
        expectedMatchId: 'm1',
        expectedGiverUid: 'alice',
        expectedReceiverUid: 'bob',
        expectedListingId: 'l_guitar',
      ),
      isNull,
    );
    expect(
      parsed.validateForLink(
        expectedMatchId: 'm2',
        expectedGiverUid: 'alice',
        expectedReceiverUid: 'bob',
        expectedListingId: 'l_guitar',
      ),
      isNotNull,
    );
    expect(
      parsed.validateForLink(
        expectedMatchId: 'm1',
        expectedGiverUid: 'carol',
        expectedReceiverUid: 'bob',
        expectedListingId: 'l_guitar',
      ),
      isNotNull,
    );
    expect(
      parsed.validateForLink(
        expectedMatchId: 'm1',
        expectedGiverUid: 'alice',
        expectedReceiverUid: 'carol',
        expectedListingId: 'l_guitar',
      ),
      isNotNull,
    );
    expect(
      parsed.validateForLink(
        expectedMatchId: 'm1',
        expectedGiverUid: 'alice',
        expectedReceiverUid: 'bob',
        expectedListingId: 'l_other',
      ),
      isNotNull,
    );
  });

  test('HandoverQrPayload rejects invalid JSON and wrong version', () {
    expect(HandoverQrPayload.tryParse('not-json'), isNull);
    expect(
      HandoverQrPayload.tryParse(
        '{"v":2,"matchId":"m1","giverUid":"a","receiverUid":"b","listingId":"l1","nonce":"n"}',
      ),
      isNull,
    );
  });

  testWidgets('ShowHandoverQrSheet renders QR code and backup code', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      const MaterialApp(
        home: Scaffold(
          body: ShowHandoverQrSheet(
            qrData: '{"v":1,"matchId":"m1"}',
            shortCode: 'A1B2C3D4',
            receiverName: 'Bob',
            itemName: 'Acoustic Guitar',
          ),
        ),
      ),
    );

    expect(find.byType(QrImageView), findsOneWidget);
    expect(find.text('Handover QR for Bob'), findsOneWidget);
    expect(find.text('Backup code: A1B2C3D4'), findsOneWidget);
  });
}
