# What has been built

This is a small development team powered by Adaption's model API. It is a
separate project from the alignment researcher. Its purpose is to help a
coordinator delegate programming and review work while using Adaption credits.

## How the team works

The coordinator gives each worker a task and an explicit list of files to
inspect. A worker can read those file snapshots and save a draft report, Python
file, or patch. It cannot edit the target project, read environment credentials,
or run arbitrary shell commands. Drafts and factual claims need review.

The team runner can handle up to four workers concurrently. It spaces their API
requests to reduce rate-limit failures. Each worker has a separate run folder,
conversation transcript, and estimated credit ledger. If a provider call has an
uncertain outcome, its reservation stays in the ledger for reconciliation.
Separate team processes do not currently share a rate limiter or total budget.

The selected development harness is OpenCode, run in a private bubblewrap
workspace through a local gateway. Its changes are saved as drafts for review.
The earlier custom harness remains available; its E2B test tool is not yet
integrated into OpenCode. OpenCode's filesystem view is restricted, but this
prototype does not claim network isolation for that worker.

Stopped OpenCode sessions can now be inspected and explicitly continued after
the coordinator reviews them. They keep their original credit ledger. An
uncertain request must be accounted for before continuation, and its real
charge may still be unknown. A real OpenCode process passed a simulated reset
and continuation test. A live Adaption review and its continuation each timed
out. A smaller GLM Flash review did complete and identified a missing ambiguity
check, which was then added. A separate deliberately interrupted GLM Flash
task resumed its saved session and completed against Adaption. These checks do
not establish that long unattended tasks are reliable.

## Model choice

The current default is `deepseek-v4.1-flash-1017`, with up to 8,192 output
tokens per request. The operator can choose other supported, priced models and
adjust the token allowance and credit cap. DeepSeek is an initial choice rather
than a proven winner: a small test compared it with Qwen and GLM, and found
that each needed different kinds of correction. See [MODEL_EVALUATION.md](MODEL_EVALUATION.md)
for the results and limitations.

## Testing drafts

When the operator explicitly gives a worker an E2B budget, it can run its saved
`test_*.py` draft against the supplied Python snapshots in a disposable E2B
sandbox. Internet access is disabled, credentials are not passed to the test
sandbox, and a watchdog attempts cleanup if monitoring stops. The sandbox has
a separate estimated dollar budget. A small end-to-end test passed; this is not
a guarantee against every failure or a substitute for review. Tests can fail
because dependencies or files were not supplied, not just because a patch is bad.

## Setup and use

Install the dependencies in `requirements.txt` and provide `ADAPTION_API_KEY`
through the environment. E2B testing also needs `E2B_API_KEY` or `E2B`. Keep
credentials outside the repository. Set `ADAPTION_TEAM_TARGET` to the project
to inspect, and authorize individual relative paths. [README.md](README.md)
contains commands for one worker and a team.

Run folders contain transcripts and drafts and should be kept private. Do not
give workers secret files or protected evaluation data. Prices are estimates;
Adaption's credit conversion and some provider charges remain unresolved. The
team does not keep running reliably when its Cloud environment stops. It is not
yet a complete autonomous coding system: the coordinator still selects tasks,
checks results, applies changes, and runs final tests.
