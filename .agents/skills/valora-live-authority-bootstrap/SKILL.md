---
name: valora-live-authority-bootstrap
description: Verify live baseline, CODEX, exact CI, accepted task authority and assigned worktree before a material Valora action.
---

# Live authority bootstrap

1. Identify the contracted action and recorded baseline, and inspect the assigned worktree, branch, Git common dir, HEAD/tree, status and bound resources. Compare to the approved task and read applicable CODEX sections from the verified baseline.
2. Fetch origin. Verify live main SHA, CODEX blob and CI head, attempt, completion and SUCCESS. Separately verify the execution baseline if the contract names one. CI from a parent or another attempt cannot certify the required SHA.
3. Check the accepted PO decision and the applicable Issue/PR/gate. A task without a required Issue records the reason. A missing ticket mandated by the contract blocks that action. Verify permission for the next write, dispatch or Gate transition.
4. Compare live facts to the checkpoint and contract. Report mismatches and block dependent work until reconciled under existing authority.

Return:

```text
PROJECT AUTHORITY READY: YES/NO
Live main / CODEX blob:
Exact-main CI (run / attempt / SHA / result):
Assigned baseline and exact CI, if different:
Task / Issue or disposition / PR / gate:
Worktree / common dir / branch / HEAD / tree / status:
Authority / bound resources / conflicts:
Next authorized action:
```

When called by [session bootstrap](../valora-session-bootstrap/SKILL.md), return this record to the caller. When called alone, display it. Use the [OpenViking profile](../../../docs/plan/VALORA_OPENVIKING_OPERATING_PROFILE_V1.md) after live verification if needed.

After verifying Engineering authority, an authorized task may consult procedure `valora-live-authority-bootstrap` under the [Operations contract](../../../docs/plan/VALORA_OPERATIONS_CONTRACT.md#select-an-exact-release). Use this Engineering entrypoint when the pinned procedure cannot be verified.
