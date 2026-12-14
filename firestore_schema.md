# Firestore Schema

## `users/{userId}`
| Field | Description |
|---|---|
| `displayName` | User's display name |
| `createdAt` | Account creation timestamp |
| `rating` | User's trust/rating score |
| `location` | User's location |

## `listings/{listingId}`
| Field | Description |
|---|---|
| `ownerId` | UID of the listing owner |
| `title` | Listing title |
| `category` | Item category (guitar, camera, bicycle, etc.) |
| `description` | Free-text description |
| `condition` | Item condition (fair / good / like_new / new) |
| `status` | `active` (set by the app) → `in_trade` while in a pending/confirmed match → `traded` once the match completes. The backend sets the last two; owners can only edit or delete an `active` listing. A declined or expired match puts the listing back to `active`. |
| `createdAt` | Listing creation timestamp |
| `valueMin`, `valueMax` | Value range in RM (0..100000, min <= max). Suggested by the backend (`valueSource: 'ai'`) when the listing has none; the owner can override it (`valueSource: 'user'`), which the backend never overwrites. Clients can only write source `user` |
| `valueSource`, `valueEstimatedAt` | Who set the range; `valueEstimatedAt` is backend-only |
| `photoUrls` | Optional list of up to 3 https photo URLs (upload UI not built yet) |

## `preferences/{preferenceId}`
| Field | Description |
|---|---|
| `userId` | UID of the user who made the request |
| `listingId` | Associated listing, if applicable |
| `rawText` | Original natural-language preference text |
| `normalized` | AI-normalized structured preference object |
| `aiModel` | Model used for normalization |
| `createdAt` | Timestamp |

## `matches/{matchId}`
| Field | Description |
|---|---|
| `cycle[]` | Ordered list of user IDs in the exchange cycle |
| `listingIds[]` | Listings involved in the exchange |
| `totalUtility` | Sum of utility scores across the cycle |
| `egalitarianScore` | Fairness score (min utility across participants) |
| `algorithm` | Matching algorithm used (e.g. BGCC) |
| `status` | `pending` → `confirmed` → `completed`; or `declined` (a member said no) or `expired` (set by the backend) |
| `createdAt` | Timestamp |
| `penaltiesApplied` | Backend-only. `false` when the match is created; set to `true` (with `penaltiesAppliedAt`) in the same transaction that scores its outcome for `reliability`. Matches without the field are never scored. |
| `expiresAt` | Deadline for a `pending` match (`MATCH_TTL_HOURS`, default 72). Past it, clients can no longer confirm or decline, and the backend sets `expired`, freeing everyone for the next run |

## `reliability/{uid}` (backend only)
| Field | Description |
|---|---|
| `score` | 0-100, new accounts start at 70. Feeds the no-show probability `p = 0.04 + 0.60 * ((100 - score) / 100) ^ 0.7` and the probation rule (score < 40: only 2-cycles with partners >= 80) |
| `lastWeeklyAt` | Start of the current passive-recovery week (+1 per full week, only up to 80) |
| `completed`, `earlyDeclines`, `flakes`, `ghosts` | Counters behind the score |
| `createdAt`, `updatedAt` | Timestamps |
| `highUrgencyAt` | Last time this user got the 'high' urgency boost; a new 'high' within 30 days counts as medium |

Score changes: completed swap +5; declined a pending match -3; confirmed and then declined -10; let a pending match expire without confirming -3. Clients have no access (see `firestore.rules`).

## `graphCache/{meta | b0..b63 | l0..l63}` (backend only)
Incremental-matching cache. `b{n}`: per-buyer `{sig, edges:[[seller, listingId, weight]...]}`; `l{n}`: listing signatures; `meta`: version, shard count, config fingerprint (weights + scoring-code hash, so a code or weight change forces one full rebuild). Safe to delete at any time. Clients have no access.

Preferences replaced by a newer processed one get `status: 'superseded'` (backend only), so the matcher stops re-reading history.

## `users/{uid}`
| Field | Description |
|---|---|
| `displayName`, `photoUrl`, `lastSeen` | Public profile, read one document at a time by any QIU user (listing the collection is denied) |
| `consentVersion`, `consentAcceptedAt` | Consent choice |

The email is not stored here. Matches are readable only by the users in `cycle`.

## Security note

Compute and validate matching logic in a trusted backend rather than trusting arbitrary client-provided match results — a client should never be able to submit its own `matches` document directly.
