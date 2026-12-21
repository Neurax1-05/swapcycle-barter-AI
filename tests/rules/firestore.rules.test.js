/**
 * Firestore security-rule tests for SwapCycle.
 *
 * Setup (once, from the project root):
 *   npm i -D @firebase/rules-unit-testing firebase
 *
 * Run (needs Java installed for the emulator):
 *   firebase emulators:exec --only firestore "node --test tests/rules/"
 */
const { test, describe, before, beforeEach, after } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const {
  initializeTestEnvironment,
  assertFails,
  assertSucceeds,
} = require('@firebase/rules-unit-testing');
const {
  doc, getDoc, getDocs, setDoc, updateDoc, deleteDoc, serverTimestamp, Timestamp,
  collection, query, where,
} = require('firebase/firestore');

let env;

const RULES = fs.readFileSync(
  path.join(__dirname, '..', '..', 'firestore.rules'), 'utf8');

/** A signed-in, verified @qiu.edu.my user. */
const qiu = (uid) =>
  env.authenticatedContext(uid, {
    email: `${uid}@qiu.edu.my`,
    email_verified: true,
  }).firestore();

const seed = (fn) => env.withSecurityRulesDisabled((ctx) => fn(ctx.firestore()));

const GOOD = { item: 'guitar', category: 'guitar', brand: '', condition: 'good' };
const MATCH = 'matches/m1';
const CYCLE = ['alice', 'bob', 'carol'];

const seedMatch = (data = {}) => seed((db) =>
  setDoc(doc(db, MATCH), {
    cycle: CYCLE,
    status: 'pending',
    confirmations: {},
    receipts: {},
    ...data,
  }));

before(async () => {
  env = await initializeTestEnvironment({
    projectId: 'swapcycle-rules-test',
    firestore: { rules: RULES },
  });
});
after(async () => { await env.cleanup(); });
beforeEach(async () => { await env.clearFirestore(); });

// ---------------------------------------------------------------------------
describe('authentication', () => {
  test('signed-out users cannot read listings', async () => {
    const db = env.unauthenticatedContext().firestore();
    await assertFails(getDoc(doc(db, 'listings/l1')));
  });

  test('non-QIU accounts are rejected', async () => {
    const db = env.authenticatedContext('eve', {
      email: 'eve@gmail.com', email_verified: true,
    }).firestore();
    await assertFails(getDoc(doc(db, 'listings/l1')));
  });

  test('unverified QIU email is rejected', async () => {
    const db = env.authenticatedContext('eve', {
      email: 'eve@qiu.edu.my', email_verified: false,
    }).firestore();
    await assertFails(getDoc(doc(db, 'listings/l1')));
  });

  test('look-alike domain is rejected', async () => {
    const db = env.authenticatedContext('eve', {
      email: 'eve@qiu.edu.my.evil.com', email_verified: true,
    }).firestore();
    await assertFails(getDoc(doc(db, 'listings/l1')));
  });

  test('verified QIU user can read listings', async () => {
    await assertSucceeds(getDoc(doc(qiu('alice'), 'listings/l1')));
  });
});

// ---------------------------------------------------------------------------
describe('listings', () => {
  test('owner can create their own listing', async () => {
    await assertSucceeds(setDoc(doc(qiu('alice'), 'listings/l1'), { ownerId: 'alice', status: 'active', ...GOOD }));
  });

  test('cannot create a listing owned by someone else', async () => {
    await assertFails(setDoc(doc(qiu('alice'), 'listings/l1'), { ownerId: 'bob' }));
  });

  test('cannot edit or delete another user\'s listing', async () => {
    await seed((db) => setDoc(doc(db, 'listings/l1'), { ownerId: 'bob', item: 'guitar' }));
    await assertFails(updateDoc(doc(qiu('alice'), 'listings/l1'), { item: 'stolen' }));
    await assertFails(deleteDoc(doc(qiu('alice'), 'listings/l1')));
    await assertSucceeds(deleteDoc(doc(qiu('bob'), 'listings/l1')));
  });

  test('a new listing must start as active', async () => {
    await assertFails(setDoc(doc(qiu('alice'), 'listings/l1'), { ownerId: 'alice', status: 'traded' }));
    await assertFails(setDoc(doc(qiu('alice'), 'listings/l1'), { ownerId: 'alice' }));
  });

  test('owner cannot edit or delete a listing that is in a trade', async () => {
    for (const status of ['in_trade', 'traded']) {
      await seed((db) => setDoc(doc(db, 'listings/l1'), { ownerId: 'alice', item: 'guitar', status }));
      await assertFails(updateDoc(doc(qiu('alice'), 'listings/l1'), { item: 'swapped' }));
      await assertFails(deleteDoc(doc(qiu('alice'), 'listings/l1')));
    }
  });

  test('owner cannot set the trade status themselves', async () => {
    await seed((db) => setDoc(doc(db, 'listings/l1'), { ownerId: 'alice', ...GOOD, status: 'active' }));
    await assertFails(updateDoc(doc(qiu('alice'), 'listings/l1'), { status: 'in_trade' }));
    await assertFails(updateDoc(doc(qiu('alice'), 'listings/l1'), { status: 'traded' }));
    await assertSucceeds(updateDoc(doc(qiu('alice'), 'listings/l1'), { item: 'better guitar' }));
  });

  test('owner cannot hand a listing to someone else', async () => {
    await seed((db) => setDoc(doc(db, 'listings/l1'), { ownerId: 'alice' }));
    await assertFails(updateDoc(doc(qiu('alice'), 'listings/l1'), { ownerId: 'bob' }));
  });
});

