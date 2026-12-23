# CI backend compatibility and two-lane rollout

This change prepares the verifier and splits the backend fixture entry points. PR A retains the certified V1 .github/workflows/ci.yml and legacy regression/security commands. The V2 job layout is a prospective PR B change. GitHub Actions uses the verifier present on main to evaluate PR evidence, so PR B follows exact-main certification of PR A.

## Accepted evidence

- The verifier selects V1 or V2 using the exact workflow Git blob. A different workflow on the PR requires the existing independently approved base:head:blob value. An unknown blob fails validation even if the protected variable matches it. Returning from V2 to V1 also requires exact approval when the workflow blob changes. There is no version fallback.
- V2 FULL retains the required backend check and adds backend-regression and backend-security. backend inspects both job results and reconciles evidence. Both dependency/security scans remain required. V2 LIGHT requires both heavy lanes and the server-foundation job to be skipped under the existing static eligibility and protected opt-in. The lightweight required jobs and scans still run.
- Intermediate V2 artifact names include run ID, attempt, and lane. Each ZIP contains exactly lane.json and is bound through GitHub metadata and digest. Identity distinguishes source HEAD/tree from the workflow event SHA. For PR runs, the event SHA is compared across the lanes but does not authorize the candidate. The verifier uses trusted Git and the API-published run HEAD, PR, base, tree, workflow blob, and attempt for candidate authorization.
- Regression executes the ordinary backend/T1 selection. Security executes SEC T2/T3, B1 and B2 sequentially within its lane and collects the full inventory independently. The verifier checks exact disjoint coverage, assignment of each node to its expected phase, every setup/call/teardown outcome, 34 mandatory tenant cases and both historical node set hashes. The reconciled summary keeps the existing schema. New tests are assigned from the independent collection using the trusted file and node-ID selector rules, without locking the full suite to the #778 node count. A mismatch with pytest keyword selection stops verification. If paths or selectors change, review the fixture and verifier mapping together.

## Readiness and rollback

Verify service isolation and timing on PostgreSQL 16 disposable fixtures before any V2 rollout. Include Redis, RustFS, Chromium and NCCQ readiness as assigned. Document real runner capacity, compare V1 and V2 on the same source and verify the protected workflow revision through the independent approval channel. Certify each merge on its exact-main FULL run. CI Light and Automation require their own activation decisions.

For rollback, restore the known V1 workflow blob in a scoped PR through the same review and protected approval. Preserve the V2 artifact history and keep the A verifier while any job still emits V2 evidence. Verify FULL and required checks on the rollback PR and its exact merge SHA.
