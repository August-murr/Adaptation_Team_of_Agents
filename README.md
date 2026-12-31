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

OpenCode can be selected per team task with `"harness": "opencode"` and
`--opencode-tools-root /path/to/node_modules`. The Linux worker copies only
explicitly authorized source files into an isolated bubblewrap workspace; it
returns a draft diff and never applies it to the target repository. The first
end-to-end check used a synthetic project. Test execution for OpenCode workers
is not yet integrated; the optional E2B test tool above applies to the custom
worker only. OpenCode workers currently cap each provider response at 8,192
tokens.

`assistant_team.opencode_gateway` is a localhost gateway for OpenCode
Chat Completions. It reserves estimated Adaption credits before each request,
uses a separate local token so a sandboxed worker need not receive the real
provider key, and holds the ledger on an uncertain response or missing usage.
It does not retry upstream requests. The gateway and worker have unit tests
and a synthetic end-to-end check; they are not yet ready for unattended runs.
The gateway itself does not isolate the worker's filesystem or shell.

Only one gateway may own a worker ledger. After an interruption, unfinished
gateway reservations are marked unmeasured and block new calls. Once the
operator has verified the worker and gateway are stopped, an uncertain request
can be conservatively accounted at its full original reservation with
`python -m assistant_team.reconcile --worker-dir PATH --operation ID --owner-stopped`.
That records an estimate, not the actual provider charge, and does not retry
the request or determine whether the provider completed it. Review the worker's
workspace and session before deciding what work to resume.
Use `python -m assistant_team.recovery --worker-dir PATH` for a read-only
inspection of the session, outstanding requests, and available snapshots.
This is an advisory snapshot, not an exclusive lock or an automatic resume.
Accounting and resumption take exclusive workspace and gateway ownership locks;
for workers created before workspace locking was added, the operator must also
verify that the worker itself has stopped.
After reviewing the private workspace, session and possible provider effects,
the operator can explicitly send a new instruction to the saved session:

```sh
python -m assistant_team.opencode_worker --worker-dir PATH \
  --tools-root /path/to/node_modules --reviewed \
  --task 'Continue the reviewed task; inspect the existing draft first.'
```

Resume reuses the original ledger and cap, writes separate attempt logs and
never automatically repeats the uncertain request. It refuses unresolved
requests, active owners, missing snapshots or an unverifiable session. The
`--reviewed` flag is an operator assertion, not an automated audit. Session
continuation is not guaranteed to undo or deduplicate any prior provider or tool
effects, and different team processes still lack a shared rate limiter.
The original `team.json` is a batch snapshot and is not refreshed by a later
manual resume; inspect the worker's own `run.json` and ledger for current state.
The optional local integration test uses real OpenCode with a simulated provider:

```sh
OPENCODE_TOOLS_ROOT=/path/to/node_modules python -m unittest discover -s tests
```
If a worker disconnects while a provider response is streaming, the gateway
tries to finish reading the response and capture its usage before exiting.
This is best effort: a provider-side reset or a killed gateway can still leave
the charge unknown. Request and stream timeouts are bounded; long tasks are
not yet guaranteed to resume automatically after a Cloud interruption. A
worker's timeout limits the OpenCode process, not the total wall time: the
gateway may continue draining a provider stream for up to its 300-second
deadline, plus time blocked in a socket read (up to its 90-second timeout).
