// productization/lib/customid.js
//
// Versioned custom_id codec with stale-view detection.
//
// PROBLEM THIS SOLVES
// -------------------
// The live bot emits custom_ids like `toonnav:OWNER:next:ID` with NO schema
// version. When the code is redeployed and the component layout changes, every
// button on every message already posted in Discord still carries the OLD
// custom_id. Clicking one hits a handler that may mis-parse it -> the generic
// "Something failed" error, with no way to tell "old panel" from "real bug".
//
// This codec adds an explicit version segment and a decoder that flags stale
// or legacy ids so the bot can SELF-HEAL: re-render a fresh panel instead of
// erroring. It is backward-compatible: it decodes the live unversioned format
// as version 0 (legacy) and marks it stale.
//
// WIRE FORMAT
//   versioned : "<kind>:v<N>:<owner>:<arg0>:<arg1>:..."
//   legacy    : "<kind>:<owner>:<arg0>:..."   (live bot's current format)

export const CUSTOM_ID_VERSION = 1;
export const MAX_CUSTOM_ID_LENGTH = 100; // Discord hard limit.

const VERSION_RE = /^v(\d+)$/;

function assertSegment(value, label) {
  const s = String(value);
  if (s.includes(':')) {
    throw new Error(`custom_id ${label} may not contain ':' (got ${JSON.stringify(s)})`);
  }
  return s;
}

/**
 * Build a versioned custom_id.
 * @param {string} kind   handler discriminator, e.g. "toonnav"
 * @param {string} owner  discord user id that owns the panel
 * @param {Array<string|number>} [args]
 * @param {{version?: number}} [opts]
 * @returns {string}
 */
export function encode(kind, owner, args = [], opts = {}) {
  const version = opts.version ?? CUSTOM_ID_VERSION;
  const parts = [
    assertSegment(kind, 'kind'),
    `v${version}`,
    assertSegment(owner, 'owner'),
    ...args.map((a, i) => assertSegment(a, `arg[${i}]`)),
  ];
  const id = parts.join(':');
  if (id.length > MAX_CUSTOM_ID_LENGTH) {
    throw new Error(
      `custom_id exceeds ${MAX_CUSTOM_ID_LENGTH} chars (${id.length}): ${id}`,
    );
  }
  return id;
}

/**
 * Parse any custom_id (versioned or legacy).
 * @param {string} customId
 * @returns {{
 *   valid: boolean, version: number, kind: string, owner: string,
 *   args: string[], legacy: boolean, stale: boolean
 * }}
 */
export function decode(customId) {
  const empty = {
    valid: false, version: -1, kind: '', owner: '', args: [],
    legacy: false, stale: true,
  };
  if (typeof customId !== 'string' || customId.length === 0) return empty;

  const segs = customId.split(':');
  if (segs.length < 2) return { ...empty, kind: segs[0] ?? '' };

  const [kind, maybeVersion, ...rest] = segs;
  const vm = VERSION_RE.exec(maybeVersion);

  if (vm) {
    const version = Number(vm[1]);
    const [owner = '', ...args] = rest;
    return {
      valid: true,
      version,
      kind,
      owner,
      args,
      legacy: false,
      stale: version !== CUSTOM_ID_VERSION,
    };
  }

  // No version segment -> the live bot's legacy format: kind:owner:...args
  const owner = maybeVersion;
  return {
    valid: true,
    version: 0,
    kind,
    owner,
    args: rest,
    legacy: true,
    stale: true, // any legacy id is, by definition, from before versioning
  };
}

/** Convenience: would clicking this id require a self-heal re-render? */
export function isStale(customId) {
  return decode(customId).stale;
}
