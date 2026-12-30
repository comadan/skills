---
name: regularized-prompt-tuning
description: >-
  Tunes a prompt automatically by hill climbing on labeled examples, with
  optional penalties for length, unnatural wording and narrow rules when it
  bloats or overfits. Use when the user wants to optimize or auto-tune a prompt
  against a dataset, search for the best penalty settings, or measure how long
  or overfitted a prompt is. Without labeled examples, use write-prompt.
---

# Regularized prompt tuning

Tune a prompt the way a model is trained: lower a cost on training data, and judge the result on data the tuning never saw. Penalties for complexity are for when plain tuning overfits.

## Key concepts

**The cost is in accuracy points.** Each percentage point of wrong answers costs 1, and penalties are added on top. A weight is a price: at 1 point per 300 words, 300 more words must earn 1 point of accuracy to stay.

**Three models, three roles.** The classifier runs the prompt being tuned. The tuner sorts the mistakes by cause and proposes several edits per step, and at most one is kept. The judge counts instructions by type: conceptual, specific and one-off. Code computes the cost and decides what to keep.

**Each data split has one job.** The tuner learns from training failures. Validation picks the best step of a run, and the run stops early when validation no longer improves or no edit is kept for many steps. Choose between runs and settings by validation score, never by cost, because costs with different penalties are not comparable. Because so many choices use it, the validation score of the result is slightly too high. Test is the clean measure, so score only the final prompt on it. If test scores influence a choice, new test examples are needed.

**Small gains are often noise.** With 200 examples, a difference under about 5 points can be luck.

## Procedure

`S` below is this skill's `scripts` folder.

### 1. Set up the task

Create a task folder:

- `system.md` and `user.md`: the starting prompts, both tuned. Ask for `evidence`, then `label`, because the classifier must answer with those two fields. Put `{{LABELS}}` where the allowed answers go, if useful.
- `{{INPUT}}` in `user.md`: where each example goes. Put it after all the text that repeats, with only a short closing instruction below it, so that the repeated text can be cached. Do not pad a prompt to make it cacheable.
- `train.jsonl`, `validation.jsonl`, `test.jsonl`: one `{"id", "input", "label"}` per line, with no example in two files. Split at random, with a similar mix of labels in each. Aim for a few hundred each, and more for test. With under about 100 each, warn the user that results will be mostly noise and suggest labeling more.
- `task.json`: `labels`, the allowed answers, and `scorer` if exact match does not fit. The `Task` class in `task.py` lists the options.

Wrap text that must not change, such as safety rules and the part around `{{INPUT}}`, in `<!-- locked -->` and `<!-- /locked -->`. The tuner cannot edit it, and it costs nothing.

Install `anthropic`. The API needs `ANTHROPIC_API_KEY` or an `ant auth login` sign-in.

### 2. Choose the settings

Put changes to `config.json` in a separate overrides file. Settle these with the user before the run:

- **Classifier**: the model and effort that will run the prompt in real use.
- **Budget** (`max_spend_usd`): a limit per run, or per trial in a search. Tell the user the estimated cost. A step scores the training set about 1.5 times, plus 100 examples for each of four edits. It makes one or two tuner calls, and nine judge calls when instructions are priced. Each run also scores validation for the starting prompt and after every kept edit.

Read [references/settings.md](references/settings.md) to use another model, run the tuner on a Claude plan, cap the length, reward answers that stay the same between runs, or add penalties.

### 3. Tune without penalties

Score the starting prompt first. If it is already near its ceiling, stop: there is little to gain.

```sh
python S/climb.py TASK RUN --config overrides.json --evaluate validation --prompt start
```

Then tune for accuracy alone:

```sh
python S/climb.py TASK RUN --config overrides.json --no-penalties
```

The same command resumes a stopped run. `steps.jsonl` records every edit and its cost, `edits.jsonl` the tuner's reasons, and `best-system.md` and `best-user.md` the result: the kept prompt with the best validation score, which may not be the last one.

### 4. Add penalties if they are needed

Compare the starting and best prompts. Add penalties if training improved much more than validation, or if the prompt grew longer than the user can accept. Otherwise go to step 5.

Tune again in a new run folder without `--no-penalties`, which uses the default prices. If the prompt matters enough to pay for many runs, search for better weights with [references/search.md](references/search.md). Keep the penalized prompt only if its validation score holds up against plain tuning, or if the user prefers a shorter prompt at a small loss.

### 5. Test and report

Score the final prompt and the starting prompt on test:

```sh
python S/climb.py TASK RUN --evaluate test
python S/climb.py TASK RUN --evaluate test --prompt start
```

Report training, validation and test scores for both prompts, their lengths, and whether the test gain is larger than the noise. Read the final prompt yourself, and point out any rule that looks fitted to single examples.

## Cautions

- **Training climbs but validation does not: overfitting.** Add or raise penalties, or add training examples. More steps make it worse.
- **Training stays well below what plain tuning reached: underfitting.** The penalties are probably too strong. Lower them or turn them off. More steps may not help.
- **Check the labels before blaming the prompt.** If many failures look like labeling mistakes, tuning will memorize them.
- **Score the starting prompt again after moving the input.** The layout can change accuracy.
- **Keep the answer format in production.** The prompt was tuned with the evidence and label fields enforced.
