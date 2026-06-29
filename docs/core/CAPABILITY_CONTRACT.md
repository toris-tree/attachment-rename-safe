# OpenClaw Capability Contract

Every new or modified OpenClaw/Tori capability must define its boundary before implementation.

A capability means any behavior exposed through Tori, Signal, schedulers, agents, tools, host integrations, private-doc workflows, media workflows, infrastructure checks, or automation.

## Core Rule

No capability may be exposed to Tori, Signal, schedulers, agents, or automation without a scoped contract.

Preferred shape:

intent -> scoped adapter -> status/read path -> queue/stage path -> explicit execute path -> audit trail -> disable path

Forbidden shape:

natural language -> arbitrary shell/filesystem/service mutation

## Required Pre-Build Behavior

Before implementing a new capability or expanding an existing one:

1. Define the capability contract.
2. Identify the host/service class touched.
3. Separate read/status, queue/stage, and execute/mutate paths.
4. Add or identify a status/reporting command.
5. Add or identify a kill switch.
6. Preserve the existing manual workflow unless explicitly replacing it.
7. Use narrow adapters instead of broad shell or filesystem access.

## Required Fields

Each capability contract must define:

- capability_name
- purpose
- user_facing_intents_or_commands
- allowed_reads
- allowed_writes
- allowed_execution_wrappers
- forbidden_actions
- hosts_or_services_touched
- host_class
- signal_access
- scheduler_access
- confirmation_rules
- audit_log
- status_command
- kill_switch
- rollback_or_recovery
- privacy_and_secrets_boundary
- manual_workflow_preserved

## Command Classes

Each capability should separate:

- read/status: safe inspection and summaries
- queue/stage: reversible or inspectable staging
- execute/mutate: explicit state-changing action through a narrow wrapper

If a capability can mutate state, it must also provide a status/reporting path.

## Confirmation Rules

High-confidence, low-risk actions may proceed.

Require explicit confirmation for:

- destructive actions
- broad private-data exposure
- external messaging
- credential or token handling
- financial/trading execution
- critical infrastructure mutation
- ambiguous user intent
- host reboot/restart unless already authorized by host policy

## Signal Rule

Signal is a convenience surface, not an admin shell.

Signal may trigger scoped intents, status checks, queue/stage actions, and narrow execution wrappers.

Signal must not expose:

- arbitrary shell
- arbitrary PowerShell
- broad filesystem access
- unrestricted service control
- broad private-doc search
- unconfirmed external messaging
- unconfirmed destructive actions
- credential/token access

## Host Classes

- Zephy1: managed actions allowed after checks
- photo: managed actions allowed after checks
- cardigi: managed actions allowed after checks
- Zephy2: monitor-first; no autonomous restart or mutation unless explicit
- wg/AdGuard: critical network spine; read/alert only by default
- nas: alert if down; no autonomous reboot or mutation
- sf: leave alone

## Capability Template

capability_name:
purpose:
user_facing_intents_or_commands:
allowed_reads:
allowed_writes:
allowed_execution_wrappers:
forbidden_actions:
hosts_or_services_touched:
host_class:
signal_access:
scheduler_access:
confirmation_rules:
audit_log:
status_command:
kill_switch:
rollback_or_recovery:
privacy_and_secrets_boundary:
manual_workflow_preserved:

