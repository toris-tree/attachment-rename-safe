import 'dotenv/config';
import { REST, Routes } from 'discord.js';
import { commands } from './commands.js';
import { loadConfig } from './config.js';

// Public/guild deploy split (priority 6).
//   - Default profile "guild": commands are GUILD-scoped (current behavior).
//   - Profile "public": commands would be GLOBAL — but global deploy is GATED.
//     It is refused unless the operator explicitly opts in with `--global` or
//     ALLOW_GLOBAL_DEPLOY=true, so a profile flip alone can never publish
//     globally. Guild deploy stays the default and needs no extra flag.
const config = loadConfig(process.env);
const clientId = config.clientId;
const token = config.token;

if (!token || !clientId) {
  console.error('Missing DISCORD_TOKEN / DISCORD_CLIENT_ID in .env');
  process.exit(1);
}

const rest = new REST({ version: '10' }).setToken(token);

const wantGlobal = process.argv.includes('--global') || /^(1|true|yes|on)$/i.test(process.env.ALLOW_GLOBAL_DEPLOY || '');

try {
  if (config.commandScope === 'guild') {
    if (!config.guildId) {
      console.error('Guild deploy needs DISCORD_GUILD_ID in .env');
      process.exit(1);
    }
    await rest.put(Routes.applicationGuildCommands(clientId, config.guildId), { body: commands });
    console.log(`Deployed ${commands.length} commands to guild ${config.guildId} (profile=guild).`);
  } else {
    // commandScope === 'global' (profile=public)
    if (!wantGlobal) {
      console.error(
        'Refusing GLOBAL command deploy. Profile is "public" but global publishing is gated.\n' +
          'Re-run with --global (or ALLOW_GLOBAL_DEPLOY=true) to publish globally, or use a guild profile.',
      );
      process.exit(1);
    }
    await rest.put(Routes.applicationCommands(clientId), { body: commands });
    console.log(`Deployed ${commands.length} GLOBAL commands (profile=public).`);
  }
} catch (err) {
  console.error(err);
  process.exit(1);
}
