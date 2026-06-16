import 'dotenv/config';
import { REST, Routes } from 'discord.js';
import { commands } from '../src/commands.js';

const token = process.env.DISCORD_TOKEN;
const clientId = process.env.DISCORD_CLIENT_ID;

// Comma-separated list: DISCORD_GUILD_IDS=111,222
const guildIds = (process.env.DISCORD_GUILD_IDS || '')
  .split(',')
  .map(s => s.trim())
  .filter(Boolean);

if (!token) throw new Error('Missing DISCORD_TOKEN');
if (!clientId) throw new Error('Missing DISCORD_CLIENT_ID');
if (!guildIds.length) throw new Error('Missing DISCORD_GUILD_IDS (comma-separated)');

const rest = new REST({ version: '10' }).setToken(token);

for (const guildId of guildIds) {
  await rest.put(
    Routes.applicationGuildCommands(clientId, guildId),
    { body: commands },
  );
  console.log(`✅ Deployed ${commands.length} commands to guild ${guildId}`);
}
