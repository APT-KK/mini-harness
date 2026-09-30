# mini-harness

A minimal coding-agent harness built from scratch (no agent framework), plus a small
benchmark for measuring how **harness changes alone** affect reliability with a fixed model.

```
Agent = Model + Harness
```

The model is fixed. This repo is about everything around it: the loop, the tools, the
guardrails, the verification, the context management, and the evals that prove which of those matter.

## What's in it

```
harness/
  agent.py     agent loop: model -> tool calls -> hooks -> results -> model, until finish() is accepted
  tools.py     list_dir, glob, grep, read_file, edit_file, write_file, run_bash (sandboxed to the repo)
  hooks.py     pre/post tool-call hooks: block dangerous commands, protect tests, truncate output, test reminders
  verify.py    self-verification gate: finish() is rejected until the test command passes
  llm.py       OpenAI client + a scripted FakeClient for offline tests
  trace.py     JSONL trace of every model call and tool call
  rules/AGENTS.md   the "ratchet": rules learned from failures, injected into the system prompt
evals/
  tasks/       12 small repos with a bug or feature request, visible tests, hidden grading tests, reference solution
  run_eval.py  run tasks under named configs in parallel; hidden tests decide pass/fail
  analyze.py   failure categories, top tool errors, context growth per step
  check_tasks.py  verifies every task fails before and passes with the reference fix
tests/         20 offline tests of the harness itself (no API key needed)
```

### Design decisions

| Decision | Why |
|---|---|
| **Just-in-time retrieval** (grep/read with line ranges) by default | Only relevant code enters context. `preload=full` exists as a baseline to measure against. |
| **Tool output is bounded and self-describing** ("showing 50 of 340 matches; refine the pattern") | Tells the model what to do next instead of silently dropping data. |
| **`edit_file` uses exact unique string replace** | Fails loudly on ambiguous edits instead of corrupting files. Errors say how to recover. |
| **Tool errors are returned to the model, never raised** | Bad JSON, missing files and tool crashes become recoverable steps, not dead runs. |
| **Verification gate** on `finish` | The agent can't declare success; a deterministic check decides. Directly targets "false done". |
| **Hooks for hard rules** (e.g. tests are read-only) | A prompt instruction is a suggestion; a hook is a guarantee. |
| **Hidden grading tests** in evals | The agent sees the visible tests only, so passing them by tampering or overfitting is detected. |
| **Atomic checkpoints** after every step | A killed run resumes with full history (`--checkpoint ... --resume`). |
| **Provider-agnostic client interface** | `complete(messages, tools)` is the only dependency, so tests use a scripted fake model. |

## Quick start

```bash
pip install -r requirements.txt
python -m pytest -q                 # offline harness tests (no key needed)
python -m evals.check_tasks         # sanity-check the benchmark

export OPENAI_API_KEY=sk-...
export OPENAI_MODEL=gpt-5-mini      # any tool-calling chat model

# Run the agent on any repo
python -m harness "fix the failing test" -w path/to/repo --verify-cmd "python -m pytest -q"

# Run the benchmark
python -m evals.run_eval --configs baseline,full --runs 3
python -m evals.analyze results/<timestamp>
```

## Experiments

All configs live in `evals/run_eval.py` (`CONFIGS`). Change one knob at a time so you can attribute the effect.

**1. Harness-only improvement loop** (the main experiment)
```bash
python -m evals.run_eval --configs baseline --runs 3
python -m evals.analyze results/<ts>       # read the failure categories and traces
# make ONE harness change (tool description, hook, rule), then
python -m evals.run_eval --configs full --runs 3
```

**2. Does the verification gate reduce false "done"?**
```bash
python -m evals.run_eval --configs baseline,verify --runs 3
```
Watch the `false 'done'` column: runs where the agent claimed success but hidden tests failed.

**3. Retrieval: just-in-time vs map vs paste-the-repo**
```bash
python -m evals.run_eval --configs jit,map,preload_full --runs 3
```
Compare pass rate, tokens, and the context-growth table from `analyze`.

