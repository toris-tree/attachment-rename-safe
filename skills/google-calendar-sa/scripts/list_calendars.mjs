#!/usr/bin/env node
import { google } from 'googleapis';

function arg(name) {
  const i = process.argv.indexOf(name);
  if (i === -1) return null;
  return process.argv[i + 1] ?? null;
}

const keyPath = arg('--key') || process.env.GOOGLE_SA_KEY_PATH;
if (!keyPath) {
  console.error('Missing --key <path> (or env GOOGLE_SA_KEY_PATH)');
  process.exit(2);
}

const auth = new google.auth.GoogleAuth({
  keyFile: keyPath,
  // Use full calendar scope so the same key can be used for read + write flows.
  scopes: ['https://www.googleapis.com/auth/calendar'],
});

const calendar = google.calendar({ version: 'v3', auth });

const res = await calendar.calendarList.list({
  maxResults: 250,
});

const items = res.data.items ?? [];

// Minimal, stable output for piping.
const out = items.map(c => ({
  id: c.id,
  summary: c.summary,
  primary: c.primary ?? false,
  accessRole: c.accessRole,
}));

console.log(JSON.stringify({ calendars: out }, null, 2));
