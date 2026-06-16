# Lost Ark Bot — v1 Done Checklist

Date: 2026-02-27
Status: ✅ Complete

## Build & Setup
- [x] Project scaffold created in `/home/tori/.openclaw/workspace/discord-lostark-bot`
- [x] Dependencies installed (`discord.js`, `better-sqlite3`, `dotenv`)
- [x] Environment template created (`.env.example`)
- [x] Command deploy script added (`src/deploy-commands.js`)

## Core Features
- [x] Interactive toon setup wizard (`/toonsetup`)
  - [x] Prompt flow: count → names → ilevels
  - [x] Saves roster per Discord user
- [x] Toon listing (`/toons`)
- [x] Toon editing (`/toonedit`)
  - [x] Rename toon
  - [x] Update iLevel
- [x] Activity rules (`/activityadd` admin)
  - [x] Add/update activity + required iLevel
- [x] iLevel eligibility view (`/activities`)
  - [x] Shows eligible activities per toon
  - [x] Interactive checkmark toggles

## Data Layer
- [x] SQLite DB initialized (`lostark.db`)
- [x] Tables created for users, toons, activities, completion checks
- [x] Basic upsert/update flows implemented

## Validation
- [x] End-to-end flow tested and confirmed by user
- [x] Marked as complete in session memory

## Nice-to-have Next (v1.1)
- [ ] Weekly reset for activity checkmarks
- [ ] Class/role metadata per toon
- [ ] Import/export roster command
- [ ] Channel-restriction policy for commands
- [ ] Summary dashboard command
