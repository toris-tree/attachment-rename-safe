// productization/lib/toonlimits.js
//
// Toon-limit enforcement that LOCKS overflow toons instead of deleting them.
//
// WHY
// ---
// If a paying user lapses to free, deleting their extra toons would be data
// loss and a support nightmare. Instead we mark overflow toons "locked":
// hidden from active panels / read-only, fully restored the moment they
// re-subscribe. These are pure functions over plain roster arrays so they unit
// test without a DB; the staging bot persists the decisions via a `locked`
// column (added by migration 0002, only to non-prod DBs).
//
// A toon object here is at least: { id, name, ilevel, locked? }

/** Live bot's display ordering: highest ilevel first, then name A->Z. */
export function retentionComparator(a, b) {
  if (b.ilevel !== a.ilevel) return b.ilevel - a.ilevel;
  return String(a.name).localeCompare(String(b.name));
}

export function orderForRetention(toons) {
  return [...toons].sort(retentionComparator);
}

/**
 * Split a roster into the toons that stay active vs. the overflow to lock.
 * Pinned ids are always kept active (so a user can choose which to keep) and
 * count against the limit first.
 * @param {Array<object>} toons
 * @param {number} limit  effective max (Infinity = unlimited)
 * @param {{pinnedIds?: Iterable<string|number>}} [opts]
 * @returns {{active: object[], locked: object[]}}
 */
export function partitionRoster(toons, limit, opts = {}) {
  if (!Number.isFinite(limit)) return { active: [...toons], locked: [] };

  const pinned = new Set([...(opts.pinnedIds ?? [])].map(String));
  const pinnedToons = toons.filter((t) => pinned.has(String(t.id)));
  const rest = orderForRetention(toons.filter((t) => !pinned.has(String(t.id))));

  const active = [];
  // Pinned toons take priority but still cannot exceed the limit.
  for (const t of orderForRetention(pinnedToons)) {
    if (active.length < limit) active.push(t);
  }
  for (const t of rest) {
    if (active.length < limit) active.push(t);
  }

  const activeIds = new Set(active.map((t) => String(t.id)));
  const locked = toons.filter((t) => !activeIds.has(String(t.id)));
  return { active, locked };
}

/** Can a user with this many ACTIVE toons add one more? */
export function canAddToon(activeCount, limit) {
  if (!Number.isFinite(limit)) return true;
  return activeCount < limit;
}

/**
 * Decision + user-facing copy for an /toonadd or /toonsetup attempt.
 * @returns {{allowed: boolean, reason: string, upsell: boolean}}
 */
export function addToonDecision(activeCount, limit, planName = 'Free') {
  if (canAddToon(activeCount, limit)) {
    return { allowed: true, reason: '', upsell: false };
  }
  return {
    allowed: false,
    upsell: true,
    reason:
      `You've reached your ${planName} plan limit of ${limit} toons. ` +
      `Existing toons are safe — upgrade to track more, or remove one first.`,
  };
}

/**
 * Compute lock-state changes to persist after a plan change. Returns only the
 * toons whose locked flag should flip, so the caller writes the minimum.
 * @returns {Array<{id: any, name: string, locked: boolean, changed: boolean}>}
 */
export function reconcileLockState(toons, limit, opts = {}) {
  const { locked } = partitionRoster(toons, limit, opts);
  const shouldLock = new Set(locked.map((t) => String(t.id)));
  return toons.map((t) => {
    const nextLocked = shouldLock.has(String(t.id));
    const wasLocked = Boolean(t.locked);
    return { id: t.id, name: t.name, locked: nextLocked, changed: nextLocked !== wasLocked };
  });
}
