# Workflow online evaluation

Use the Workflow settings drawer to choose completed output steps and write
weighted grading criteria. Saving the rubric creates a workflow revision.
Both the exact loaded revision and the rubric digest are captured before a
production run starts. Existing runs without that binding are ineligible.
Tool-free judges reserve separately from task requests using the shared
configured-rate bound, including the conservative Anthropic cache allowance.
The department budget counts both model calls once.

    settings:
      online_evaluation:
        automatic_sample_percent: 10
        output_steps: [deliver]
        criteria:
          - id: accuracy
            instruction: Verify the output against the requested work.
            weight: 3
          - id: clarity
            instruction: Check that the result is clear and actionable.
            weight: 1

In the Evaluation tab, a personal workflow manager can choose one or two
revisions and request one to three new scoring attempts per revision. The
service starts with the newest eligible completed run and passes over
existing claims for the same rubric and judge. Repeated requests can sample
older runs. The service grades selected step outputs only, with bounded
redaction, through the organization's priced Direct API judge. Configured
workflow secrets make a run ineligible at binding or evaluation time. Model
input excludes execution payloads, prompts, tool logs and secret records.
If an output step retried after a confirmed first-request rate limit, grading
uses its final completed output after verifying the recorded attempts against
the pinned revision. Ambiguous or incomplete attempt histories are ineligible.
Retried `script.run` outputs require the recorded unsuccessful and successful
script exits, confirmed workspace release, and identical source and image
digests across attempts before the final completed output can be graded.
The model returns one integer from 0 to 100 for each criterion. The server
validates the exact criterion set and computes the weighted mean.

Persisted evaluations contain the run revision, rubric and evidence digests,
judge, status and numeric scores. They are separate from human reviews.
Repeated requests for the same run, rubric and judge reuse the existing
record. Timing out after possible dispatch keeps the cost reservation. A
known budget refusal or failure before dispatch allows another explicit
request. Tokens and charges use the hosted request ledger.

Compare revisions within the same rubric and judge cohort. Readers see only
their accessible production runs. The tab displays sample sizes and failed
or pending evaluations alongside averages. Comparison is observational and
depends on the selected outputs and the sampled runs.

The API is `/api/v1/workflows/{workflow_id}/online-evaluations`. POST accepts
`revisions` and `sample_size`. GET returns reportable revisions, eligible
counts and per-rubric/provider/model cohorts. A populated online evaluation
inventory requires a dedicated mapping before operational-history export.

## Automatic sampling

The saved rubric's `automatic_sample_percent` is a whole number from 0 to
100 and defaults to 0. An opted-in run is sampled once by a stable hash of
its execution ID and rubric digest. Sampling percentage changes keep the
same score cohort. Only runs with a captured personal initiator are enrolled.

The workflow-enabled Cron lifecycle claims at most one completed sample per
30-second poll. Every model admission checks the original initiator's current
operator access and the current workflow opt-in under the same rubric.
It sends the same bounded evidence and uses the same cost reservation as
manual grading. Unavailable judge configuration or conclusive predispatch
budget refusal defers for an hour. An interrupted queue lease expires after
120 seconds. A possible model dispatch still uses the durable at-most-once
score claim and preserves any unknown charge.

An isolated acceptance test executes four task-backed workflow runs through
the authenticated execution API and Direct worker. It changes the saved step
prompt between two revisions while retaining the rubric. The same loopback
endpoint delivers scripted task and evaluator responses. The scheduler grades
one run and repeated API samples reach the remaining runs across both revisions.
The test verifies redaction, budget reservation and settlement, comparison
scores, and deduplication across both entry points.
[The security CI case passed on `e8a5ce2`](https://github.com/yarinTag/ai-agents-platform/actions/runs/50259097715).
Live provider grading remains open.

The Chromium case saves a rubric through the settings drawer, executes two
production revisions in temporary FastAPI and SQLite, and compares the judge's
persisted scores as a manager and a member. It confirms that resubmitting the
same exhausted sample creates no further score or usage records. See the
[browser verification guide](governed-workflow-browser-verification.md#online-evaluation).
