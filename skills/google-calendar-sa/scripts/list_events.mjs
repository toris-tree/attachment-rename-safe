#!/usr/bin/env node
import { google } from 'googleapis';

function arg(name) {
  const i = process.argv.indexOf(name);
  if (i === -1) return null;
  return process.argv[i + 1] ?? null;
}

function parseWindow(fromArg, toArg) {
  const now = new Date();

  const parse = (s) => {
    if (!s || s === 'now') return new Date(now);
    // +2h, +30m, +1d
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
    // ISO date/time
    const d = new Date(s);
    if (!isNaN(d.getTime())) return d;
    throw new Error(`Unrecognized time: ${s} (use now, +2h, +30m, or ISO)`);
  };

  const timeMin = parse(fromArg);
  const timeMax = parse(toArg);
  return { timeMin, timeMax };
}

const keyPath = arg('--key') || process.env.GOOGLE_SA_KEY_PATH;
const calendarId = arg('--calendar') || process.env.GOOGLE_CALENDAR_ID;
const fromArg = arg('--from') || 'now';
const toArg = arg('--to') || '+2h';

if (!keyPath) {
  console.error('Missing --key <path> (or env GOOGLE_SA_KEY_PATH)');
  process.exit(2);
}
if (!calendarId) {
  console.error('Missing --calendar <calendarId> (or env GOOGLE_CALENDAR_ID). Use list_calendars.mjs to discover.');
  process.exit(2);
}

let window;
try {
  window = parseWindow(fromArg, toArg);
} catch (e) {
  console.error(String(e?.message || e));
  process.exit(2);
}

const auth = new google.auth.GoogleAuth({
  keyFile: keyPath,
  // Use full calendar scope so the same key can be used for read + write flows.
  scopes: ['https://www.googleapis.com/auth/calendar'],
});

const calendar = google.calendar({ version: 'v3', auth });

const res = await calendar.events.list({
  calendarId,
  timeMin: window.timeMin.toISOString(),
  timeMax: window.timeMax.toISOString(),
  singleEvents: true,
  orderBy: 'startTime',
  maxResults: 50,
});

const items = res.data.items ?? [];
const out = items.map(ev => {
  const start = ev.start?.dateTime || ev.start?.date || null;
  const end = ev.end?.dateTime || ev.end?.date || null;
  return {
    id: ev.id,
    summary: ev.summary || '(no title)',
    start,
    end,
    location: ev.location || null,
    status: ev.status || null,
    htmlLink: ev.htmlLink || null,
    organizer: ev.organizer?.email || null,
  };
});

console.log(JSON.stringify({
  calendarId,
  timeMin: window.timeMin.toISOString(),
  timeMax: window.timeMax.toISOString(),
  events: out,
}, null, 2));