// ---------------------------------------------------------------------------
describe('preferences', () => {
  test('a user can read only their own preferences', async () => {
    await seed((db) => setDoc(doc(db, 'preferences/p1'), { userId: 'alice' }));
    await assertSucceeds(getDoc(doc(qiu('alice'), 'preferences/p1')));
    await assertFails(getDoc(doc(qiu('bob'), 'preferences/p1')));
  });

  test('cannot submit a preference for someone else', async () => {
    const pref = (uid, extra = {}) => ({
      userId: uid, rawText: 'I want a guitar', status: 'pending', ...extra,
    });
    await assertFails(setDoc(doc(qiu('alice'), 'preferences/p1'), pref('bob')));
    await assertSucceeds(setDoc(doc(qiu('alice'), 'preferences/p2'), pref('alice')));
  });

  test('a client cannot forge AI output, status or oversized text', async () => {
    const base = { userId: 'alice', rawText: 'I want a guitar', status: 'pending' };
    // skipping the AI step by supplying 'normalized' / 'processed'
    await assertFails(setDoc(doc(qiu('alice'), 'preferences/f1'),
      { ...base, normalized: { desired_item: 'x' } }));
    await assertFails(setDoc(doc(qiu('alice'), 'preferences/f2'),
      { ...base, status: 'processed' }));
    // unknown extra field
    await assertFails(setDoc(doc(qiu('alice'), 'preferences/f3'), { ...base, admin: true }));
    // empty and oversized text
    await assertFails(setDoc(doc(qiu('alice'), 'preferences/f4'), { ...base, rawText: '' }));
    await assertFails(setDoc(doc(qiu('alice'), 'preferences/f5'),
      { ...base, rawText: 'x'.repeat(501) }));
  });

  test('preferences cannot be edited or deleted by clients', async () => {
    await seed((db) => setDoc(doc(db, 'preferences/p1'), { userId: 'alice', status: 'processed' }));
    await assertFails(updateDoc(doc(qiu('alice'), 'preferences/p1'), { rawText: 'x' }));
    await assertFails(updateDoc(doc(qiu('alice'), 'preferences/p1'), { status: 'pending' }));
    await assertFails(deleteDoc(doc(qiu('alice'), 'preferences/p1')));
  });

  test('the owner can cancel a want, nobody else can', async () => {
    await seed((db) => setDoc(doc(db, 'preferences/p1'), { userId: 'alice', status: 'processed' }));
    await assertFails(updateDoc(doc(qiu('bob'), 'preferences/p1'), { status: 'cancelled' }));
    await assertSucceeds(updateDoc(doc(qiu('alice'), 'preferences/p1'), { status: 'cancelled' }));
  });

  test('listings accept only the known fields', async () => {
    const ok = { ownerId: 'alice', status: 'active', ...GOOD };
    await assertFails(setDoc(doc(qiu('alice'), 'listings/x1'), { ...ok, secretNotes: 'x'.repeat(5000) }));
    await assertFails(setDoc(doc(qiu('alice'), 'listings/x2'), { ...ok, valueEstimatedAt: serverTimestamp() }));
    await assertSucceeds(setDoc(doc(qiu('alice'), 'listings/x3'), { ...ok, createdAt: serverTimestamp() }));
  });

  test('listing text is bounded', async () => {
    const ok = { ownerId: 'alice', status: 'active', ...GOOD };
    await assertFails(setDoc(doc(qiu('alice'), 'listings/s1'), { ...ok, item: 'x'.repeat(81) }));
    await assertFails(setDoc(doc(qiu('alice'), 'listings/s2'), { ...ok, condition: 'mint' }));
    await assertFails(setDoc(doc(qiu('alice'), 'listings/s3'), { ...ok, item: '' }));
    await assertSucceeds(setDoc(doc(qiu('alice'), 'listings/s4'), ok));
  });
});

