# Replicating "Feedback That Backfires" on a coding-agent harness

**Paper:** Gumaan, *Feedback That Backfires: Why Small Language Model Agents Repeat the Call They
Just Watched Fail* (arXiv 2608.23651).

## The paper's claim

Harnesses usually put a failed tool call and its error back into the context and assume the model
will learn from it. The paper finds the opposite for small models (135M–1.7B): seeing the failed
call makes the model *more* likely to emit it again. Most of the effect comes from the failed
call's exact text sitting in the context, not from the model misreading the error. Their fix is to
replace the verbatim failed call with a harness-written description of the failure. A plain
"do not repeat" instruction did not help.

## Why I tested it

My own harness traces showed the same pattern: with Qwen2.5-Coder 3B, `edit_file: old_str not found`
was the top error (57 times in one config), and my prompt-level rules failed to change behaviour,
which matches the paper's finding about instructions.

## What I changed

One harness option, `failure_feedback`:

- `verbatim` (standard): the failed call stays in history with its full arguments, followed by the error.
- `abstract` (the paper's fix): the failed call's arguments are removed from history, and the tool
  result is replaced by a harness-written description of what failed.

Everything else is identical between the two configs (`fb_verbatim`, `fb_abstract` in
`evals/run_eval.py`). Verification is on in both so runs are long enough to produce repeat chances.

## Metric

Behavioural, not log-probability (Ollama's OpenAI endpoint doesn't expose token probabilities):
for every failed tool call followed by another call, is the next call an exact repeat (same tool,
same full arguments, compared by hash)? Also reported: repeat within the next 3 calls, and same
tool on the same file. Pass rate on hidden tests is reported alongside.

## Extension beyond the paper

The paper tested up to 1.7B parameters and called its extrapolation to larger models unreliable.
I test 3B and 7B (Qwen2.5-Coder), with an 8K context window to rule out context truncation.

## How to reproduce

```bash
export OPENAI_BASE_URL=http://localhost:11434/v1 OPENAI_API_KEY=ollama
OPENAI_MODEL=qwen2.5-coder-7b-8k python -m evals.run_eval --configs fb_verbatim,fb_abstract --runs 3 --workers 1 --max-steps 15
OPENAI_MODEL=qwen2.5-coder-3b-8k python -m evals.run_eval --configs fb_verbatim,fb_abstract --runs 3 --workers 2 --max-steps 15
python -m evals.repeat_rate results/<7b-run> && python -m evals.repeat_rate results/<3b-run>
python -m evals.analyze results/<run>
```

## Results

> Fill in from your runs. Do not round small samples into big claims.

| model | config | runs | failed calls | exact repeat | repeat within 3 | pass rate |
|---|---|---|---|---|---|---|
| 3B | fb_verbatim | | | | | |
| 3B | fb_abstract | | | | | |
| 7B | fb_verbatim | | | | | |
| 7B | fb_abstract | | | | | |

## Findings

- _Did abstract feedback reduce exact repeats? By how much, at each size?_
- _Did it change pass rate? (The paper found fewer repeats but no change in task success.)_
- _Is the effect smaller at 7B than 3B, as the paper's size trend predicts?_

## Limitations

12 small tasks, 3 runs each, one model family, behavioural metric only.
