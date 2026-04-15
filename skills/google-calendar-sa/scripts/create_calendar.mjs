#!/usr/bin/env node
import { google } from 'googleapis';

function arg(name) {
  const i = process.argv.indexOf(name);
  if (i === -1) return null;
  return process.argv[i + 1] ?? null;
}

const keyPath = arg('--key') || process.env.GOOGLE_SA_KEY_PATH;
const summary = arg('--summary') || "Tori's Calendar";
const timeZone = arg('--tz') || process.env.TZ || 'America/New_York';

if (!keyPath) {
  console.error('Missing --key <path> (or env GOOGLE_SA_KEY_PATH)');
  process.exit(2);
}

const auth = new google.auth.GoogleAuth({
  keyFile: keyPath,
  scopes: ['https://www.googleapis.com/auth/calendar'],
});

const calendar = google.calendar({ version: 'v3', auth });

const res = await calendar.calendars.insert({
  requestBody: {
    summary,
    timeZone,
  },
});

console.log(JSON.stringify({
  created: {
    id: res.data.id,
    summary: res.data.summary,
    timeZone: res.data.timeZone,
  }
}, null, 2));
