# Director contract candidate — completed bounded packet

Scope: /home/hermes/work/traitorsim-contract-20260922, feature/director-contract-20260922; sole writer; opt-in offline candidate. No live integration.

Read: AGENTS/CLAUDE and workflow/commands/conventions/testing/review; existing event schemas; bounded async/containerized session/vote/banishment/murder emitters; existing Director models/projection; season-study final requirements. All baseline sources remain read-only.

Completed vertical RED/GREEN slices:
1. Strict normalized schema, delayed disclosure, historical seek, isolation.
2. Recruitment offer/resolution, explicit accepted conversion, refusal/no-murder separation.
3. Scoped private protection, linked block/success, late join and timed per-action restrictions.
4. Exact eligible endgame choices, consistency, explicit terminal, post-end disclosures.
5. Bounded CLI and non-secret error smoke.
6. Six runnable synthetic scenario files and 28 hand-authored full expected views; adversarial model-copy extra bypass found/fixed.
7. Fail-closed partial protection interval and auto-two bypass found/fixed.

Fresh validation:
`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m pytest -q -p no:cacheprovider tests/test_director_contract.py`
74 passed in 5.73s (Python 3.11.15, Pydantic 2.13.4).
Standalone documented CLI: exit 0, canonical view of A banished with no role at sequence 5.
AST parse: 5 Python files. git diff --exit-code and git diff --check: clean tracked baseline.

Evidence: /home/hermes/audit/traitorsim-replay/contract-20260922/red-green.log and implementation-report.md.

Limits: no full simulation/tests-directory runner, installs, dependencies, baseline source edits, network/providers, infrastructure, commit/push/deploy. Baseline regression and Python 3.12 checks deferred to parent. EOS --apply omitted because it writes outside scope and may dispatch broad validation. Cross-agent review UNAVAILABLE by explicit task prohibition, not approval.

Path incident: initial worksheet write landed at /home/hermes/.agent-operability/worksheets/director-contract-20260922.md. Relocated the same file to this allowlisted worktree path without overwrite; no unrelated file deleted. Recorded in audit; subsequent writes use absolute paths.

Handoff: candidate complete; unsupported mechanics documented in docs/replay-director-contract.md. Parent review before any integration.
