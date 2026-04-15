#!/usr/bin/env node
import { google } from 'googleapis';

function arg(name) {
  const i = process.argv.indexOf(name);
  if (i === -1) return null;
  return process.argv[i + 1] ?? null;
}

const keyPath = arg('--key') || process.env.GOOGLE_SA_KEY_PATH;
const calendarId = arg('--calendar') || process.env.GOOGLE_CALENDAR_ID;

const fromArg = arg('--from') || 'now';
const toArg = arg('--to') || '+7d';
const durationMin = Number(arg('--duration-min') || '120');
const afterLocal = arg('--after') || null; // e.g. 20:00
const limit = Number(arg('--limit') || '5');
const timeZone = arg('--tz') || process.env.TZ || 'America/New_York';

if (!keyPath) {
  console.error('Missing --key <path> (or env GOOGLE_SA_KEY_PATH)');
  process.exit(2);
}
if (!calendarId) {
  console.error('Missing --calendar <calendarId> (or env GOOGLE_CALENDAR_ID)');
  process.exit(2);
}

function parseWindow(fromArg, toArg) {
  const now = new Date();
  const parse = (s) => {
    if (!s || s === 'now') return new Date(now);
    const m = /^\+(\d+)([smhd])$/.exec(s);
    if (m) {
      const n = Number(m[1]);
      const unit = m[2];
      const ms =
        unit === 's' ? n * 1000 :
        unit === 'm' ? n * 60 * 1000 :
        unit === 'h' ? n * 60 * 60 * 1000 :
        n * 24 * 60 * 60 * 1000;
      return new Date(now.getTime() + ms);
    }
    const d = new Date(s);
    if (!isNaN(d.getTime())) return d;
    throw new Error(`Unrecognized time: ${s}`);
  };
  return { timeMin: parse(fromArg), timeMax: parse(toArg) };
}

const { timeMin, timeMax } = parseWindow(fromArg, toArg);

const auth = new google.auth.GoogleAuth({
  keyFile: keyPath,
  scopes: ['https://www.googleapis.com/auth/calendar'],
});

const cal = google.calendar({ version: 'v3', auth });

// Query busy blocks
const fb = await cal.freebusy.query({
  requestBody: {
    timeMin: timeMin.toISOString(),
    timeMax: timeMax.toISOString(),
    timeZone,
    items: [{ id: calendarId }],
  }
});

const busy = fb.data.calendars?.[calendarId]?.busy ?? [];
const busyIntervals = busy
  .map(b => ({ start: new Date(b.start), end: new Date(b.end) }))
  .sort((a, b) => a.start - b.start);

// Build free intervals between busy blocks.
let cursor = new Date(timeMin);
const free = [];
for (const b of busyIntervals) {
  if (b.start > cursor) free.push({ start: new Date(cursor), end: new Date(b.start) });
  if (b.end > cursor) cursor = new Date(b.end);
}
if (cursor < timeMax) free.push({ start: new Date(cursor), end: new Date(timeMax) });

// Optionally filter for times after a local clock time (e.g., after 20:00).
function afterFilter(slot) {
  if (!afterLocal) return true;
  const m = /^(\d{1,2}):(\d{2})$/.exec(afterLocal);
  if (!m) return true;
  const hh = Number(m[1]);
  const mm = Number(m[2]);

  // Use Intl to get local date parts in the target timeZone.
  const fmt = new Intl.DateTimeFormat('en-US', {
    timeZone,
    hour12: false,
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit'
  });
  const parts = Object.fromEntries(fmt.formatToParts(slot.start).map(p => [p.type, p.value]));
  const localStartH = Number(parts.hour);
  const localStartM = Number(parts.minute);
  return (localStartH > hh) || (localStartH === hh && localStartM >= mm);
}

const needMs = durationMin * 60 * 1000;
const candidates = free
  .filter(afterFilter)
  .filter(s => (s.end - s.start) >= needMs)
  .slice(0, limit)
  .map(s => ({ start: s.start.toISOString(), end: s.end.toISOString() }));

console.log(JSON.stringify({
  calendarId,
  timeZone,
  timeMin: timeMin.toISOString(),
  timeMax: timeMax.toISOString(),
  durationMin,
  afterLocal,
  candidates,
}, null, 2));
