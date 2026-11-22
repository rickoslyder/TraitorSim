# director-producer-20260922

Scope: optional host-private capture wiring in both engines and deterministic adapter into immutable accepted contract. Sole writer. No production entrypoint, full game, provider/model/remote agent invocation, network, installs, deploy, service changes, commits or pushes.

Completed:
- Read routed constitution/workflow/commands/conventions/testing/review and bounded producer methods, legacy EventBus/schema/GameState/config/enums, frozen contract, prior acceptance.
- RED missing recorder module; GREEN 77 focused tests (3 new + 74 prior).
- RED missing real capture harness; import-guard harness corrections; GREEN 7 producer tests.
- RED public views differed via private through_seq (2 failures, 15 passed); removed that field only in adapter view wrapper; GREEN 91 focused tests.
- Added generated original real-producer fixtures and source hashes, corruption and source-mutation/role-conflict tests; GREEN 95 focused tests (21 producer + 74 prior), four pre-existing dependency deprecation warnings.
- Ruff lint and format new Python files only. Prior contract four modules and documentation byte-compared equal to previous contract worktree. Legacy engines changed only opt-in wiring and session emission extraction.

Deliverables: src/traitorsim/director_contract/producer{,_capture,_cli}.py; minimal changes to two engines; scripts/capture_director_producer.py; tests/test_director_producer.py; four generated capture bundles and manifest under tests/fixtures/director_producer/generated; docs/replay-director-producer.md. Audit report/log and retained runner output under /home/hermes/audit/traitorsim-replay/producer-20260922.

Important limitations: partial lifecycle only; no shields/blocked attempts/no-murder/recruitment/seer/finale inference; no teammate/self-role assumption; legacy snapshots/HTTP/prompts/reflections remain outside privacy boundary. Guards are offline accidental-call checks, not a hostile-code sandbox. No SDK stubs needed here. Fresh target-host run and broad regression are parent work. Cross-agent reviewer UNAVAILABLE (nested agent calls explicitly forbidden).

Process deviation: early focused pytest commands omitted --basetemp; the 77-test run used pytest's default temporary location outside the requested audit allowlist for prior contract test scratch. This was recognized and subsequent runs explicitly used new absolute paths under audit/producer-traces. No previous artifact was changed or deleted to conceal it. An initial explicit-basetemp run failed because its parent directory did not exist; parent was then created within the allowlist. The first process guard patched Popen itself and broke an SDK import-time type annotation; corrected to patch Popen.__init__ without replacing the type. Those harness failures are not producer semantic failures and are retained in the audit narrative.

Status: bounded offline slice implemented and exercised, opt-in only, not deployed; parent acceptance pending.
