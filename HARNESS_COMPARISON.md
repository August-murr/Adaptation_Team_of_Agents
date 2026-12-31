# Initial external harness checks

Four harnesses were installed in a separate test environment and tried against
the Adaption API using the same DeepSeek Flash model. These were connectivity
and text-only smoke tests, not full coding-agent or security evaluations.

| Harness | Result | Notes |
| --- | --- | --- |
| Pi 0.73.1 | Connected; answered a small Python question | Custom OpenAI-compatible provider worked with Cloud proxy settings. A first attempt without proxy settings reported connection errors and automatically retried; retries were then disabled. |
| OpenCode 1.19.6 | Connected; answered the same question | Custom OpenAI-compatible provider worked. Its custom-provider dollar cost was reported as zero, so external pricing is required. |
| Kilo CLI 7.11.3 | Connected; answered the same question | Custom OpenAI-compatible configuration worked. Its reported dollar cost was also zero. |
| OpenHands CLI 1.16.0 / SDK 1.21.0 | Connected; answered the same question through the SDK | Adaption rejected an automatically added `prompt_cache_key`. Clearing the SDK's private cache-key field allowed the smoke test; this is a version-specific workaround, not a stable integration. |

All four also read and edited a synthetic file to fix its bug in a restricted
filesystem test. A localhost proxy held the real provider key outside the agent
process. Pi, OpenCode, and Kilo used their native read and edit tools. OpenHands used
non-native tool calling after its native tool request was rejected by Adaption.
OpenCode's first file test hit the test proxy's deliberately low request cap;
it passed after that test-only limit was raised. These are narrow smoke tests,
not proof of a security boundary or support for unrestricted real projects.

The tests do not establish whether the harnesses can reliably edit real projects, run sandboxed tests, enforce a shared budget,
recover from interruption, or operate effectively as a team. The harnesses
used different system prompts and reported token usage differently, so token
counts are not a fair quality or cost comparison. Model output can still be
incorrect. A more meaningful comparison needs identical coding tasks, isolated
workspaces, controlled tools, independent tests, and consistent cost receipts.

The team dispatcher now has an experimental OpenCode worker, with a localhost
gateway that reserves estimated credits and holds on uncertain usage. A
synthetic edit completed through the dispatcher. A subsequent real-project
draft encountered an upstream HTTP error and was stopped with a reservation
held; the draft was not applied. The worker does not yet execute tests, and
this is not a validated unattended workflow. The test calls were outside the AAR
pilot ledger; successful calls reported usage, but the initial Pi connection
errors did not provide provider usage receipts and remain unverified. One proxy
attempt also had an unconfirmed connection outcome. Preserve those as unknown
rather than assuming no charge.
