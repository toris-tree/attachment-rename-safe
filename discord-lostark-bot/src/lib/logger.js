// productization/lib/logger.js
//
// Minimal dependency-free JSON structured logger. One line per event keeps the
// systemd journal greppable and lets a future log shipper parse fields without
// regex. A `sink` is injectable so tests can capture output.

const LEVELS = { debug: 10, info: 20, warn: 30, error: 40 };

export function createLogger(opts = {}) {
  const minLevel = LEVELS[opts.level] ?? LEVELS.info;
  const sink = opts.sink ?? ((line) => process.stdout.write(line + '\n'));
  const base = opts.base ?? {};
  const now = opts.now ?? (() => new Date().toISOString());

  function emit(level, msg, fields) {
    if (LEVELS[level] < minLevel) return;
    const record = { ts: now(), level, msg, ...base, ...(fields || {}) };
    // Never let logging throw into the interaction path.
    try {
      sink(JSON.stringify(record));
    } catch {
      /* swallow */
    }
  }

  return {
    debug: (msg, f) => emit('debug', msg, f),
    info: (msg, f) => emit('info', msg, f),
    warn: (msg, f) => emit('warn', msg, f),
    error: (msg, f) => emit('error', msg, f),
    /** Derive a logger with additional permanent fields. */
    child: (extra) => createLogger({ ...opts, base: { ...base, ...extra } }),
  };
}
