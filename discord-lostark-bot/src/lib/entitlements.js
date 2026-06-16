// productization/lib/entitlements.js
//
// Entitlement / subscription abstraction.
//
// GOAL
// ----
// Give the bot ONE place to ask "what plan is this user on?" without coupling
// to Discord Premium Apps today. Free public beta uses FreeTierProvider (every
// user -> FREE). When the bot later monetizes via Discord Premium Apps, flip
// FLAG_PREMIUM_ENABLED and supply a SKU + an entitlement fetcher; nothing else
// in the bot changes.
//
// The provider is dependency-injected (it receives an async fetchEntitlements
// function) so it is fully testable without a live Discord connection.

/** Plan definitions. Limits are the *plan caps*; the TOON_LIMIT_ENFORCED flag
 *  decides whether caps are actually applied (see effectiveMaxToons). */
export const PLANS = Object.freeze({
  FREE: Object.freeze({
    id: 'free',
    name: 'Free',
    maxToons: 6,
    features: Object.freeze(new Set(['core'])),
  }),
  PREMIUM: Object.freeze({
    id: 'premium',
    name: 'Premium',
    maxToons: 24, // Lost Ark roster ceiling; matches /toonsetup's 1-24 range.
    features: Object.freeze(new Set(['core', 'priority_support', 'extra_toons'])),
  }),
});

/** Base interface. Subclasses implement getPlan(userId, ctx) -> Promise<Plan>. */
export class EntitlementProvider {
  // eslint-disable-next-line no-unused-vars
  async getPlan(_userId, _ctx = {}) {
    throw new Error('not implemented');
  }
}

/** Everyone is FREE. Used for the private MVP and free public beta. */
export class FreeTierProvider extends EntitlementProvider {
  async getPlan() {
    return PLANS.FREE;
  }
}

/**
 * Maps Discord entitlements for a configured SKU to the PREMIUM plan.
 * @param {object} opts
 * @param {string} opts.skuId           SKU that grants premium.
 * @param {(userId:string)=>Promise<Array<object>>} opts.fetchEntitlements
 *        Returns the user's entitlement records (e.g. from the Discord API).
 * @param {()=>number} [opts.now]       Injectable clock (ms) for testing.
 */
export class DiscordPremiumProvider extends EntitlementProvider {
  constructor({ skuId, fetchEntitlements, now = Date.now }) {
    super();
    if (!skuId) throw new Error('DiscordPremiumProvider requires a skuId');
    if (typeof fetchEntitlements !== 'function') {
      throw new Error('DiscordPremiumProvider requires fetchEntitlements()');
    }
    this.skuId = String(skuId);
    this.fetchEntitlements = fetchEntitlements;
    this.now = now;
  }

  _isActive(ent) {
    if (String(ent.sku_id ?? ent.skuId) !== this.skuId) return false;
    if (ent.deleted) return false;
    const ends = ent.ends_at ?? ent.endsAt;
    if (ends && Date.parse(ends) <= this.now()) return false; // expired
    const starts = ent.starts_at ?? ent.startsAt;
    if (starts && Date.parse(starts) > this.now()) return false; // not yet active
    return true;
  }

  async getPlan(userId) {
    let ents = [];
    try {
      ents = (await this.fetchEntitlements(userId)) || [];
    } catch {
      // Fail OPEN to FREE: a billing API hiccup must never lock a user out of
      // the free experience or crash an interaction.
      return PLANS.FREE;
    }
    return ents.some((e) => this._isActive(e)) ? PLANS.PREMIUM : PLANS.FREE;
  }
}

/**
 * Pick a provider from config + injected deps. Returns FreeTierProvider unless
 * premium is explicitly enabled AND fully configured.
 * @param {object} config  result of loadConfig()
 * @param {{ fetchEntitlements?: Function, now?: Function }} [deps]
 */
export function resolveProvider(config, deps = {}) {
  if (config.flags?.PREMIUM_ENABLED && config.premiumSkuId && deps.fetchEntitlements) {
    return new DiscordPremiumProvider({
      skuId: config.premiumSkuId,
      fetchEntitlements: deps.fetchEntitlements,
      now: deps.now,
    });
  }
  return new FreeTierProvider();
}

/**
 * Effective toon cap given a plan and the enforcement flag.
 * When TOON_LIMIT_ENFORCED is off, returns Infinity (current MVP behavior).
 */
export function effectiveMaxToons(plan, config) {
  if (!config.flags?.TOON_LIMIT_ENFORCED) return Infinity;
  return plan?.maxToons ?? PLANS.FREE.maxToons;
}