// ---------------------------------------------------------------------------
describe('matches', () => {
  test('clients cannot create or delete matches', async () => {
    await assertFails(setDoc(doc(qiu('alice'), 'matches/fake'), { cycle: ['alice', 'bob'] }));
    await seedMatch();
    await assertFails(deleteDoc(doc(qiu('alice'), MATCH)));
  });

  test('only cycle members can read a match', async () => {
    await seedMatch();
    await assertSucceeds(getDoc(doc(qiu('alice'), MATCH)));
    await assertFails(getDoc(doc(qiu('mallory'), MATCH)));
  });

  test('a user can query only their own matches', async () => {
    await seedMatch();
    await assertSucceeds(getDocs(query(collection(qiu('alice'), 'matches'), where('cycle', 'array-contains', 'alice'))));
    await assertFails(getDocs(collection(qiu('mallory'), 'matches')));
  });

  test('a pending match past its deadline cannot be confirmed or declined', async () => {
    await seedMatch({ expiresAt: Timestamp.fromMillis(Date.now() - 60000) });
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { 'confirmations.alice': true }));
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { status: 'declined', declinedBy: 'alice' }));
  });

  test('a pending match before its deadline still works normally', async () => {
    await seedMatch({ expiresAt: Timestamp.fromMillis(Date.now() + 3600000) });
    await assertSucceeds(updateDoc(doc(qiu('alice'), MATCH), { 'confirmations.alice': true }));
  });

  test('clients cannot expire a match themselves', async () => {
    await seedMatch();
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { status: 'expired' }));
  });

  test('an expired match is frozen', async () => {
    await seedMatch({ status: 'expired' });
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { 'confirmations.alice': true }));
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { status: 'declined', declinedBy: 'alice' }));
  });

  test('a participant can confirm for themselves', async () => {
    await seedMatch();
    await assertSucceeds(updateDoc(doc(qiu('alice'), MATCH), { 'confirmations.alice': true }));
  });

  test('cannot confirm on behalf of someone else', async () => {
    await seedMatch();
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { 'confirmations.bob': true }));
  });

  test('non-participants cannot touch the match', async () => {
    await seedMatch();
    await assertFails(updateDoc(doc(qiu('dave'), MATCH), { 'confirmations.dave': true }));
  });

  test('cannot mark the trade confirmed until everyone confirmed', async () => {
    await seedMatch({ confirmations: { alice: true } });
    await assertFails(updateDoc(doc(qiu('bob'), MATCH), {
      'confirmations.bob': true, status: 'confirmed',
    }));
  });

  test('the last confirmation flips the status to confirmed', async () => {
    await seedMatch({ confirmations: { alice: true, bob: true } });
    await assertSucceeds(updateDoc(doc(qiu('carol'), MATCH), {
      'confirmations.carol': true, status: 'confirmed',
    }));
  });

  test('a decline must name the decliner', async () => {
    await seedMatch();
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { status: 'declined' }));
  });

  test('confirmations and receipts can only be true', async () => {
    await seedMatch();
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { 'confirmations.alice': false }));
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { 'confirmations.alice': 'yes' }));
    await seedMatch({ status: 'confirmed' });
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { 'receipts.alice': false }));
  });

  test('a confirmed trade cannot go back to pending', async () => {
    await seedMatch({ status: 'confirmed', confirmations: { alice: true, bob: true, carol: true } });
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { status: 'pending' }));
  });

  test('a decliner can record themselves as declinedBy', async () => {
    await seedMatch();
    await assertSucceeds(updateDoc(doc(qiu('alice'), MATCH), {
      status: 'declined', declinedBy: 'alice',
    }));
  });

  test('declinedBy cannot name someone else', async () => {
    await seedMatch();
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), {
      status: 'declined', declinedBy: 'bob',
    }));
  });

  test('declinedBy is only allowed together with a decline', async () => {
    await seedMatch();
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { declinedBy: 'alice' }));
  });

  test('a confirmed trade can still be declined and is then frozen', async () => {
    await seedMatch({ status: 'confirmed', confirmations: { alice: true, bob: true, carol: true } });
    await assertSucceeds(updateDoc(doc(qiu('alice'), MATCH), {
      status: 'declined', declinedBy: 'alice',
    }));
    await assertFails(updateDoc(doc(qiu('bob'), MATCH), { status: 'pending' }));
  });

  test('clients cannot edit protected fields', async () => {
    await seedMatch();
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { cycle: ['alice', 'dave'] }));
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { totalUtility: 99 }));
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { aiEvaluation: { reason: 'hi' } }));
  });

  test('receipt cannot be recorded before the trade is confirmed', async () => {
    await seedMatch();
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { 'receipts.alice': true }));
  });

  test('receipt can be recorded once confirmed, only for yourself', async () => {
    await seedMatch({ status: 'confirmed', confirmations: { alice: true, bob: true, carol: true } });
    await assertSucceeds(updateDoc(doc(qiu('alice'), MATCH), { 'receipts.alice': true }));
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { 'receipts.bob': true }));
  });

  test('cannot complete the trade until everyone received', async () => {
    await seedMatch({ status: 'confirmed', receipts: { alice: true } });
    await assertFails(updateDoc(doc(qiu('bob'), MATCH), {
      'receipts.bob': true, status: 'completed',
    }));
  });

  test('the last receipt completes the trade', async () => {
    await seedMatch({ status: 'confirmed', receipts: { alice: true, bob: true } });
    await assertSucceeds(updateDoc(doc(qiu('carol'), MATCH), {
      'receipts.carol': true, status: 'completed',
    }));
  });

  test('cannot skip straight from pending to completed', async () => {
    await seedMatch({ receipts: { alice: true, bob: true } });
    await assertFails(updateDoc(doc(qiu('carol'), MATCH), {
      'receipts.carol': true, status: 'completed',
    }));
  });

  test('completed and declined matches are frozen', async () => {
    await seedMatch({ status: 'completed' });
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { status: 'declined' }));
    await env.clearFirestore();
    await seedMatch({ status: 'declined' });
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { status: 'pending' }));
  });

  test('mutual handover blocks completion until both handovers and receipts exist', async () => {
    await seedMatch({
      status: 'confirmed',
      requireMutual: true,
      handovers: { alice: true, bob: true },
      receipts: { alice: true, bob: true },
    });
    // Carol has received but not handed over -> completion must fail
    await assertFails(updateDoc(doc(qiu('carol'), MATCH), {
      'receipts.carol': true, status: 'completed',
    }));
    // Carol records handover + receipt -> succeeds!
    await assertSucceeds(updateDoc(doc(qiu('carol'), MATCH), {
      'handovers.carol': true, 'receipts.carol': true, status: 'completed',
    }));
  });

  test('victim can report missed handover and freeze match as disputed', async () => {
    await seedMatch({ status: 'confirmed', confirmations: { alice: true, bob: true, carol: true } });
    await assertSucceeds(updateDoc(doc(qiu('alice'), MATCH), {
      status: 'disputed',
      'disputes.alice': { accusedUid: 'carol', reason: 'not_received' },
    }));
    // Disputed match is frozen
    await assertFails(updateDoc(doc(qiu('carol'), MATCH), { status: 'completed' }));
  });

  test('obvious QIU Admin impersonation in displayName is rejected', async () => {
    await assertFails(setDoc(doc(qiu('mallory'), 'users/mallory'), { displayName: 'QIU Admin' }));
    await assertFails(setDoc(doc(qiu('mallory'), 'users/mallory'), { displayName: 'SwapCycle Admin' }));
    await assertSucceeds(setDoc(doc(qiu('alice'), 'users/alice'), { displayName: 'Alice Tan' }));
  });

  test('only the giver can read their private handover QR code', async () => {
    await seedMatch({ status: 'confirmed', confirmations: { alice: true, bob: true, carol: true } });
    await seed((db) => setDoc(doc(db, 'matches/m1/handoverCodes/alice'), {
      v: 1, matchId: 'm1', giverUid: 'alice', receiverUid: 'bob', listingId: 'la', nonce: 'secret123',
    }));
    await assertSucceeds(getDoc(doc(qiu('alice'), 'matches/m1/handoverCodes/alice')));
    // Receiver (bob) and outsider (dave) MUST be denied reading alice's secret code
    await assertFails(getDoc(doc(qiu('bob'), 'matches/m1/handoverCodes/alice')));
    await assertFails(getDoc(doc(qiu('dave'), 'matches/m1/handoverCodes/alice')));
    // Clients can never forge or overwrite handover codes
    await assertFails(setDoc(doc(qiu('alice'), 'matches/m1/handoverCodes/alice'), { nonce: 'forged' }));
  });

  test('receiver can submit handoverProof only when confirmed and only for themselves', async () => {
    await seedMatch({ status: 'pending' });
    await assertFails(updateDoc(doc(qiu('bob'), MATCH), {
      'handoverProofs.bob': { method: 'qr', proof: 'abc' },
    }));
    await seedMatch({ status: 'confirmed', confirmations: { alice: true, bob: true, carol: true } });
    await assertSucceeds(updateDoc(doc(qiu('bob'), MATCH), {
      'receipts.bob': true,
      'handoverProofs.bob': { method: 'qr', proof: 'abc' },
    }));
    await assertFails(updateDoc(doc(qiu('bob'), MATCH), {
      'handoverProofs.alice': { method: 'qr', proof: 'spoof' },
    }));
  });
});

