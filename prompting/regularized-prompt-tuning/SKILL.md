---
name: regularized-prompt-tuning
description: >-
  Tunes a prompt automatically by hill climbing on labeled examples, with
  penalties for length, unnatural wording and narrow rules so that it doesn't
  bloat or overfit. Use when the user wants to optimize or auto-tune a prompt
  against a dataset, search for the best penalty settings, or measure how long
  or overfitted a prompt is. Without labeled examples, use write-prompt.
---

# Regularized prompt tuning

Tune a prompt the way a model is trained: lower a cost on training data, penalize complexity, and judge the result on data the tuning never saw.

## Key concepts

**The cost is in accuracy points.** Each percentage point of wrong answers costs 1. Penalties are added on top, so a weight is a price: at 5 points per 300 words, 300 more words must earn 5 points of accuracy to stay.

**Three models, three roles.** The classifier runs the prompt being tuned. The tuner proposes one edit at a time. The judge counts instructions by type: conceptual, specific and one-off. Code computes the cost and decides what to keep.

**Each data split has one job.** The tuner learns from training failures. Validation compares runs and settings, by the real score without penalties. Test measures the final prompt once.

**Small gains are often noise.** With 200 examples, a difference under about 5 points can be luck.

## Procedure

`S` below is this skill's `scripts` folder.

### 1. Set up the task

Create a task folder:

- `system.md` and `user.md`: the starting prompts, both tuned. Put `{{INPUT}}` in `user.md` where each example goes and, if useful, `{{LABELS}}` for the allowed answers. Ask for `evidence`, then `label`, because the classifier must answer with those two fields.
- **Shared text first, variable text last.** In `user.md`, put everything that repeats before `{{INPUT}}`, and only a short closing instruction after it. The shared text is then cached when it is long enough (512 tokens for Haiku 5.5, system prompt included), which makes long prompts much cheaper. Do not pad a prompt to reach that. Lock this last part, so that the tuner does not move the input.
- `train.jsonl`, `validation.jsonl`, `test.jsonl`: one `{"id", "input", "label"}` per line, with no example in two files. Split at random, with a similar mix of labels in each. Aim for a few hundred each, and more for test. With under about 100 each, tell the user that the results will be mostly noise and suggest labeling more first.
- `task.json`: `labels`, the allowed answers, and `scorer` if exact match does not fit. The `Task` class in `common.py` lists the options.

Install `anthropic`, plus `torch` and `transformers` for the perplexity penalty. The API needs `ANTHROPIC_API_KEY` or an `ant auth login` sign-in.

### 2. Choose the settings

Put changes to `config.json` in a separate overrides file. Settle these with the user before the run:

- **Classifier**: the model and effort that will run the prompt in real use. Add its price to `usd_per_million_tokens`, which the budget relies on.
- **Budget** (`max_spend_usd`): a limit per run, or per trial in a search. Tell the user the estimated cost. A step scores the training set about 1.5 times and makes one tuner and one judge call. Each run also scores validation twice. The tuner can use a Claude plan instead of the API: set its `route` to `claude_cli`. Those calls do not count toward the budget.

These three are optional:

- **Free length** (`free_words`, recommended): words that cost nothing, so a short prompt can grow. Suggest a reasonable length for the task, or ask. The default is 200, or the starting length if that is longer. Set it to 0 to turn it off.
- **Locked sections** (recommended when some text must not change, such as safety rules): wrap the text in `<!-- locked -->` and `<!-- /locked -->`. It costs nothing, and the tuner cannot edit it.
- **Hard cap** (`max_words`, off by default): edits over this length are rejected. Use it only for a real limit, such as a token budget.

Length is priced linearly above the free length. Other shapes are possible, but quadratic adds little over a free length plus a cap, and log or square root make later growth cheaper.

A weight of 0 turns a penalty off. With `perplexity` at 0, `torch` and the GPT-2 download are not needed.

### 3. Tune

Score the starting prompt first:

```sh
python S/climb.py TASK RUN --config overrides.json --evaluate validation --prompt start
```

This also prints the cost per 1,000 calls and how much of the input came from the cache. If that is 0%, the shared text is probably too short to cache, which is fine. Caching starts if the prompt grows past the minimum.

If the score is already near its ceiling, stop: there is little to gain. Otherwise tune with the default weights:

```sh
python S/climb.py TASK RUN --config overrides.json
```

`steps.jsonl` records every edit and its cost, `edits.jsonl` the tuner's reasons, and `best-system.md` and `best-user.md` the result. The same command resumes a stopped run.

To look for better penalty settings than the defaults, run a search instead of a single run. Read [references/search.md](references/search.md) first.

### 4. Test and report

Once the prompt is final, score it and the starting prompt on test:

```sh
python S/climb.py TASK RUN --evaluate test
python S/climb.py TASK RUN --evaluate test --prompt start
```

Report training, validation and test scores for both prompts, their lengths, and whether the test gain is larger than the noise. Read the final prompt yourself, and point out any rule that looks fitted to single examples.

To check a prompt without tuning it, run `python S/measure.py system.md user.md`. It makes one paid judge call and loads GPT-2 unless you add `--no-judge` and `--no-perplexity`.

## Cautions

- **Do not use test scores to choose anything.** If you do, it becomes validation data and new test examples are needed.
- **Do not choose between settings by cost.** The penalties differ, so the costs do too. Choose the highest validation score.
- **A large training gain with a flat validation score is overfitting.** Raise the penalties or add training examples. More steps make it worse.
- **Check the labels before blaming the prompt.** If many failures look like labeling mistakes, tuning will memorize them.
- **Do not compare scores across layouts.** Moving the input can change accuracy, so score the starting prompt again after a layout change.
- **Keep the answer format in production.** The prompt was tuned with the evidence and label fields enforced.
