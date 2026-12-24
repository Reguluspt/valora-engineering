---
name: valora-worktree-resume
description: Resume an interrupted Valora worktree by verifying checkout identity, preserving valid changes and reconciling live authority before further edits.
---

# Worktree resume

1. Read the approved task and, if available, the verified [session checkpoint](../valora-session-handoff/SKILL.md). Verify absolute path, Git common dir, branch, HEAD/tree, status, changed paths, diff and bound resources read-only. Identify task-owned edits and preserve unknown or unrelated changes.
2. Reuse a current [live authority record](../valora-live-authority-bootstrap/SKILL.md) or refresh it. Resolve any mismatch in task, branch, source, baseline or resources before the affected action. Record exact evidence for any partial resume.
3. Checkpoint only the reviewed, explicit task allowlist within current commit authorization. Preserve a dirty but recoverable tree. Reconcile under the authorized baseline rule and revalidate checks tied to a changed HEAD.

Avoid broad staging, hard resets, cleanup, deletion, recreation or changes to another task worktree. A checkpoint is evidence, with no permission to restart agents or recover protected resources. Use approved read-only inspection and the [OpenViking profile](../../../docs/plan/VALORA_OPENVIKING_OPERATING_PROFILE_V1.md) when optional recall is useful.

After verifying Engineering authority, an authorized task may consult procedure `valora-worktree-resume` under the [Operations contract](../../../docs/plan/VALORA_OPERATIONS_CONTRACT.md#select-an-exact-release). Use this Engineering entrypoint when the pinned procedure cannot be verified.