// ---------------------------------------------------------------------------
describe('private chat', () => {
  const chat = (chatId, id = 'msg1') => `${MATCH}/chats/${chatId}/messages/${id}`;
  const text = (uid, extra = {}) => ({
    type: 'text', text: 'hi', senderId: uid, senderName: uid, createdAt: serverTimestamp(), ...extra,
  });

  beforeEach(async () => { await seedMatch(); });

  test('the two people in a chat can write and read', async () => {
    await assertSucceeds(setDoc(doc(qiu('alice'), chat('alice_bob')), text('alice')));
    await assertSucceeds(getDoc(doc(qiu('bob'), chat('alice_bob'))));
  });

  test('a third cycle member cannot read someone else\'s chat', async () => {
    await seed((db) => setDoc(doc(db, chat('alice_bob')), { type: 'text', text: 'secret', senderId: 'alice' }));
    await assertFails(getDoc(doc(qiu('carol'), chat('alice_bob'))));
    await assertFails(setDoc(doc(qiu('carol'), chat('alice_bob', 'm2')), text('carol')));
  });

  test('users outside the match cannot read or write', async () => {
    await seed((db) => setDoc(doc(db, chat('alice_bob')), { type: 'text', text: 'x', senderId: 'alice' }));
    await assertFails(getDoc(doc(qiu('dave'), chat('alice_bob'))));
    await assertFails(setDoc(doc(qiu('dave'), chat('alice_dave')), text('dave')));
  });

  test('senderId must be the signed-in user', async () => {
    await assertFails(setDoc(doc(qiu('alice'), chat('alice_bob')), text('bob')));
  });

  test('only text, image and location messages are allowed', async () => {
    await assertFails(setDoc(doc(qiu('alice'), chat('alice_bob')), text('alice', { type: 'gif' })));
    await assertFails(setDoc(doc(qiu('alice'), chat('alice_bob', 'm2')), text('alice', { type: 'video' })));
    await assertSucceeds(setDoc(doc(qiu('alice'), chat('alice_bob', 'm3')), text('alice', { type: 'image', imageBase64: 'abc' })));
  });

  test('location messages need numeric coordinates', async () => {
    await assertFails(setDoc(doc(qiu('alice'), chat('alice_bob')), text('alice', { type: 'location', lat: 'x', lng: 'y' })));
    await assertSucceeds(setDoc(doc(qiu('alice'), chat('alice_bob', 'm2')), text('alice', { type: 'location', lat: 4.59, lng: 101.09 })));
    await assertSucceeds(setDoc(doc(qiu('alice'), chat('alice_bob', 'm5')), text('alice', { type: 'location', lat: 4.59, lng: 101.09, placeName: 'QIU library' })));
    await assertFails(setDoc(doc(qiu('alice'), chat('alice_bob', 'm6')), text('alice', { type: 'location', lat: 4.59, lng: 101.09, placeName: 'x'.repeat(101) })));
    await assertFails(setDoc(doc(qiu('alice'), chat('alice_bob', 'm3')), text('alice', { type: 'location', lat: 95, lng: 101.09 })));
    await assertFails(setDoc(doc(qiu('alice'), chat('alice_bob', 'm4')), text('alice', { type: 'location', lat: 4.59, lng: 200 })));
  });

  test('chat is closed once the match is declined, expired or completed', async () => {
    for (const status of ['declined', 'expired', 'completed']) {
      await seedMatch({ status });
      await assertFails(setDoc(doc(qiu('alice'), chat('alice_bob', `c-${status}`)), text('alice')));
    }
  });

  test('messages are size-limited, whitelisted and server-timestamped', async () => {
    const a = qiu('alice');
    await assertFails(setDoc(doc(a, chat('alice_bob', 'big1')), text('alice', { text: 'x'.repeat(2001) })));
    await assertFails(setDoc(doc(a, chat('alice_bob', 'big2')),
      text('alice', { type: 'image', imageBase64: 'x'.repeat(850001) })));
    await assertFails(setDoc(doc(a, chat('alice_bob', 'extra')), text('alice', { junk: 1 })));
    await assertFails(setDoc(doc(a, chat('alice_bob', 'time')),
      text('alice', { createdAt: Timestamp.fromDate(new Date('2000-01-01')) })));
    await assertFails(setDoc(doc(a, chat('alice_bob', 'empty')), text('alice', { text: '' })));
  });

  test('both chat participants must be in the cycle', async () => {
    await assertFails(setDoc(doc(qiu('alice'), chat('alice_dave', 'x1')), text('alice')));
  });

  test('messages cannot be edited or deleted', async () => {
    await assertSucceeds(setDoc(doc(qiu('alice'), chat('alice_bob')), text('alice')));
    await assertFails(updateDoc(doc(qiu('alice'), chat('alice_bob')), { text: 'edited' }));
    // soft delete: only the sender, only the 'removed' flag
    await assertFails(updateDoc(doc(qiu('bob'), chat('alice_bob')), { removed: true }));
    await assertFails(updateDoc(doc(qiu('alice'), chat('alice_bob')), { removed: false }));
    await assertSucceeds(updateDoc(doc(qiu('alice'), chat('alice_bob')), { removed: true }));
    await assertFails(deleteDoc(doc(qiu('alice'), chat('alice_bob'))));
  });
});

