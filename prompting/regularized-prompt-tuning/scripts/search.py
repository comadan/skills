"""Search for penalty settings: tune with several random settings and compare them on validation.

    python search.py TASK_DIR SEARCH_DIR [--config overrides.json] [--seed 0] [--draw-only]

The penalty weights and the free length are drawn first and saved to trials.json. Every trial climbs for a few steps, the
best ones continue to max_steps, and the winner has the best validation score, without any
penalties. The test file is never opened. Running the same command again resumes an unfinished search.
"""
import argparse
import json
import random
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from climb import Climb, total_words
from common import SpendLimit, Task, joined, load_config, priced


def draw(search, seed, start_words, free_words=None):
    """Random settings: weights on a log scale, some of them zero, and a free length.

    Each range is cut into one slice per trial and every slice is used once, so even a few
    trials cover the range. The free length is drawn as words above the starting length, unless
    `free_words` fixes it. A range of null turns that penalty off.
    """
    pick, count, zero = random.Random(seed), search["trials"], search["zero_chance"]

    def spread():
        slices = [(i + pick.random()) / count for i in range(count)]
        pick.shuffle(slices)
        return slices
    trials = [{"weights": {}} for _ in range(count)]
    for name, limits in search["ranges"].items():
        low, high = limits or (0, 0)
        for trial, x in zip(trials, spread()):
            if not high:  # This penalty is turned off.
                trial["weights"][name] = 0.0
                continue
            share = (x - zero) / (1 - zero)
            trial["weights"][name] = 0.0 if x < zero else float(f"{low * (high / low) ** share:.2g}")
    low, high = search["free_words_above_start"]
    for trial, x in zip(trials, spread()):
        trial["free_words"] = round(start_words + low + (high - low) * x) if free_words is None else free_words
    return trials


def result(climb):
    """The validation score of a trial's current prompt, with the numbers worth comparing."""
    current = climb.state["current"]
    return {"trial": climb.dir.name, "weights": climb.config["weights"],
            "free_words": climb.config["free_words"], "steps": climb.state["step"],
            "train": current["score"], "validation": climb.evaluate(current["prompt"], "validation", "best"),
            "words": total_words(current["prompt"]), "usd": climb.llm.spent}


def best_score(results):
    """The trial with the highest validation score, without penalties. Length only breaks a tie."""
    return max(results, key=lambda r: (r["validation"], -r["words"]))


def show(results, winner=None):
    names = list(results[0]["weights"])
    print("trial     " + "".join(f"{n:>11}" for n in names) + "   free  steps  train  valid  words")
    for r in sorted(results, key=lambda r: -r["validation"]):
        print(f"{r['trial']:<10}" + "".join(f"{r['weights'][n]:>11g}" for n in names)
              + f"{r['free_words']:>7}{r['steps']:>7}{r['train']:>7.3f}{r['validation']:>7.3f}{r['words']:>7}"
              + ("  winner" if r is winner else ""), flush=True)


class Search:
    def __init__(self, task_dir, folder, config, seed=0, client=None):
        self.task_dir, self.dir, self.seed, self.client = task_dir, Path(folder), seed, client
        self.options, self.config = config["search"], {k: v for k, v in config.items() if k != "search"}
        self.dir.mkdir(parents=True, exist_ok=True)
        path = self.dir / "trials.json"
        start_words = len(joined(Task(task_dir).prompt, priced).split())
        plan = {"seed": seed, "free_words": config["free_words"], "start_words": start_words, "search": {k: v for k, v in self.options.items() if k != "parallel"}}
        if path.exists():
            saved = json.loads(path.read_text())
            if {k: saved[k] for k in plan} != plan:
                raise SystemExit(f"{self.dir} was started with other search settings. Use a new folder.")
            self.trials = saved["trials"]
        else:
            self.trials = {f"trial-{i:02}": t for i, t in enumerate(draw(self.options, seed, start_words, config["free_words"]), 1)}
            path.write_text(json.dumps({**plan, "trials": self.trials}, indent=2))

    def climb(self, name, steps):
        """Every trial uses the same seed, so it sees the same examples in the same order."""
        climb = Climb(Task(self.task_dir), self.dir / name, {**self.config, **self.trials[name]}, self.seed, self.client)
        if not climb.state or climb.state["step"] < steps or not climb.state["finished"]:
            climb.run(steps)
        return result(climb)

    def round(self, names, steps):
        done, failed = [], []
        with ThreadPoolExecutor(self.options["parallel"]) as pool:
            for name, future in [(n, pool.submit(self.climb, n, steps)) for n in names]:
                try:
                    done.append(future.result())
                except SpendLimit as stop:
                    failed.append(name)
                    print(f"{name} stopped: {stop}. Raise max_spend_usd to resume.", flush=True)
                except Exception:
                    failed.append(name)
                    traceback.print_exc()
        if failed:
            raise SystemExit(f"Unfinished: {', '.join(failed)}. Run the same command again to resume.")
        return done

    def run(self):
        names, last = list(self.trials), self.config["max_steps"]
        first, keep = self.options["first_steps"], self.options["keep"]
        early = []
        if keep < len(names) and first < last:
            path = self.dir / "first-round.json"
            if not path.exists():
                path.write_text(json.dumps(self.round(names, first)))
            early = json.loads(path.read_text())
            print(f"After {first} steps:")
            show(early)
            early.sort(key=lambda r: (-r["validation"], r["words"]))
            names, early = [r["trial"] for r in early[:keep]], early[keep:]
        final = self.round(names, last)
        winner = best_score(final)
        print("Finalists:")
        show(final, winner)
        (self.dir / "results.json").write_text(json.dumps({"winner": winner["trial"], "trials": final + early}, indent=2))
        print(f"Winner: {self.dir / winner['trial']}, ${sum(r['usd'] for r in final + early):.2f} spent on the API")
        return winner["trial"]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("task")
    parser.add_argument("folder")
    parser.add_argument("--config", help="JSON file with settings that replace the defaults")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--draw-only", action="store_true", help="save and show the weights without tuning")
    args = parser.parse_args()
    config = load_config(args.config)
    search = Search(args.task, args.folder, config, args.seed)
    for name, trial in search.trials.items():
        print(name, "  ".join(f"{k} {v:g}" for k, v in trial["weights"].items()), f"  free words {trial['free_words']}")
    print(f"Spend limit: ${config['max_spend_usd']:.2f} per trial, ${config['max_spend_usd'] * len(search.trials):.2f} in all", flush=True)
    if not args.draw_only:
        search.run()


if __name__ == "__main__":
    main()