**4. Ratchet rules.** After each analysis, add one rule to `harness/rules/AGENTS.md` that targets an observed
failure, then re-run `--configs rules`. Keep rules that help, delete ones that don't.

## Results

Qwen2.5-Coder via Ollama, 12 tasks, judged by hidden grading tests. Samples are small; treat differences as directional.

**7B** (8K context, commands and grading in the container sandbox), 36 runs per config:

| config | pass rate | avg steps | avg tokens | false "done" |
|---|---|---|---|---|
| baseline | 9/36 (25%) | 8.9 | 13,728 | 13 |
| full (hooks + verification + rules) | 8/36 (22%) | 9.0 | 15,820 | **6** |

**3B** (4K context, host), 24 runs per config:

| config | pass rate | avg steps | avg tokens | false "done" |
|---|---|---|---|---|
| baseline | 1/24 | 3.9 | 4,993 | 16 |
| full | 0/24 | 5.2 | 9,736 | **6** |
| map (repo tree up front) | 1/24 | 3.2 | 3,894 | 16 |
| rules (prompt-level rules only) | 0/24 | 3.6 | 5,266 | 19 |

**What I found:**
- **The verification gate halves false completions on both models** (16 -> 6 at 3B, 13 -> 6 at 7B) but does not
  change pass rate. It makes the agent honest, not more capable.
- **A small-sample result did not hold up.** An early 7B run (5 tasks, 1 run each) suggested the full harness tripled
  pass rate (1/5 -> 3/5). At 36 runs per config it is 9 vs 8. Re-run at scale before trusting a number.
- **Deterministic controls beat probabilistic instructions.** Plain-English rules ("don't assume a src/ layout") were
  ignored, while a hook that *blocks* test edits held every time (0 tampered runs with hooks on).
- **The gate is only as strong as the visible tests.** Some runs passed their visible tests and still failed hidden ones.
- **Most failures were tool-contract errors, found via traces.** Fixes: recovering tool calls that open models print as
  text, normalizing argument aliases (`unexpected keyword` errors 5 -> 0), and lint-on-edit.
- **Infra bug found from logs:** Ollama's default 4K window (`n_keep = 4`) silently truncated long prompts, dropping
  the system prompt and tool definitions. Fixed with 8K-context Modelfiles (`ollama/`).
- **Repeated failures:** see the companion replication,
  [feedback-backfires-replication](https://github.com/APT-KK/feedback-backfires-replication).

## Sandboxing

The agent runs shell commands, so where they execute matters. `--sandbox container` runs every
`run_bash` call, the verification gate, **and** the hidden-test grading (which imports code the
agent wrote) inside one locked-down container per run. File tools edit the bind-mounted
workspace from the host, and the model server stays on the host.

| Layer | What it stops |
|---|---|
| Path checks on file tools | reading or writing outside the task repo |
| Pre-tool hook denylist | obvious destructive or network commands (defense in depth, easy to bypass alone) |
| `--network none` | downloads and data exfiltration |
| `--read-only` root + tmpfs `/tmp` | modifying anything except `/workspace` |
| `--cap-drop ALL`, `no-new-privileges` | privilege escalation inside the container |
| `--memory`, `--cpus`, `--pids-limit`, per-command timeout | resource exhaustion, fork bombs, hangs |
| Rootless Podman + `--userns=keep-id` | container root is never host root; files stay owned by you |

```bash
podman build -t mini-harness-sandbox:latest sandbox/
python scripts/sandbox_demo.py            # runs escape probes; prints ALL CONTAINED
python -m evals.run_eval --configs baseline,full --sandbox container
```

If the container can't start, the run fails with `status=error` instead of falling back to the host.

## Limitations and next steps

- Tasks are small single-repo Python fixes; real repos need longer horizons and compaction, not just clearing.
- The container sandbox is a strong default, not a hard security boundary: containers share the host kernel. For truly untrusted code, use gVisor or Firecracker microVMs.
- One model and few runs per task; LLM results are noisy, so report variance across runs.
- Next: subagents for exploration, LLM-written compaction summaries, cost tracking per task.