// ---------------------------------------------------------------------------
describe('reviews', () => {
  const review = (reviewer, reviewee, extra = {}) => ({
    matchId: 'm1',
    reviewerId: reviewer,
    revieweeId: reviewee,
    rating: 5,
    comment: 'Great swap',
    createdAt: serverTimestamp(),
    ...extra,
  });

  test('a review is allowed after the trade is completed', async () => {
    await seedMatch({ status: 'completed' });
    await assertSucceeds(setDoc(doc(qiu('alice'), 'reviews/m1_alice_bob'), review('alice', 'bob')));
  });

  test('a review is rejected before the trade is completed', async () => {
    await seedMatch({ status: 'confirmed' });
    await assertFails(setDoc(doc(qiu('alice'), 'reviews/m1_alice_bob'), review('alice', 'bob')));
  });

  test('the document id must be matchId_reviewerUid_revieweeUid', async () => {
    await seedMatch({ status: 'completed' });
    await assertFails(setDoc(doc(qiu('alice'), 'reviews/whatever'), review('alice', 'bob')));
    await assertFails(setDoc(doc(qiu('alice'), 'reviews/m1_bob'), review('alice', 'bob')));
  });

  test('cannot review as someone else or rate yourself', async () => {
    await seedMatch({ status: 'completed' });
    await assertFails(setDoc(doc(qiu('alice'), 'reviews/m1_alice_bob'), review('bob', 'carol')));
    await assertFails(setDoc(doc(qiu('alice'), 'reviews/m1_alice_bob'), review('alice', 'alice')));
  });

  test('only cycle members can review or be reviewed', async () => {
    await seedMatch({ status: 'completed' });
    await assertFails(setDoc(doc(qiu('dave'), 'reviews/m1_dave'), review('dave', 'bob')));
    await assertFails(setDoc(doc(qiu('alice'), 'reviews/m1_alice_bob'), review('alice', 'dave')));
  });

  test('rating must be an integer from 1 to 5', async () => {
    await seedMatch({ status: 'completed' });
    for (const bad of [0, 6, 3.5, '5']) {
      await assertFails(setDoc(doc(qiu('alice'), 'reviews/m1_alice_bob'), review('alice', 'bob', { rating: bad })));
    }
  });

  test('comment is capped at 300 characters', async () => {
    await seedMatch({ status: 'completed' });
    await assertFails(setDoc(doc(qiu('alice'), 'reviews/m1_alice_bob'), review('alice', 'bob', { comment: 'x'.repeat(301) })));
    await assertSucceeds(setDoc(doc(qiu('alice'), 'reviews/m1_alice_bob'), review('alice', 'bob', { comment: 'x'.repeat(300) })));
  });

  test('createdAt must be the server time', async () => {
    await seedMatch({ status: 'completed' });
    await assertFails(setDoc(doc(qiu('alice'), 'reviews/m1_alice_bob'),
      review('alice', 'bob', { createdAt: Timestamp.fromDate(new Date('2020-01-01')) })));
  });

  test('unknown fields are rejected', async () => {
    await seedMatch({ status: 'completed' });
    await assertFails(setDoc(doc(qiu('alice'), 'reviews/m1_alice_bob'), review('alice', 'bob', { admin: true })));
  });

  test('reviews are permanent: no edits, no deletes', async () => {
    await seedMatch({ status: 'completed' });
    await assertSucceeds(setDoc(doc(qiu('alice'), 'reviews/m1_alice_bob'), review('alice', 'bob')));
    await assertFails(setDoc(doc(qiu('alice'), 'reviews/m1_alice_bob'), review('alice', 'bob', { rating: 1 })));
    await assertFails(deleteDoc(doc(qiu('alice'), 'reviews/m1_alice_bob')));
  });

  test('you can review each neighbour, but not someone you did not swap with', async () => {
    // cycle alice -> bob -> carol -> dave -> (alice)
    await seedMatch({
      status: 'completed',
      cycle: ['alice', 'bob', 'carol', 'dave'],
      reviewPairs: ['alice>bob', 'bob>alice', 'bob>carol', 'carol>bob',
                    'carol>dave', 'dave>carol', 'dave>alice', 'alice>dave'],
    });
    await assertSucceeds(setDoc(doc(qiu('alice'), 'reviews/m1_alice_bob'), review('alice', 'bob')));
    await assertSucceeds(setDoc(doc(qiu('alice'), 'reviews/m1_alice_dave'), review('alice', 'dave')));
    await assertFails(setDoc(doc(qiu('alice'), 'reviews/m1_alice_carol'), review('alice', 'carol')));
  });

  test('the id must name the reviewee', async () => {
    await seedMatch({ status: 'completed' });
    await assertFails(setDoc(doc(qiu('alice'), 'reviews/m1_alice_carol'), review('alice', 'bob')));
  });

  test('any QIU user can read reviews', async () => {
    await seed((db) => setDoc(doc(db, 'reviews/m1_alice_bob'), { revieweeId: 'bob', rating: 4 }));
    await assertSucceeds(getDoc(doc(qiu('dave'), 'reviews/m1_alice_bob')));
  });
});

