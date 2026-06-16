import { SlashCommandBuilder } from 'discord.js';
import { loadConfig } from './config.js';

const baseCommands = [
  new SlashCommandBuilder()
    .setName('toonsetup')
    .setDescription('Interactive setup wizard: count -> names -> ilevels'),

  new SlashCommandBuilder()
    .setName('toons')
    .setDescription('List your toons'),

  new SlashCommandBuilder()
    .setName('toonadd')
    .setDescription('Add one toon to your roster')
    .addStringOption(o => o.setName('name').setDescription('Toon name').setRequired(true))
    .addIntegerOption(o => o.setName('ilevel').setDescription('Item level').setRequired(true)),

  new SlashCommandBuilder()
    .setName('toondel')
    .setDescription('Remove one toon from your roster')
    .addStringOption(o => o.setName('name').setDescription('Toon name').setRequired(true).setAutocomplete(true)),

  new SlashCommandBuilder()
    .setName('toonedit')
    .setDescription('Edit toon name or ilevel')
    .addStringOption(o => o.setName('toon').setDescription('Current toon name').setRequired(true).setAutocomplete(true))
    .addStringOption(o => o.setName('field').setDescription('Field to edit').setRequired(true)
      .addChoices(
        { name: 'name', value: 'name' },
        { name: 'ilevel', value: 'ilevel' }
      ))
    .addStringOption(o => o.setName('value').setDescription('New value').setRequired(true)),

  new SlashCommandBuilder()
    .setName('addraid')
    .setDescription('Admin: add/update activity with required ilevel')
    .addStringOption(o => o.setName('name').setDescription('Activity name').setRequired(true))
    .addIntegerOption(o => o.setName('min_ilevel').setDescription('Required ilevel').setRequired(true)),

  new SlashCommandBuilder()
    .setName('activitylist')
    .setDescription('Admin: list all activities'),

  new SlashCommandBuilder()
    .setName('delraid')
    .setDescription('Admin: remove (deactivate) an activity by name')
    .addStringOption(o => o.setName('name').setDescription('Exact activity name').setRequired(true).setAutocomplete(true)),


  new SlashCommandBuilder()
    .setName('theme')
    .setDescription('Set raids theme color style')
    .addStringOption(o => o.setName('style').setDescription('Theme style').setRequired(true)
      .addChoices(
        { name: 'gold', value: 'gold' },
        { name: 'pink', value: 'pink' },
        { name: 'teal', value: 'teal' },
        { name: 'blue', value: 'blue' },
        { name: 'slate', value: 'slate' },
        { name: 'red', value: 'red' },
        { name: 'green', value: 'green' },
        { name: 'orange', value: 'orange' },
        { name: 'silver', value: 'silver' },
        { name: 'white', value: 'white' },
      )),

  new SlashCommandBuilder()
    .setName('raids')
    .setDescription('Show all your toons and their eligible activities in one message'),
  
  new SlashCommandBuilder()
    .setName('raidsleft')
    .setDescription('Show incomplete raids left for your top 6 toons'),

];

// Support/diagnostics commands (priority 4). Only registered when
// FLAG_DIAGNOSTICS_ENABLED=true, so the live guild bot's command set is
// unchanged by default. Admin-gated handlers live in src/index.js.
const diagnosticsCommands = [
  new SlashCommandBuilder()
    .setName('botinfo')
    .setDescription('Admin: bot health snapshot (db size, row counts, flags, uptime)'),

  new SlashCommandBuilder()
    .setName('diag')
    .setDescription('Admin: export everything stored for a given user (support)')
    .addStringOption(o => o.setName('user').setDescription('Discord user id').setRequired(true)),

  new SlashCommandBuilder()
    .setName('exportmydata')
    .setDescription('Export everything this bot stores about you (sent privately)'),
];

const config = loadConfig(process.env);

export const commands = [
  ...baseCommands,
  ...(config.flags.DIAGNOSTICS_ENABLED ? diagnosticsCommands : []),
].map(c => c.toJSON());
