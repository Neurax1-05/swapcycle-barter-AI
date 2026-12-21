# SwapCycle Flutter Client (`swapcycle_ui`)

Cross-platform Flutter (Material 3) client for **SwapCycle**, QIU's multi-way campus bartering app.

## Key Screens (`lib/`)

| File | Purpose |
|---|---|
| `auth_gate.dart` / `login_screen.dart` | Firebase Auth + Google Sign-In restricted to verified `@qiu.edu.my` accounts |
| `consent_gate.dart` | PDPA 2010 privacy notice, retention period, anonymized AI disclosure & campus meetup safety tips (`kConsentVersion = 2`) |
| `main.dart` | Home menu (`ListingFeedScreen`), free-text preference submission (`PreferenceInputScreen`), and listing creation (`AddListingScreen`) |
| `available_items_screen.dart` | Browse active listings from other QIU students |
| `match_result_screen.dart` | View proposed multi-way cycles, countdown timer, confirm/decline actions, and AI advisory explanation |
| `fairness.dart` / `fairness_badge.dart` | Value fairness ratio computation (mirrored with `fairness.py` via shared vectors) and UI badge |
| `chat_screen.dart` | 1-to-1 private chat between adjacent cycle participants (text, compressed photo, one-time location snapshot) |
| `meetup_picker.dart` / `meetup_spots.dart` | Safe public campus meetup spot picker using `flutter_map` (coordinates flagged for QIU campus verification) |
| `profile_screen.dart` / `review_widgets.dart` / `users_service.dart` | Profile display, completed swap ratings, and public user lookup |

## Development & Tests

```bash
flutter pub get
flutter analyze
flutter test
flutter run
```

Tests include:
- `test/fairness_test.dart` — 9 shared parity tests against `../tests/fairness_vectors.json`.
- `test/widget_test.dart` — smoke & widget tests for `ListingFeedScreen` and `FairnessBadge`.

## Release Notes

Before distributing an Android APK for production/pilot use, complete the Android release items in `../DEPLOY_CHECKLIST.md` (unique `applicationId`, release keystore via `android/key.properties`, remove debug SHA-1 from `google-services.json`, and verify QIU coordinates in `lib/meetup_spots.dart`).