// ---------------------------------------------------------------------------
describe('users', () => {
  test('a user can write their own document only', async () => {
    await assertSucceeds(setDoc(doc(qiu('alice'), 'users/alice'), { displayName: 'Alice' }));
    await assertFails(setDoc(doc(qiu('alice'), 'users/bob'), { displayName: 'Hacked' }));
  });

  test('a user can store their own consent choice', async () => {
    await assertSucceeds(setDoc(doc(qiu('alice'), 'users/alice'),
      { consentVersion: 1, consentAcceptedAt: serverTimestamp() }, { merge: true }));
  });

  test('QIU users can read other profiles one at a time', async () => {
    await seed((db) => setDoc(doc(db, 'users/bob'), { displayName: 'Bob' }));
    await assertSucceeds(getDoc(doc(qiu('alice'), 'users/bob')));
  });

  test('nobody can list the users collection', async () => {
    await seed((db) => setDoc(doc(db, 'users/bob'), { displayName: 'Bob' }));
    await assertFails(getDocs(collection(qiu('alice'), 'users')));
  });

  test('profile photos must be Google-hosted', async () => {
    const put = (extra) => setDoc(doc(qiu('alice'), 'users/alice'), { displayName: 'Alice', ...extra });
    await assertSucceeds(put({ photoUrl: 'https://lh3.googleusercontent.com/a/abc=s96-c' }));
    await assertSucceeds(put({ photoUrl: '' }));
    await assertFails(put({ photoUrl: 'https://evil.example/track.png?u=alice' }));
    await assertFails(put({ photoUrl: 'http://lh3.googleusercontent.com/a/abc' }));
    await assertFails(put({ displayName: 'x'.repeat(101) }));
  });

  test('the email cannot be stored on a profile', async () => {
    await assertFails(setDoc(doc(qiu('alice'), 'users/alice'),
      { displayName: 'Alice', email: 'alice@qiu.edu.my' }));
    await assertSucceeds(setDoc(doc(qiu('alice'), 'users/alice'),
      { displayName: 'Alice', photoUrl: '', lastSeen: serverTimestamp() }));
  });
});

