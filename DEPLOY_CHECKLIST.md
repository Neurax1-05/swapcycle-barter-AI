# SwapCycle deploy and hardening checklist

Things the code cannot do for you. Tick each before real students use it.

## Firebase / Google Cloud
- [ ] **Blaze plan** is on (scheduler and Cloud Functions need it).
- [ ] **Identity Platform** is enabled (the sign-up / sign-in domain lock uses blocking functions).
- [ ] Deploy indexes **before** the backend: `firebase deploy --only firestore:indexes`, then
      `firebase deploy --only firestore:rules,functions`. Wait until the indexes show "Enabled".
- [ ] Restrict the API keys in Google Cloud Console, APIs & Services, Credentials: the Android key
      to package `com.<your>.swapcycle` + your release SHA-1; the web key to your site's domain.
      (Firebase keys are not secret, but unrestricted ones can be abused.)
- [ ] Turn on **App Check** (Play Integrity for Android) and enforce it for Firestore, so only your
      real app can write. This is the best single defence against scripted spam.
- [ ] Set a **budget alert** on the project and on the OpenRouter key (LLM cost is the main abuse target).
- [ ] The OpenRouter key lives only in Secret Manager (`firebase functions:secrets:set OPENROUTER_API_KEY`),
      never in git. Rotate it if it was ever committed.

## Android release
- [ ] Change the application ID from `com.example.swapcycle_ui` (in `android/app/build.gradle.kts`,
      `AndroidManifest.xml`, `MainActivity.kt`, and re-run `flutterfire configure`).
- [ ] Create a release keystore and `android/key.properties` (gitignored):
      `storeFile`, `storePassword`, `keyAlias`, `keyPassword`. Without it the build falls back to the
      debug key, which must never be published.
- [ ] Remove the debug SHA-1 from `google-services.json` for the production Firebase app.

## Data protection (PDPA)
- [ ] Decide and publish the retention periods: chats are purged `CHAT_RETENTION_DAYS` (default 30)
      after a match is created; reviews are kept. Tell users in the consent screen.
- [ ] Have a way to handle a deletion request (delete the user's `users/{uid}` doc, preferences and reviews).

## Before each release
- [ ] `python sync_functions.py` then `python -m pytest tests --ignore=tests/rules`
- [ ] `firebase emulators:exec --only firestore "node --test tests/rules/"`
- [ ] `flutter analyze` and `flutter test` in `swapcycle_ui/`

## Tunables (environment variables)
| Variable | Default | Meaning |
|---|---|---|
| `MATCH_TTL_HOURS` | 72 | pending match expires |
| `CONFIRMED_TTL_DAYS` | 14 | confirmed but unfinished match expires |
| `CHAT_RETENTION_DAYS` | 30 | chat messages purged after |
| `SWAP_COMPLETED_LOOKBACK_DAYS` | 60 | how far back matching reads finished matches |
| `SWAP_MAX_LISTINGS_PER_USER` | 20 | listings per user used for matching (0 = off) |
