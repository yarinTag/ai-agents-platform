# AI-86/89 offline pilot preparation

This module prepares files only. It has no startup registration, DB connection,
Docker/Git process, network, provider credential, grant writer or execution route.
Do not infer live acceptance from a generated packet or its CI contracts.

`configuration.PilotConfiguration` is strict/frozen and forbids extra keys. It
requires pilot_id, department_id, connector_id, exact GitHub repository/plain ref,
editor_agent_id and publisher_agent_id. IDs are bounded and the existing shared
target parser validates repository/ref. Constructed instances are revalidated.
These are requested resource IDs, not proof of existence or current permission.

`workflow.prepare_workflow` reuses validate_workflow_definition and emits the
normal POST /api/v1/workflows request with initially_active=false and
webhook_enabled=false. Four steps: claude_code edit; deterministic argv verify;
INDEPENDENT dashboard approval by MANAGER/ORG_ADMIN; server-owned draft publish.
No channel bindings, schedule, live grant checks or automatic execution are added.
The existing API still revalidates the current tenant/department/connector target.

`fixture` owns exactly four regular UTF-8 fixture files, logical Git mode100644.
Only pilot_calculator.py may change, to the exact declared addition bytes. The
saved verifier argv contains trusted inline SHA256/inventory checks before running
the known unittest fixture; links, special files, executable modes, changed tests/instructions or added files cannot
turn an incorrect revision into a passing check. No pytest/npm/network dependency.
Python3 must be preloaded in the authorized verification image. This tiny fixture
tests the execution handoff, not model quality or arbitrary repository safety.

`packet.write_packet` writes only a new explicit output directory; it never
overwrites existing evidence. Invalid inputs are rejected before mkdir. Files:
workflow.json, workflow.yaml, create-request.json, fixture-manifest.json,
evidence.json and fixture/{pilot_calculator.py,test_pilot.py,AGENTS.md,README.md}.
Root/fixture directories request0700. Partial write failures remain incomplete
packets for the operator; no automatic recursive deletion or resumption is done.

Evidence schema1 records expected target/pins, null actual host/images/platform
revision, empty execution/evidence references and twelve NOT_RUN scenarios. It is
an operator worksheet, not an authenticated receipt verifier or acceptance gate.
PREPARED means file generation only; live_acceptance_status remains NOT_RUN.

`poc/prepare_shared_workspace_pilot.py CONFIG --output NEW_DIRECTORY` reads at most
65536 JSON bytes, emits only the preparation report and uses a sanitized failure
message without echoing config values or local paths. No environment fallback.
Native Linux/local Docker, schema installation, explicit grants, separate approver,
preloaded digest-pinned images and organization model settings remain live gates.

Required core CI covers actual fixture-verifier subprocesses and real isolated
SQLite/FastAPI inactive creation/YAML reopen/current-grant rejection. It does not
exercise Docker, live inference, GitHub publication or any pilot scenario.
