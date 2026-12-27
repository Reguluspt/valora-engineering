---
name: valora-session-bootstrap
description: Validate a Valora session or direct role transition before implementation, review, optional recall or resumption after a material change.
---

# Session bootstrap

[Before implementation apply P07–P09 and P13](../../../docs/plan/VALORA_PM_OPERATING_PLAYBOOK_V1.md#before-implementation). Report skills by stage, Matt Pocock fit and omissions, OpenCode assignment, model, acceptance and STOP. Announce additions before use. Proceed within existing authority.

1. Identify [direct delivery or real handoff](../../../docs/plan/VALORA_AGENT_OPERATING_PROTOCOL_V2.md#direct-devcodex-handoff-states). For Dev delivery validate the Compact Task Contract and model declaration with [Dev handoff](../valora-dev-handoff/SKILL.md). If resuming another session, accept a verified task-local checkpoint through [session handoff](../valora-session-handoff/SKILL.md).
2. Use [live authority bootstrap](../valora-live-authority-bootstrap/SKILL.md) for the readiness record. Reuse an applicable record across role changes in the same session. Refresh facts at a new session, a material change and decision-time boundaries under the [operating protocol](../../../docs/plan/VALORA_AGENT_OPERATING_PROTOCOL_V2.md#gate-owner-session-startup-and-rebaseline).
3. Read relevant verified CODEX sections and named task authority. Confirm DoR, the action's permissions, applicable scope and selected skills. Resolve conflicts before writing source or dispatching a gate.
4. Carry [VALORA_LEAN_MCP](../../../docs/plan/VALORA_OPENVIKING_OPERATING_PROFILE_V1.md#mcp-usage-block). Recall is optional after bootstrap. Keep automatic recall/capture/injection off, with no secrets, client data or volatile state in memory.

Apply [V4.1](../../../docs/plan/VALORA_AGENT_OPERATING_PROTOCOL_V4_1.md): verify runtime with the actual permission profile, requested/observed model and effort, one primary UUID, and required contract identifiers when resuming. Produce one readiness result and the next authorized action. Bootstrap supplies no new authority.

After verifying Engineering authority, an authorized task may consult procedure `valora-session-bootstrap` under the [Operations contract](../../../docs/plan/VALORA_OPERATIONS_CONTRACT.md#select-an-exact-release). Use this Engineering entrypoint when the pinned procedure cannot be verified.
