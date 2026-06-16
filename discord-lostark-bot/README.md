# Discord Lost Ark Bot (Toon + iLevel Gating)

Built for your server/channel workflow.

## What this MVP does
- Interactive setup wizard per user:
  - `/toonsetup`
  - asks: count -> names -> ilevels
  - stores toons like `Toon1 (1740)`
- Toon list: `/toons`
- Edit toon name/ilevel: `/toonedit`
- Admin activity setup with iLevel gate: `/activityadd`
- Eligible activity checkboxes per toon: `/activities`
  - clickable toggles with checkmarks

## 1) Setup
```bash
cd /home/tori/.openclaw/workspace/discord-lostark-bot
cp .env.example .env
# edit .env with real values
npm install
npm run deploy:commands
npm start
```

## 2) Required Discord bot settings
In Discord Developer Portal for your bot:
- Enable intents:
  - Server Members Intent (optional for future)
  - Message Content Intent (**required** for wizard replies)
- OAuth scopes:
  - `bot`
  - `applications.commands`
- Bot permissions (minimum):
  - Send Messages
  - Read Message History
  - Use Slash Commands
  - Add Reactions (optional)

## 3) Commands
- `/toonsetup`
- `/toons`
- `/toonedit toon:<name> field:name|ilevel value:<newValue>`
- `/activityadd name:<activity> min_ilevel:<number>` (admin IDs only)
- `/activities toon:<name>`

## Notes
- Storage is local SQLite file: `lostark.db`.
- `/toonsetup` replaces existing toon list for that user each run.
- `ADMIN_USER_IDS` supports comma-separated Discord user IDs.

## Next upgrades (easy)
- per-activity weekly reset
- class/role per toon
- raid completion summary panel
- channel-restricted command usage
- import/export toon roster
