# Adaption agent team

An experimental coordinator for Adaption-powered development assistants.
Workers can read explicitly authorized source files and save draft reports,
Python files, or patches. They cannot edit the target repository or run shell
commands. When explicitly enabled, they can run saved test drafts in a
network-isolated E2B sandbox. Review outputs before using them.

Install the `adaption` and `e2b` Python packages, provide `ADAPTION_API_KEY`
and, for sandbox tests only, `E2B_API_KEY` (or `E2B`) through your environment.
Never put credentials in task files, reports, or this repository.

From this project directory, set `ADAPTION_TEAM_TARGET` to the absolute path of
the project being examined. Supply relative paths within that target explicitly:

```sh
ADAPTION_TEAM_TARGET=/path/to/project python -m assistant_team.assistant \
  --task 'Review the evaluator' --file src/evaluator.py \
  --run-dir /path/to/private/run --credit-cap 0.1 --max-output-tokens 8192
```

For multiple workers, provide a JSON array of objects with `task`, `files`,
and optional `model` and `max_output_tokens` fields:

```sh
ADAPTION_TEAM_TARGET=/path/to/project python -m assistant_team.team \
  --tasks /path/to/tasks.json --run-dir /path/to/private/team-run \
  --total-credit-cap 1.2 --per-worker-cap 0.3 --workers 4
```

The team spaces requests by eight seconds by default to reduce rate limiting.
Each worker has its own ledger and transcript; ambiguous calls retain a reserve.
Credit prices and conversion assumptions are estimates, not invoice guarantees.
Separate team processes do not share a rate limiter or an aggregate ledger.

`--sandbox-budget-usd 0.30` opts an individual worker into experimental E2B
testing of its own saved `test_*.py` drafts against explicitly supplied Python
snapshots. In a team task, set `sandbox_budget_usd` for that worker and provide
`--total-sandbox-usd` for the team. The sandbox receives only those snapshots,
has internet disabled, and has bounded lifetime and estimated cost. Missing
dependencies may make a sandbox test inconclusive. Never include secrets or
private benchmark cases in supplied snapshots.
Cloud session persistence and watchdog cancellation are not guaranteed.

`assistant_team.opencode_gateway` is a prototype localhost gateway for OpenCode
Chat Completions. It reserves estimated Adaption credits before each request,
uses a separate local token so a sandboxed worker need not receive the real
provider key, and holds the ledger on an uncertain response or missing usage.
It does not retry requests. It has unit tests but has not been integrated into
the team runner or tested end to end with OpenCode; it is not ready for an
unattended run. It does not itself isolate the worker's filesystem or shell.
