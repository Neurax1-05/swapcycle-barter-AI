import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:latlong2/latlong.dart';

import 'meetup_spots.dart';

/// What the picker returns: a name and a position.
class PickedSpot {
  final String name;
  final LatLng position;
  const PickedSpot(this.name, this.position);
}

/// OpenStreetMap picker (free, no API key). Tap a blue marker to choose an
/// approved public spot, or tap anywhere on the map to drop a custom pin
/// (the app reminds the user to pick a public place).
class MeetupPicker extends StatefulWidget {
  const MeetupPicker({super.key});

  @override
  State<MeetupPicker> createState() => _MeetupPickerState();
}

class _MeetupPickerState extends State<MeetupPicker> {
  PickedSpot? _selected;
  bool _custom = false;

  void _pickSpot(MeetupSpot s) => setState(() {
        _selected = PickedSpot(s.name, s.position);
        _custom = false;
      });

  void _dropPin(LatLng p) => setState(() {
        _selected = PickedSpot('Custom pin', p);
        _custom = true;
      });

  Future<void> _confirm() async {
    final s = _selected;
    if (s == null) return;
    if (_custom) {
      final ok = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('Is this a public place?'),
          content: const Text(
            'Only share a busy, public spot (campus, mall, cafe). '
            'Never pin your home or hostel room.',
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Change'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('It is public'),
            ),
          ],
        ),
      );
      if (ok != true) return;
    }
    if (mounted) Navigator.pop(context, s);
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Scaffold(
      appBar: AppBar(title: const Text('Choose a meet-up spot')),
      body: Column(
        children: [
          Expanded(
            child: FlutterMap(
              options: MapOptions(
                initialCenter: kMapCenter,
                initialZoom: 14,
                onTap: (_, p) => _dropPin(p),
              ),
              children: [
                TileLayer(
                  urlTemplate: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
                  // Required by the OpenStreetMap tile policy.
                  userAgentPackageName: 'com.example.swapcycle_ui',
                ),
                MarkerLayer(
                  markers: [
                    for (final s in kMeetupSpots)
                      Marker(
                        point: s.position,
                        width: 44,
                        height: 44,
                        child: GestureDetector(
                          onTap: () => _pickSpot(s),
                          child: Icon(Icons.place,
                              size: 40, color: scheme.primary),
                        ),
                      ),
                    if (_selected != null && _custom)
                      Marker(
                        point: _selected!.position,
                        width: 44,
                        height: 44,
                        child: const Icon(Icons.push_pin,
                            size: 36, color: Colors.red),
                      ),
                  ],
                ),
                const RichAttributionWidget(
                  attributions: [
                    TextSourceAttribution('© OpenStreetMap contributors'),
                  ],
                ),
              ],
            ),
          ),
          SafeArea(
            top: false,
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    _selected == null
                        ? 'Tap a blue marker (safe spot) or tap the map to drop a pin.'
                        : _selected!.name,
                    style: const TextStyle(fontWeight: FontWeight.w600),
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    width: double.infinity,
                    child: FilledButton(
                      onPressed: _selected == null ? null : _confirm,
                      child: const Text('Send this spot'),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}
