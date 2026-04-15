#!/usr/bin/env node
import { google } from 'googleapis';

function arg(name) {
  const i = process.argv.indexOf(name);
  if (i === -1) return null;
  return process.argv[i + 1] ?? null;
}

const keyPath = arg('--key') || process.env.GOOGLE_SA_KEY_PATH;
const calendarId = arg('--calendar') || process.env.GOOGLE_CALENDAR_ID;

const summary = arg('--summary');
const start = arg('--start'); // RFC3339/ISO with offset (recommended)
const end = arg('--end');
const timeZone = arg('--tz') || process.env.TZ || 'America/New_York';
const location = arg('--location');
const description = arg('--description');

if (!keyPath) {
  console.error('Missing --key <path> (or env GOOGLE_SA_KEY_PATH)');
  process.exit(2);
}
if (!calendarId) {
  console.error('Missing --calendar <calendarId> (or env GOOGLE_CALENDAR_ID)');
  process.exit(2);
}
if (!summary || !start || !end) {
  console.error('Missing required fields: --summary, --start, --end');
  process.exit(2);
}

const auth = new google.auth.GoogleAuth({
  keyFile: keyPath,
  scopes: ['https://www.googleapis.com/auth/calendar'],
});

const calendar = google.calendar({ version: 'v3', auth });

const res = await calendar.events.insert({
  calendarId,
  requestBody: {
    summary,
    location: location || undefined,
    description: description || undefined,
    start: { dateTime: start, timeZone },
    end: { dateTime: end, timeZone },
  }
});

console.log(JSON.stringify({
  created: {
    id: res.data.id,
    summary: res.data.summary,
    htmlLink: res.data.htmlLink,
    start: res.data.start?.dateTime || res.data.start?.date,
    end: res.data.end?.dateTime || res.data.end?.date,
  }
}, null, 2));
