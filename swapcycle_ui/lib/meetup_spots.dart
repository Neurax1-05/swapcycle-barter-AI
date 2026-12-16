import 'package:latlong2/latlong.dart';

/// A public, safe place to hand over an item.
class MeetupSpot {
  final String name;
  final LatLng position;
  const MeetupSpot(this.name, this.position);
}

/// Where the map opens (Ipoh city centre).
const LatLng kMapCenter = LatLng(4.5975, 101.0901);

/// PROTOTYPE LIST: replace the names and coordinates with real, public
/// meet-up places near QIU (library, canteen, security-guarded lobby, a mall
/// food court...). The coordinates below are placeholders at the map centre.
/// To check a spot: open it in OpenStreetMap, right-click the place and
/// choose "Show address" / copy the latitude and longitude.
const List<MeetupSpot> kMeetupSpots = [
  MeetupSpot('QIU main entrance (TODO coordinates)', LatLng(4.5975, 101.0901)),
  MeetupSpot('QIU library (TODO coordinates)', LatLng(4.5978, 101.0905)),
  MeetupSpot('QIU canteen (TODO coordinates)', LatLng(4.5972, 101.0897)),
];
