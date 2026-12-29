# Settings

Each setting goes in the overrides file, with the same structure as `config.json`.

## Models

- **Another model**: set its `id` and `effort` under `models`, and add its price to `usd_per_million_tokens`, which the budget relies on.
- **Tuner on a Claude plan**: set the tuner's `route` to `claude_cli`. Its calls do not count toward the budget.

## Penalties

`weights` holds the price of each penalty. A weight of 0 turns it off. The perplexity penalty needs `torch` and `transformers`, and downloads GPT-2 Large.

- **Free length** (`free_words`, recommended): words that cost nothing, so a short prompt can grow. Suggest a reasonable length for the task, or ask. The default is 200, or the starting length if that is longer. Set it to 0 to turn it off.
- **Judge passes** (`judge_passes`, 5 by default): the judge's counts vary, so it reads each prompt this many times, and the pass with the median price is used. Keep it odd. Fewer passes cost less but make the instruction prices noisier.
- **Inconsistency** (`inconsistency` under `weights`, off by default): use it when the same input must get the same answer every time. It prices the chance that two runs on one input disagree. At a weight of 1, each percentage point costs as much as a point of wrong answers, and 0.5 is a reasonable start. It needs `consistency_passes` runs (3 by default) of the starting prompt, of any edit that could win, and of each validation or test scoring, so tell the user that the run costs more. The held-out rate is in `scores-validation.json`. Report it next to the score, because a prompt can be consistently wrong.
- **Hard cap** (`max_words`, off by default): edits over this length are rejected, with or without penalties. Use it only for a real limit, such as a token budget.

## What the tuner sees and tries

The first three are experimental and off by default. They have not yet been shown to raise held-out scores.

- **What rejected edits changed** (`effects_shown`, try 3): each remembered edit lists the points it moved, by accuracy and by penalty, and how many answers it fixed and broke, with up to this many examples of each. It adds no calls.
- **Several edits per step** (`edits_per_step`, try 4): the tuner proposes several edits, each is scored on one block of the training set (`block_size`), and only the best is then scored afresh on all of it. More tries also give lucky edits more chances, so watch the validation score. With long prompts, raise the tuner's `max_tokens`, because one answer holds every version.
- **Diagnosis** (`failures_diagnosed`, try 50): before proposing, the tuner sorts a sample of this many failures by cause, with each type of mistake in proportion. It adds one tuner call each time the prompts change.
- **Limit on examples** (`max_example_tokens`, 20,000 by default): about how many tokens of examples one tuner call may hold. With long inputs, fewer examples are shown.

## Caching

Scoring a prompt on validation or test prints how much of the input came from the cache. 0% usually means the repeated text is under the model's minimum (512 tokens for Haiku 5.5), which is fine.

## Measure a prompt without tuning it

Run `python S/measure.py system.md user.md`. It makes five paid judge calls and loads GPT-2 unless you add `--no-judge` and `--no-perplexity`.