// ---------------------------------------------------------------------------
describe('listing value range and photos', () => {
  const base = { ownerId: 'alice', status: 'active', ...GOOD };
  const L = 'listings/l1';

  test('a listing without a value is accepted (the backend suggests one)', async () => {
    await assertSucceeds(setDoc(doc(qiu('alice'), L), base));
  });

  test('owner may state their own range, marked as user', async () => {
    await assertSucceeds(setDoc(doc(qiu('alice'), L),
      { ...base, valueMin: 100, valueMax: 200, valueSource: 'user' }));
  });

  test('a client cannot claim an AI-sourced or unsourced value', async () => {
    await assertFails(setDoc(doc(qiu('alice'), L),
      { ...base, valueMin: 100, valueMax: 200, valueSource: 'ai' }));
    await assertFails(setDoc(doc(qiu('alice'), L), { ...base, valueMin: 100, valueMax: 200 }));
  });

  test('range must be numeric, ordered and bounded', async () => {
    const bad = [
      { valueMin: 300, valueMax: 200 },
      { valueMin: -1, valueMax: 200 },
      { valueMin: 1, valueMax: 1000000 },
      { valueMin: '100', valueMax: '200' },
    ];
    for (const b of bad) {
      await assertFails(setDoc(doc(qiu('alice'), L), { ...base, ...b, valueSource: 'user' }));
    }
  });

  test('a client cannot write valueEstimatedAt', async () => {
    await assertFails(setDoc(doc(qiu('alice'), L), { ...base, valueEstimatedAt: serverTimestamp() }));
  });

  test('editing other fields of an AI-valued listing still works', async () => {
    await seed((db) => setDoc(doc(db, L),
      { ...base, valueMin: 80, valueMax: 120, valueSource: 'ai' }));
    await assertSucceeds(updateDoc(doc(qiu('alice'), L), { item: 'acoustic guitar' }));
  });

  test('owner can override an AI range, but not forge the source back to ai', async () => {
    await seed((db) => setDoc(doc(db, L),
      { ...base, valueMin: 80, valueMax: 120, valueSource: 'ai' }));
    await assertSucceeds(updateDoc(doc(qiu('alice'), L),
      { valueMin: 150, valueMax: 250, valueSource: 'user' }));
    await assertFails(updateDoc(doc(qiu('alice'), L),
      { valueMin: 1, valueMax: 2, valueSource: 'ai' }));
  });

  test('changing the range without taking ownership of it is refused', async () => {
    await seed((db) => setDoc(doc(db, L),
      { ...base, valueMin: 80, valueMax: 120, valueSource: 'ai' }));
    await assertFails(updateDoc(doc(qiu('alice'), L), { valueMin: 1000, valueMax: 2000 }));
  });

  test('at most 3 photos', async () => {
    const u = (n) => Array.from({ length: n }, (_, i) => `https://example.com/${i}.jpg`);
    await assertSucceeds(setDoc(doc(qiu('alice'), L), { ...base, photoUrls: u(3) }));
    await assertFails(setDoc(doc(qiu('alice'), 'listings/l2'), { ...base, photoUrls: u(4) }));
  });
});

