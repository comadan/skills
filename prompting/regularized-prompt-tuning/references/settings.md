# Settings

Each setting goes in the overrides file, with the same structure as `config.json`.

## Models

- **Another model**: set its `id` and `effort` under `models`, and add its price to `usd_per_million_tokens`, which the budget relies on.
- **Tuner on a Claude plan**: set the tuner's `route` to `claude_cli`. Its calls do not count toward the budget.
- **Speed** (`workers`, 16 by default): how many classifier calls run at once. Lower it if you hit rate limits.

## Penalties

`weights` holds the price of each penalty. A weight of 0 turns it off. The perplexity penalty needs `torch` and `transformers`, and downloads GPT-2 Large. Set `perplexity_model` to use another Hugging Face model.

- **Free length** (`free_words`, recommended): words that cost nothing, so a short prompt can grow. Suggest a reasonable length for the task, or ask. The default is 200, or the starting length if that is longer. Set it to 0 to turn it off.
- **Judge passes** (`judge_passes`, 5 by default): the judge's counts vary, so it reads each prompt this many times, and the pass with the median price is used. Keep it odd. Fewer passes cost less but make the instruction prices noisier.
- **Inconsistency** (`inconsistency` under `weights`, off by default): use it when the same input must get the same answer every time. It prices the chance that two runs on one input disagree. At a weight of 1, each percentage point costs as much as a point of wrong answers, and 0.5 is a reasonable start. It needs `consistency_passes` runs (3 by default) of the starting prompt, of any edit that could win, and of each validation or test scoring, so tell the user that the run costs more. The held-out rate is in `scores-validation.json`. Report it next to the score, because a prompt can be consistently wrong.
- **Hard cap** (`max_words`, off by default): edits over this length are rejected, with or without penalties. Use it only for a real limit, such as a token budget.

## Steps

- **Edits per step** (`edits_per_step`, 4 by default): each edit is scored on `block_size` examples, and only the best on the whole training set. More edits cost more and give lucky ones more chances. With long prompts, raise the tuner's `max_tokens`, because one answer holds every version.
- **Confirmation** (`confirm_wins`, on by default): an edit that wins is scored a second time, with the current prompt, before it is kept. Turning it off costs less but lets lucky edits through.
- **Diagnosis** (`failures_diagnosed`, 50 by default): how many failures the tuner sorts by cause each time the prompts change. Set it to 0 to skip that call.
- **History** (`steps_remembered`, 5 by default): the tuner sees every accepted edit, and those rejected in the last 5 steps, with how each one moved the score. For those tried on the current prompts, it also sees up to `changes_shown` (3) answers that each fixed and as many that it broke.
- **Advice** (`advice`): your own guidance for the tuner, added to its instructions.
- **Examples** (`failures_shown`, `successes_shown`): how many the tuner reads in each step. Every list stops at about `max_example_tokens` tokens, so long inputs mean fewer examples, and a history that does not fit loses its oldest details, then its oldest rejected edits.

## When a run stops

- **Step limit** (`max_steps`, 20 by default).
- **No gain on validation** (`patience`, 5 by default): this many kept edits in a row bring no new best validation score. Set it to 0 to turn this off.
- **No edit kept** (`max_rejections_in_a_row`, 10 by default): this many steps in a row keep nothing. A lower limit saves money, but a useful edit can come after a long losing streak. Set it to 0 to turn this off.

## Caching

Scoring a prompt on validation or test prints how much of the input came from the cache. 0% usually means the repeated text is under the model's minimum (512 tokens for Haiku 5.5), which is fine.

## Measure a prompt without tuning it

Run `python S/measure.py system.md user.md`. It makes five paid judge calls and loads GPT-2 unless you add `--no-judge` and `--no-perplexity`.
