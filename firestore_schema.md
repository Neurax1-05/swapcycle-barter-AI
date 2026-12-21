# Firestore Schema

All collections reside in Cloud Firestore (`(default)`, region `asia-southeast1`). Access is enforced by [firestore.rules](firestore.rules), verified with **87 passing emulator tests** (`tests/rules/firestore.rules.test.js`).

## `users/{userId}`
| Field | Description |
|---|---|
| `displayName` | User's display name (max 100 chars) |
| `photoUrl` | Optional Google-hosted HTTPS profile photo URL (`lh3.googleusercontent.com`) or empty string |
| `lastSeen` | Timestamp of last activity |
| `consentVersion` | Integer consent version accepted by the user (currently `2` in `consent_gate.dart`) |
| `consentAcceptedAt` | Server timestamp when consent was accepted |

Read access: one document at a time by verified `@qiu.edu.my` users (listing the entire `users` collection is denied). User emails are **not** stored in `users/{userId}`.

## `listings/{listingId}`
| Field | Description |
|---|---|
| `ownerId` | UID of the listing owner |
| `item` | Listing item name (written by `swapcycle_ui/lib/main.dart`) |
| `category` | Item category (`guitar`, `camera`, `bicycle`, `book`, `electronics`, `clothing`, `other`) |
| `brand` | Item brand |
| `condition` | Item condition (`new`, `like new`, `good`, `fair`, `poor`) |
| `status` | `active` (set by app) -> `in_trade` while in a pending/confirmed match -> `traded` once completed. Owners can only edit/delete `active` listings. Declined/expired matches reset listings to `active`. |
| `createdAt` | Listing creation server timestamp |
| `valueMin`, `valueMax` | Optional value range in RM (`0..100000`, `min <= max`). Suggested by the backend (`valueSource: 'ai'`) if omitted; owner-entered ranges (`valueSource: 'user'`) always win and are never overwritten. Clients can only write `valueSource: 'user'`. |
| `valueSource`, `valueEstimatedAt` | Source of range (`'ai'` or `'user'`); `valueEstimatedAt` is backend-only |
| `photoUrls` | Optional list of up to 3 HTTPS photo URLs (rules exist; upload UI not yet wired to Firebase Storage) |

## `preferences/{preferenceId}`
| Field | Description |
|---|---|
| `userId` | UID of the requesting user |
| `rawText` | Original natural-language preference text (max 500 chars; clients cannot edit) |
| `status` | `pending` (client create only) -> `processed` / `failed` / `superseded` (backend only) |
| `normalized` | Backend-only AI-normalized structured preference object (`item_category`, `desired_item`, `acceptable_brands`, `minimum_condition`, `budget_or_value_signal`, `flexibility`, `keywords`, `notes`, `urgency`, `urgency_reason`) |
| `aiModel` | Model used for normalization |
| `submittedAt` | Server timestamp |

## `matches/{matchId}`
| Field | Description |
|---|---|
| `cycle[]` | Ordered list of participant user IDs in the exchange cycle |
| `exchanges[]` | Transfer tuples (`fromUser` buyer/receiver, `toUser` owner/giver, `listingId`) |
| `listingIds[]` | Listings involved in the exchange |
| `totalUtility` | Sum of utility scores across the cycle |
| `egalitarianScore` | Minimum utility score across participants |
| `algorithm` | Matching algorithm used (e.g. BGCC / ILP) |
| `aiEvaluation` | Optional anonymized advisory explanation generated after selection |
| `status` | Forward transitions only: `pending` -> `confirmed` or `declined`; `confirmed` -> `completed` or `declined`; or `expired` (backend only) |
| `confirmations`, `receipts` | Maps of `{uid: true}` written by participants |
| `declinedBy` | UID of member who declined (enforced on decline) |
| `createdAt` | Server timestamp |
| `expiresAt` | Deadline for `pending` match (`MATCH_TTL_HOURS`, default `72`) |
| `penaltiesApplied` | Backend-only. `false` on creation; set to `true` (with `penaltiesAppliedAt`) inside the same transaction that updates `reliability/{uid}` |

Read access: restricted strictly to UIDs in `cycle`.

### Subcollection: `matches/{matchId}/chats/{chatId}/messages/{messageId}`
- `chatId`: sorted pair of adjacent participant UIDs joined by `_`.
- Write access: only while parent match is `pending` or `confirmed`, by participants in `cycle`.
- Message types: `text` (`<= 2000` chars), `image` (base64 JPEG `<= 850,000` chars), `location` (`lat`, `lng` one-time snapshot). `createdAt` must be server timestamp.
- Retention: purged by backend housekeeping after `CHAT_RETENTION_DAYS` (default `30`).

## `reviews/{matchId_reviewerUid_revieweeUid}`
- Created only after the match is `completed`; deterministic document ID enforced by rules.
- Readable by verified `@qiu.edu.my` users to display campus trust ratings on profiles.

## `reliability/{uid}` (backend only)
| Field | Description |
|---|---|
| `score` | `0–100` (new accounts start at `70`). Feeds no-show curve $p = 0.04 + 0.60 \cdot ((100 - s)/100)^{0.7}$ and probation (`< 40`: 2-cycles only with partners `>= 80`) |
| `lastWeeklyAt` | Start of current passive-recovery week (`+1/week`, capped at `80`) |
| `completed`, `earlyDeclines`, `flakes`, `ghosts` | Score event counters |
| `highUrgencyAt` | Last time `'high'` urgency boost was granted (30-day cooldown) |
| `createdAt`, `updatedAt` | Timestamps |

Events: completed `+5`; early decline `-3`; confirmed-then-declined `-10`; expired unanswered `-3`. No client access.

## `graphCache/{meta | b0..b63 | l0..l63}` (backend only)
Incremental-matching cache storing per-buyer edges (`b{n}`), listing signatures (`l{n}`), and config fingerprint hash (`meta`). Safe to delete; a code or weight change triggers a clean full rebuild. No client access.

## Security note
Matching, cycle selection, preference normalization, value estimation, reliability scoring, and lock management run exclusively in the trusted backend (Admin SDK). Clients can never create `matches` documents or mark preferences as `processed`.