describe('graphCache', () => {
  test('clients cannot read or write the incremental graph cache', async () => {
    await seed((db) => setDoc(doc(db, 'graphCache/b0'), { buyers: {} }));
    await assertFails(getDoc(doc(qiu('alice'), 'graphCache/b0')));
    await assertFails(setDoc(doc(qiu('alice'), 'graphCache/b0'), { buyers: {} }));
    await assertFails(setDoc(doc(qiu('alice'), 'graphCache/meta'), { config: 'x' }));
  });
});

describe('reliability', () => {
  test('clients cannot read or write reliability scores', async () => {
    await seed((db) => setDoc(doc(db, 'reliability/alice'), { score: 70 }));
    await assertFails(getDoc(doc(qiu('alice'), 'reliability/alice')));
    await assertFails(setDoc(doc(qiu('alice'), 'reliability/alice'), { score: 100 }));
    await assertFails(updateDoc(doc(qiu('alice'), 'reliability/alice'), { score: 100 }));
  });

  test('a client cannot mark a match as already scored', async () => {
    await seedMatch({ penaltiesApplied: false });
    await assertFails(updateDoc(doc(qiu('alice'), MATCH), { penaltiesApplied: true }));
  });

  test('declining still works with the scoring flag present', async () => {
    await seedMatch({ penaltiesApplied: false });
    await assertSucceeds(updateDoc(doc(qiu('alice'), MATCH),
      { status: 'declined', declinedBy: 'alice' }));
  });
});
