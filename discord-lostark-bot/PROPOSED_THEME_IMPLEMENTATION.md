# Proposed Theme Implementation

## Goal
Make `/theme` reliably control the ANSI text color shown in `/raids` for each user.

## Design principles
- One slash option name forever: `style`
- One canonical set of stored theme values: `gold`, `purple`, `teal`
- One source of truth for color mapping
- `/raids` must always read the saved DB value at render time
- No autocomplete, aliases, or renamed theme values
- Refresh tracked raids messages after theme change

## Files to touch
- `src/commands.js`
- `src/index.js`
- `src/db.js`

## Proposed behavior

### `/theme`
Command:
- `/theme style:gold`
- `/theme style:purple`
- `/theme style:teal`

Handler flow:
1. Read `interaction.options.getString('style', true)`
2. Validate against canonical theme map
3. Save to DB
4. Confirm to user
5. Refresh tracked raids messages

### `/raids`
Render flow:
1. Call `getUserTheme(ownerId)`
2. Resolve against canonical theme map
3. Use selected ANSI code for raid-name text
4. Use matching embed color for the embed accent

## Proposed implementation

### 1) `src/index.js`
Create one constant near the top-level helpers:

```js
const THEMES = {
  gold:   { raidAnsi: '\u001b[2;33m', embedColor: 0xF1C40F },
  purple: { raidAnsi: '\u001b[0;35m', embedColor: 0x9B59B6 },
  teal:   { raidAnsi: '\u001b[0;36m', embedColor: 0x2A9D8F },
};
```

Then in the `/theme` handler:

```js
if (interaction.commandName === 'theme') {
  await interaction.deferReply({ flags: MessageFlags.Ephemeral });

  const style = interaction.options.getString('style', true);
  if (!THEMES[style]) {
    await interaction.editReply('Invalid theme. Try: gold, purple, teal.');
    return;
  }

  setUserTheme(uid, style);
  await interaction.editReply(`Theme set to **${style}**.`);
  await refreshTrackedRaidsMessages();
  return;
}
```

Then in `buildActivitiesView(...)`:

```js
const theme = getUserTheme(ownerId) || 'gold';
const activeTheme = THEMES[theme] || THEMES.gold;
```

And continue using:

```js
const ansiRaidColor = (_name) => activeTheme.raidAnsi;
```

and:

```js
.setColor(activeTheme.embedColor)
```

### 2) `src/commands.js`
Use fixed choices only:

```js
new SlashCommandBuilder()
  .setName('theme')
  .setDescription('Set raids theme color style')
  .addStringOption(o => o.setName('style').setDescription('Theme style').setRequired(true)
    .addChoices(
      { name: 'gold', value: 'gold' },
      { name: 'purple', value: 'purple' },
      { name: 'teal', value: 'teal' },
    )),
```

### 3) `src/db.js`
Validate against exactly the same canonical values:

```js
const VALID_THEMES = new Set(['gold', 'purple', 'teal']);

export function getUserTheme(discordId) {
  const row = getUserThemeStmt.get(discordId);
  return VALID_THEMES.has(row?.theme) ? row.theme : 'gold';
}

export function setUserTheme(discordId, theme) {
  const v = VALID_THEMES.has(theme) ? theme : 'gold';
  ensureUser(discordId);
  return setUserThemeStmt.run(v, discordId);
}
```

## Why this should work
Because it removes the failure modes that broke the current setup:
- no `name` vs `style` mismatch
- no alias-map drift (`white`, `blue`, `slate`, etc.)
- no autocomplete interaction path
- no DB values outside the renderer's supported set
- one theme value saved, one theme value rendered

## Limits to be aware of
- The colored text is only reliable inside a Discord ```ansi code block
- Discord supports a limited set of ANSI colors, not arbitrary custom hex text colors
- The embed accent can be any hex color, but the raid-name text color cannot
- Mobile/desktop rendering may differ slightly

## Test plan
1. Deploy slash commands
2. Restart bot
3. Run `/theme style:teal`
4. Verify DB saves `teal`
5. Run `/raids`
6. Confirm raid names in the ANSI block render teal/cyan
7. Repeat for `gold` and `purple`
8. Confirm invalid values cannot be entered via slash UI

## Optional safety improvement
Add a tiny log line in the theme handler:

```js
console.log('[theme]', { uid, style });
```

That makes future failures obvious in logs.
