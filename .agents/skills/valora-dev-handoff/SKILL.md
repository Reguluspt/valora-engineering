---
name: valora-dev-handoff
description: Validate direct Valora Dev delivery in the same Codex session or prepare a complete prompt when Dev work crosses a session or recipient.
---

# Dev delivery

[Apply P08–P09 and P13 to Dev assignment](../../../docs/plan/VALORA_PM_OPERATING_PLAYBOOK_V1.md#before-implementation). Record USE, PARTIAL or NO with reason. Carry relevant skill requirements into the worker contract. Initiate eligible work without another prompt using the authorized V4.1 route. Check activation separately from certification. Preserve a single writer and the end-of-turn boundary.

1. Apply [session bootstrap](../valora-session-bootstrap/SKILL.md) once per applicable decision checkpoint and validate [Definition of Ready](../../../docs/plan/VALORA_AGENT_OPERATING_PROTOCOL_V2.md#definition-of-ready-and-stage-contracts). Use the [Compact Task Contract](../../../docs/plan/VALORA_COMPACT_TASK_CONTRACT_TEMPLATE.md) for baseline/CI, risk, named authority, worktree, scope, acceptance, resource/Git permission and STOP. For docs/tooling, record tooling boundaries and N/A reasons for product-only clauses.
2. Choose delivery under the [protocol](../../../docs/plan/VALORA_AGENT_OPERATING_PROTOCOL_V2.md#direct-devcodex-handoff-states):
   - **Direct** in the same session. Use the accepted contract with model, reasoning, selection reason and escalation. Carry compact OpenViking policy. Record authority, contract version, recipient role, acknowledgement and observed execution. Use existing Issue/PR evidence when required.
   - **Transfer** to another session or recipient. Provide the complete prompt below. A new assignment records the appropriate GitHub Issue/PR and delivery of the prompt to PO. Record Dev receipt and observed execution. For the same task after transfer, reuse the authority record and recover a verified checkpoint using [session handoff](../valora-session-handoff/SKILL.md).
3. Freeze and deliver according to the task's Local Saturation, configured CI and review order. Record evidence and First Push Maturity. Candidate ready requires required reviews, findings adjudication and exact-head CI SUCCESS. Gate Review is the next decision. Integration is a separate explicit authority.

## Transfer prompt

Begin every complete transfer prompt, including corrections, with:

```text
CODEX MODEL
Model: <exact model>
Reasoning: <effort>

Selection reason:
<bounded purpose and reason>

Escalation:
<condition and approved destination, or STOP to Gate Owner>
```

Then invoke `$valora-session-bootstrap` and reference the exact contract, compact [OpenViking policy](../../../docs/plan/VALORA_OPENVIKING_OPERATING_PROFILE_V1.md#mcp-usage-block) and relevant task-specific skills. Add the verified checkpoint when continuing another session, and note authority changes if any. Missing fields invalidate the transfer prompt. A branch or Issue alone never proves receipt.

Select and verify the exact model under the [model and cost policy](../../../docs/plan/VALORA_AGENT_OPERATING_PROTOCOL_V2.md#model-subagent-and-cost-policy). GPT-6.2 Sol remains the default for serious Dev work. Record catalog evidence, requested/observed model and effort, approved escalation, and measured usage when available. Preserve historical delivered prompts.

For frontend scope, name the [Frontend Architecture Rule](../../../docs/architecture/VALORA_FRONTEND_ARCHITECTURE_RULE.md) and task-applicable acceptance checks. For optional advisory subagents, record permissions, immutable evidence identity, budget, usage disposition and verification. Codex owns verification; one contract-authorized OpenCode worker may implement within the bounded worktree. Independent review dispatch belongs to [High-risk Gate Review](../valora-high-risk-gate-review/SKILL.md) or the applicable review contract.

Before first push, [saturate locally](../../../docs/plan/VALORA_AGENT_OPERATING_PROTOCOL_V2.md#local-saturation-gate) or obtain a supported [Early Push Exception](../../../docs/plan/VALORA_AGENT_OPERATING_PROTOCOL_V2.md#early-push-exception). Before freeze verify current baseline, bounded scope, worktree cleanliness and raw evidence. For pending CI/reviewers, hand off monitoring under [GOV-01](../../../docs/plan/VALORA_AGENT_OPERATING_PROTOCOL_V2.md#async-ci-and-failure-classification). Preserve stage/WIP boundaries and any stronger delivery requirements in the task contract.

After verifying Engineering authority, an authorized task may consult procedure `valora-dev-handoff` under the [Operations contract](../../../docs/plan/VALORA_OPERATIONS_CONTRACT.md#select-an-exact-release). Use this Engineering entrypoint when the pinned procedure cannot be verified.
