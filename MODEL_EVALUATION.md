# Initial model comparison

The first comparison asked Qwen4-35B-A3B, DeepSeek V4.1 Flash, and GLM 5.3
Flash to draft tests for the same request-pacing class. All three produced
malformed unified diffs. A second pass requested full Python files and allowed
8,192 output tokens. Qwen produced two versions: the first failed in an
isolated sandbox and the second passed six tests. DeepSeek's first version
failed one of nine tests; after receiving the failure it produced a repaired
version that passed nine. GLM returned an explanation rather than the
requested file.

These are a few trials on one task, not a capability ranking. The sandbox
executed the exact pacing class extracted from the source in a small shim, not
the entire repository. Model output and tests can still be wrong or incomplete.
DeepSeek is the initial default for development tasks; choose a different
priced model explicitly when that suits the task. Continue comparing models on
independent tasks and use larger output allowances when needed.
