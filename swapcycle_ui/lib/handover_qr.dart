import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:mobile_scanner/mobile_scanner.dart';
import 'package:qr_flutter/qr_flutter.dart';

/// Per-transaction (per-handover-link) QR payload.
///
/// Mirrors `handover_qr.py` in the backend:
///   {
///     "v": 1,
///     "matchId": "...",
///     "giverUid": "...",
///     "receiverUid": "...",
///     "listingId": "...",
///     "nonce": "..."
///   }
class HandoverQrPayload {
  final int version;
  final String matchId;
  final String giverUid;
  final String receiverUid;
  final String listingId;
  final String nonce;

  const HandoverQrPayload({
    this.version = 1,
    required this.matchId,
    required this.giverUid,
    required this.receiverUid,
    required this.listingId,
    required this.nonce,
  });

  String encode() => jsonEncode({
        'v': version,
        'matchId': matchId,
        'giverUid': giverUid,
        'receiverUid': receiverUid,
        'listingId': listingId,
        'nonce': nonce,
      });

  static HandoverQrPayload? tryParse(String raw) {
    try {
      final decoded = jsonDecode(raw.trim());
      if (decoded is! Map) return null;
      final v = decoded['v'];
      final matchId = decoded['matchId'];
      final giverUid = decoded['giverUid'];
      final receiverUid = decoded['receiverUid'];
      final listingId = decoded['listingId'];
      final nonce = decoded['nonce'];
      if (v != 1 ||
          matchId is! String ||
          giverUid is! String ||
          receiverUid is! String ||
          listingId is! String ||
          nonce is! String ||
          nonce.isEmpty) {
        return null;
      }
      return HandoverQrPayload(
        version: v,
        matchId: matchId,
        giverUid: giverUid,
        receiverUid: receiverUid,
        listingId: listingId,
        nonce: nonce,
      );
    } catch (_) {
      return null;
    }
  }

  /// Validates that this scanned QR matches the exact expected swap link.
  /// Returns null when valid, or a user-readable error message.
  String? validateForLink({
    required String expectedMatchId,
    required String expectedGiverUid,
    required String expectedReceiverUid,
    required String expectedListingId,
  }) {
    if (matchId != expectedMatchId) {
      return 'This QR code belongs to a different swap.';
    }
    if (giverUid != expectedGiverUid) {
      return 'This QR code is from the wrong swap partner.';
    }
    if (receiverUid != expectedReceiverUid) {
      return 'This QR code is not addressed to your account.';
    }
    if (listingId != expectedListingId) {
      return 'This QR code is for a different item.';
    }
    return null;
  }
}

/// Bottom sheet shown by the **giver** at the campus meetup spot.
class ShowHandoverQrSheet extends StatelessWidget {
  final String qrData;
  final String shortCode;
  final String receiverName;
  final String itemName;

  const ShowHandoverQrSheet({
    super.key,
    required this.qrData,
    required this.shortCode,
    required this.receiverName,
    required this.itemName,
  });

  @override
  Widget build(BuildContext context) {
    return SafeArea(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(24, 20, 24, 28),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(
              'Handover QR for $receiverName',
              style: const TextStyle(fontSize: 18, fontWeight: FontWeight.bold),
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 6),
            Text(
              'Item: $itemName',
              style: const TextStyle(color: Colors.grey),
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 16),
            Container(
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: Colors.white,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: Colors.grey.shade300),
              ),
              child: QrImageView(
                data: qrData,
                version: QrVersions.auto,
                size: 220,
              ),
            ),
            const SizedBox(height: 14),
            Text(
              'Backup code: $shortCode',
              style: const TextStyle(
                fontSize: 16,
                fontWeight: FontWeight.w600,
                letterSpacing: 2,
              ),
            ),
            const SizedBox(height: 10),
            const Text(
              'Show this ONLY when handing the item over in person. '
              'It works once for this swap link and cannot be reused.',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 12, color: Colors.grey),
            ),
          ],
        ),
      ),
    );
  }
}

/// Result returned from [ScanHandoverQrScreen] when a valid proof is captured.
class HandoverScanResult {
  final String method; // 'qr' | 'short_code'
  final String proof; // nonce or uppercased shortCode

  const HandoverScanResult({required this.method, required this.proof});
}

/// Full-screen QR scanner shown to the **receiver** at the campus meetup spot,
/// with a manual 8-character backup code option for web/camera-less devices.
class ScanHandoverQrScreen extends StatefulWidget {
  final String matchId;
  final String giverUid;
  final String receiverUid;
  final String listingId;
  final String giverName;

  const ScanHandoverQrScreen({
    super.key,
    required this.matchId,
    required this.giverUid,
    required this.receiverUid,
    required this.listingId,
    required this.giverName,
  });

  @override
  State<ScanHandoverQrScreen> createState() => _ScanHandoverQrScreenState();
}

class _ScanHandoverQrScreenState extends State<ScanHandoverQrScreen> {
  final _codeController = TextEditingController();
  bool _handled = false;
  String? _error;

  @override
  void dispose() {
    _codeController.dispose();
    super.dispose();
  }

  void _onDetect(BarcodeCapture capture) {
    if (_handled) return;
    for (final barcode in capture.barcodes) {
      final raw = barcode.rawValue;
      if (raw == null || raw.isEmpty) continue;
      final parsed = HandoverQrPayload.tryParse(raw);
      if (parsed == null) {
        setState(() => _error = 'Not a valid SwapCycle handover QR code.');
        continue;
      }
      final err = parsed.validateForLink(
        expectedMatchId: widget.matchId,
        expectedGiverUid: widget.giverUid,
        expectedReceiverUid: widget.receiverUid,
        expectedListingId: widget.listingId,
      );
      if (err != null) {
        setState(() => _error = err);
        continue;
      }
      _handled = true;
      Navigator.pop(
        context,
        HandoverScanResult(method: 'qr', proof: parsed.nonce),
      );
      return;
    }
  }

  void _submitManualCode() {
    final code = _codeController.text.trim().toUpperCase();
    if (code.length != 8) {
      setState(() => _error = 'Enter the 8-character backup code shown by ${widget.giverName}.');
      return;
    }
    _handled = true;
    Navigator.pop(
      context,
      HandoverScanResult(method: 'short_code', proof: code),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text('Scan ${widget.giverName}\'s QR')),
      body: Column(
        children: [
          Expanded(
            flex: 3,
            child: Stack(
              fit: StackFit.expand,
              children: [
                MobileScanner(onDetect: _onDetect),
                if (_error != null)
                  Align(
                    alignment: Alignment.bottomCenter,
                    child: Container(
                      width: double.infinity,
                      color: Colors.red.shade800.withValues(alpha: 0.9),
                      padding: const EdgeInsets.all(12),
                      child: Text(
                        _error!,
                        style: const TextStyle(color: Colors.white),
                        textAlign: TextAlign.center,
                      ),
                    ),
                  ),
              ],
            ),
          ),
          Padding(
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(
                  'Or enter the 8-character backup code from ${widget.giverName}\'s screen:',
                  style: const TextStyle(fontSize: 13),
                ),
                const SizedBox(height: 8),
                Row(
                  children: [
                    Expanded(
                      child: TextField(
                        controller: _codeController,
                        textCapitalization: TextCapitalization.characters,
                        maxLength: 8,
                        decoration: const InputDecoration(
                          border: OutlineInputBorder(),
                          hintText: 'e.g. A1B2C3D4',
                          counterText: '',
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    FilledButton(
                      onPressed: _submitManualCode,
                      child: const Text('Verify'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
