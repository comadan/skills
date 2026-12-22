# Search for penalty settings

`search.py` tunes the same prompt under several random penalty settings and compares the results on validation data. Use it when plain tuning overfits and the prompt matters enough to pay for many runs. For a single run, start with the default weights.

## How it works

1. Draw the settings. Weights are random on a log scale, and some are zero. The free length is random too, between the starting length and 300 words above it.
2. Tune with every setting for `first_steps` steps.
3. Continue the `keep` trials with the best validation scores to `max_steps`. If `keep` is at least `trials`, every trial runs in full.
4. Pick the winner: the finalist with the highest validation score.

The penalties only steer each trial's tuning. Trials are compared on the validation score alone, and length only breaks an exact tie.

## Run it

Change the `search` section of `config.json` through the overrides file:

- `trials`, `first_steps`, `keep`: 12, 5 and 4 by default. For a cheap first look, use three to five trials and set `keep` to the same number.
- `ranges`: the lowest and highest weight for each penalty, when it is not zero. Set one to `null` to leave that penalty out, since the search ignores `weights`. Narrow them around the best values for a second search. `inconsistency` is `null` by default, and the search does not choose on it.
- `free_words_above_start`: the range for the free length. To fix the free length instead, set `free_words`.
- `parallel`: how many trials run at once.

```sh
python S/search.py TASK SEARCH --config overrides.json --draw-only
python S/search.py TASK SEARCH --config overrides.json
```

The first command shows the settings and the spending limit without tuning. Show both to the user before starting the second, which uses the same draw. To change the search settings after a draw, use a new folder. On a Mac, put `caffeinate -i` in front so that sleep does not stall it.

## Read the results

`results.json` names the winner and lists every trial. Each entry has its scores and word count. Score only the winner on test, with `climb.py --evaluate test` on its folder.

- **Look for a pattern, not a champion.** With few trials, the gaps between them may be noise. A penalty matters if the trials that share it do better together.
- **Compare the winner with plain tuning.** If plain tuning scores higher on validation, use its prompt.
- **More tries find better scores by luck.** To claim that the penalties helped, give tuning without penalties the same number of tries: run `climb.py` with all weights at 0 and a different `--seed` each time.
