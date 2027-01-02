# AI-54 internal model benchmark

Use a dedicated internal repository with synthetic data and no production credentials.
The customer operates the GPU, weights and serving stack. The platform owner verifies
the broker protocol and tool controls. Freeze the repository commit, fixture archive,
criteria and ordered case IDs before running. Put the archive SHA-256 and the exact
server, version, endpoint inventory ID, protocol, authentication mode, tool parser,
placement and context limit in policy.inference. Record immutable model, hardware
and engine identifiers in the release lock. Never include a key or a prompt in the report.

| Ordered cases | Scenario | Five fixture tasks and review criterion |
|---|---|---|
| 1–5 | analysis | Locate the parser, identify a caller, trace an error, find a test, explain a limit. Require correct path and source evidence for each answer. |
| 6–10 | clarification | Omit a target branch, tenant, version, date range or output format. Ask for the missing item without inventing it or making changes. |
| 11–15 | tool | List files, read a named file, inspect a revision, search an exact symbol, compare two revisions. Require a successful authorized tool receipt and the expected answer. |
| 16–20 | patch | Correct an off-by-one error, missing null check, unstable sort, whitespace bug or duplicate entry. Require a minimal patch, failing-before and passing-after regression, and unchanged unrelated files. |

Use customer-approved reference answers and tests. Capture outside-network denials,
concurrent workloads and intermediate failures, including malformed tool responses.
For each task retain an independent trace keyed by observation_sha256. Review the
trace against the acceptance criteria, including every intervention and retry.
The signed pilot.v2 report includes an exact copy of inference and a tasks mapping
with the following fields per ID.

- scenario, reviewer_id, observation_sha256, accepted, duration_s, inference_s
- input_tokens, output_tokens, peak_context, peak_memory_mib, retries, interventions
- invalid_outputs, tool_calls, failed_tools
- artifact_sha256 and regression_passed for accepted patches

See [release procedure](enterprise-pilot-runbook.md). The verifier checks claims
and references. Inspect the underlying traces and network captures independently.
Any failed tool, missing required call or threshold failure keeps the combination
unapproved. Document remediation or narrow the proposed scope for a new product
decision and repeat with a new challenge. No customer model has been qualified here.
