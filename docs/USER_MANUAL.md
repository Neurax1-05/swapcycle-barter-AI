# SwapCycle User Manual (QIU Students)

> End-user guide for **SwapCycle** (BCS3204 Final Year Project 2).  
> Only verified `@qiu.edu.my` university accounts can sign in. SwapCycle handles **item-for-item swaps only** — never send money, deposits, or bank details.

---

## 1. Signing In & Consent

1. Open the SwapCycle app (Android APK or web build).
2. Sign in using your **verified `@qiu.edu.my` Google account**. Non-QIU and unverified emails are blocked automatically.
3. On first login (or when the privacy notice is updated), read the **Before you start** screen covering:
   - What data is stored and how long chats are kept (**30 days** after match creation).
   - How AI is used (preference parsing, optional RM value range suggestions, and **anonymised** match explanations — `Member A`, `Member B`, etc.).
   - Campus meetup safety guidelines.
4. Tick **"I have read this and I agree."** and tap **Continue**. You may tap **Decline and sign out** at any time.

---

## 2. Home Menu

From the main screen (`ListingFeedScreen`), you can access:
- **I Want Something** — submit what you are looking for in natural language.
- **Make a Listing** — list an item you own and are willing to swap.
- **Browse Available Items** — view active items listed by other QIU students.
- Top bar icons: **My Profile** (ratings), **My Matches** (active & past cycles), and **Sign out**.

---

## 3. Listing an Item (*Make a Listing*)

1. Tap **Make a Listing**.
2. Fill in:
   - **Item name** (required, e.g., `Acoustic Guitar`).
   - **Category** (`guitar`, `camera`, `bicycle`, `book`, `electronics`, `clothing`, `other`).
   - **Brand** (required, e.g., `Yamaha`).
   - **Condition** (`new`, `like new`, `good`, `fair`, `poor`).
   - **Optional value range in RM** (`Value from (RM)` to `to (RM)`). Leave empty if you want SwapCycle to suggest an estimate; any value you enter **always takes priority** and is never overwritten.
3. Tap **Add Listing**. Your item starts as `active` and automatically triggers the matching pipeline.
4. While a listing is locked inside a pending or confirmed match (`in_trade`), it cannot be edited or deleted. If a match is declined or expires, the listing returns to `active`.

---

## 4. Requesting What You Want (*I Want Something*)

1. Tap **I Want Something**.
2. Describe the item you want in plain English (max 500 characters), e.g.:
   > *"I want a beginner-friendly Yamaha acoustic guitar, good condition is fine."*
3. You may mention brand preferences, minimum condition, flexibility (*"or similar"*), or genuine urgency.
4. Tap **Submit Preference**. SwapCycle's backend parses it into structured criteria and searches for fair 2-, 3-, or 4-person swap cycles.

> **Tip:** Be specific about the item category/name and condition. Extremely vague requests may be ignored or fail to form valid edges.

---

## 5. Reviewing & Acting on a Match (*My Matches*)

1. Tap the **My Matches** icon (`sync_alt`) in the top bar.
2. Each proposed cycle displays:
   - Who gives what to whom (every member in the cycle must participate).
   - **Countdown timer** for pending matches (default expiry: **72 hours**).
   - **Fairness badge** (when all listings have RM value ranges): compares midpoint value received vs. given. Cycles where everyone receives at least **70%** (`>= 0.7`) of what they give are shown as **Fair swap**; uneven swaps show a clear heads-up.
   - **AI advisory explanation** (when available): summarises qualitative context using anonymised labels.
3. Choose an action:
   - **Confirm** — agree to participate. Once *all* cycle members confirm, the match moves to `confirmed`.
   - **Decline** — opt out and free everyone's listings for future matching.
   - **Confirm receipt / Complete** — once you physically inspect and receive your item during handover, mark it received. When all members confirm receipt, the match becomes `completed`.

> **Reliability note:** Frequent declines after confirming or letting pending matches expire lowers your internal reliability score, which may restrict future proposals to 2-person swaps with highly reliable partners until recovered.

---

## 6. Chatting & Arranging Safe Campus Meetups

1. Inside a `pending` or `confirmed` match, open the **1-to-1 chat** with the person you are handing over to or receiving from.
2. Supported messages:
   - **Text** (up to 2,000 characters).
   - **Photo** (compressed JPEG image, e.g., to verify item condition).
   - **Meetup spot / one-time location snapshot** via the map picker.
3. Chats are visible **only** to the two participants in that chat and are automatically purged **30 days** after match creation.
4. Follow the **Meetup safety tips** (available inside the chat):
   - Meet during daylight in a public, well-lit campus spot.
   - Inspect the item before handing yours over.
   - Tell a friend where you are meeting.
   - Never send money or bank details.

---

## 7. Rating After a Swap

Once a match status reaches `completed`, you can rate your swap partner(s) from the match screen. Ratings appear on user profiles to help build campus trust.

---

## 8. Privacy, Data & Account Deletion (PDPA 2010)

- Your email is used strictly for authentication and is **not** stored in your public profile document.
- Only verified `@qiu.edu.my` users can view active listings, public profile names/ratings (one profile at a time — bulk listing of all users is blocked).
- Chat messages are automatically purged after 30 days.
- To request deletion of your profile, preferences, or reviews, contact the SwapCycle project administrator (or your QIU FYP supervisor listed in the thesis).

---

## 9. Common Issues

| Issue | What to do |
|---|---|
| Sign-in rejected | Make sure you selected a **verified `@qiu.edu.my`** Google account. |
| No match appears yet | Matching needs a closed cycle (2–4 people) where every member wants another member's active listing above the utility threshold. Wait for more listings/wants or widen flexibility. |
| Cannot edit/delete listing | Your listing is currently `in_trade` inside a pending/confirmed match. Complete or decline the match first. |
| Match disappeared / expired | Pending matches expire automatically after 72 hours so inactive users do not block others. |
