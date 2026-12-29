"""Tune a system and user prompt together by hill climbing on a regularized cost.

    python climb.py TASK_DIR RUN_DIR [--config overrides.json] [--seed 0] [--no-penalties]
    python climb.py TASK_DIR RUN_DIR --evaluate test [--prompt NAME]

The tuner and the choice of edits use training examples only. Each kept prompt is also
scored on validation, to pick the best one and to stop when it no longer improves. The
test file is never opened, except by --evaluate. Running the same command again resumes
an unfinished run.
"""
import argparse
import itertools
import json
import math
import random
import statistics
from pathlib import Path

from common import (Classifier, Task, answers, append_jsonl, cached_share, digest, joined, load_config, mean_score, points, priced,
                    prompt_id, read_prompt, skill_version, total_words, write_prompt)
from llm import LLM, SpendLimit
from measure import Measurer, penalties
from tuner import Tuner, what_changed


def inconsistency(rows, score):
    """Chance that two runs on the same input disagree, averaged over the inputs.

    For labels this is the unbiased Gini impurity, K / (K - 1) * (1 - sum of p^2). Pairs of
    answers are compared with the task's scorer, so near misses on a scale count for less.
    """
    def apart(a, b):
        return 0.0 if a == b else 1.0 if a is None or b is None else 1 - (score(a, b) + score(b, a)) / 2
    return statistics.mean(statistics.mean(apart(a, b) for a, b in itertools.combinations(answers(r), 2)) for r in rows)


def average(old, new, passes):
    """Add one more scoring pass to per-example scores. Keeps a wrong answer as the one to show."""
    return [{**(n if n["score"] < o["score"] else o), "score": (o["score"] * passes + n["score"]) / (passes + 1),
             "answers": answers(o) + answers(n)}
            for o, n in zip(old, new)]


def clearly_worse(new_rows, old_rows, extra_penalty):
    """True when the new prompt is over 2 standard errors short of the accuracy it needs."""
    gains = [100 * (n["score"] - o["score"]) for n, o in zip(new_rows, old_rows)]
    error = max(statistics.stdev(gains), 100 / len(gains)) / math.sqrt(len(gains))
    return statistics.mean(gains) + 2 * error < extra_penalty


def comparable(settings):
    """Settings that must match to resume a run. The spend limit and worker count may change."""
    config = {k: v for k, v in settings["config"].items() if k not in ("max_spend_usd", "workers", "search")}
    return {**settings, "config": config, "skill": settings["skill"]["files"]}


class Climb:
    def __init__(self, task, run_dir, config, seed=0, client=None):
        self.task, self.config, self.seed = task, config, seed
        self.dir = Path(run_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.dir / "state.json"
        settings = {"task": str(task.folder), "seed": seed, "skill": skill_version(), "config": config,
                    "task_files": task.version("train")}
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else None
        if self.state:
            before = json.loads((self.dir / "settings.json").read_text())
            if comparable(before) != comparable(settings):
                raise SystemExit(f"{self.dir} was started with other settings, task files or another skill version. Use a new run folder.")
        else:
            (self.dir / "settings.json").write_text(json.dumps(settings, indent=2))
        self.spent_path = self.dir / "spent.json"
        self.llm = LLM(config, client, spent=json.loads(self.spent_path.read_text()) if self.spent_path.exists() else 0.0)
        self.classifier = Classifier(self.llm, task, self.dir)
        self.measure = Measurer(config, self.llm, self.dir / "measurements")
        # One judge reading is enough to choose between edits. The chosen edit is then measured in full.
        self.measure_roughly = Measurer({**config, "judge_passes": 1}, self.llm, self.dir / "measurements")
        self.tuner = Tuner(self.llm, task, config, self.dir, seed)
        self.price = config["weights"].get("inconsistency", 0)
        self.repeats = max(2, config["consistency_passes"]) if self.price else 1

    def save_spent(self):
        """Kept apart from the state, so that spending counts even when a step or scoring fails."""
        self.spent_path.write_text(json.dumps(self.llm.spent))

    def save(self):
        self.state["usd"] = self.llm.spent
        temporary = self.state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.state, ensure_ascii=False))
        temporary.replace(self.state_path)

    def prices(self, measured):
        return penalties(measured, self.state["start"] if self.state else measured, self.config)

    def scored(self, prompt, rows, measured, passes=1):
        score, parts = mean_score(rows), self.prices(measured)
        if self.price and passes > 1:  # One pass can't show it, so the cost is then a lower bound.
            parts["inconsistency"] = self.price * 100 * inconsistency(rows, self.task.score)
        return {"prompt": prompt, "score": score, "penalties": parts, "measured": measured,
                "cost": sum(points(score, parts).values()), "rows": rows, "passes": passes}

    def begin(self, train):
        prompt, limit = self.task.prompt, self.config["max_words"]
        if limit and total_words(prompt) > limit:
            raise SystemExit(f"The starting prompts have {total_words(prompt)} words, over the max_words limit of {limit}.")
        measured = self.measure(joined(prompt, priced))
        current = self.scored(prompt, self.classifier.run(prompt, train, "train"), measured)
        self.state = {"step": 0, "rejected_in_a_row": 0, "rejections": [], "diagnosis": None, "validation": [], "start": measured,
                      "current": current, "finished": False, "usd": 0.0}
        while current["passes"] < self.repeats:
            current = self.rescored(current, train)
        self.state["current"] = current
        self.log("start", current, step=0)
        self.save()

    def log(self, decision, result, edit=None, **extra):
        if edit:
            extra = {"pattern": edit["pattern"], "change": edit["change"], **extra}
        append_jsonl(self.dir / "steps.jsonl", [{
            "step": self.state["step"] + 1, "decision": decision, "prompt_id": prompt_id(result["prompt"]), "prompt": result["prompt"],
            "score": result["score"], "examples_scored": len(result["rows"]), "cost": result["cost"],
            "penalties": result["penalties"], "words": result["measured"]["words"],
            "measured": {k: v for k, v in result["measured"].items() if k != "instructions"},
            "usd": self.llm.spent, **extra}])

    def log_unusable(self, problem):
        append_jsonl(self.dir / "steps.jsonl", [{"step": self.state["step"] + 1, "decision": "unusable", "problem": problem, "usd": self.llm.spent}])

    def reject(self, edit, result, examples=()):
        """Remember a rejected edit, for the tuner to see."""
        self.state["rejections"].append({"step": self.state["step"] + 1, "earlier": False, "change": edit["change"],
                                         "result": result, "examples": examples})

    def problem(self, prompt, others):
        """Why an edited prompt can't be scored, or None."""
        limit = self.config["max_words"]
        if prompt == self.state["current"]["prompt"]:
            return "nothing changed"
        if prompt in others:
            return "it is the same as another edit"
        if limit and total_words(prompt) > limit:
            return f"it has {total_words(prompt)} words, over the hard limit of {limit}"
        return self.task.problem(prompt)

    def usable(self, edits):
        """The edits that can be scored, each with its prompt. The others are logged and rejected."""
        if not edits:
            self.log_unusable("no usable answer")
        kept = []
        for edit in edits:
            prompt = {part: edit[f"{part}_prompt"].strip() for part in ("system", "user")}
            problem = self.problem(prompt, [e["prompt"] for e in kept])
            if problem:
                self.log_unusable(problem)
                self.reject(edit, f"Not scored: {problem}.")
            else:
                kept.append({**edit, "prompt": prompt})
        return kept

    def best(self, edits, train):
        """Score the edits on the same random block of examples. Returns the best and rejects the others."""
        block = random.Random(f"block-{self.seed}-{self.state['step'] + 1}").sample(range(len(train)), min(len(train), self.config["block_size"]))
        examples = [train[i] for i in block]
        results = [(e, self.scored(e["prompt"], self.classifier.run(e["prompt"], examples, "train"),
                                   self.measure_roughly(joined(e["prompt"], priced)))) for e in edits]
        (best, _), *others = sorted(results, key=lambda r: r[1]["cost"])
        for edit, result in others:
            self.log("not chosen", result, edit)
            summary, _ = what_changed(result, self.state["current"], train, block, self.task, 0)
            self.reject(edit, f"{summary} Another edit did better.")
        return best

    def try_prompt(self, prompt, train):
        """Score in blocks. Stops early when the prompt is clearly worse than the current one."""
        measured, current = self.measure(joined(prompt, priced)), self.state["current"]
        extra = sum(self.prices(measured).values()) - sum(current["penalties"].values())
        rows, size = [], self.config["block_size"]
        for i in range(0, len(train), size):
            rows += self.classifier.run(prompt, train[i:i + size], "train")
            if len(rows) < len(train) and clearly_worse(rows, current["rows"], extra):
                break
        return self.scored(prompt, rows, measured)

    def rescored(self, result, train):
        """Score a prompt again and average, so one lucky pass does not decide."""
        rows = average(result["rows"], self.classifier.run(result["prompt"], train, "train"), result["passes"])
        return self.scored(result["prompt"], rows, result["measured"], result["passes"] + 1)

    def try_edit(self, edit, train):
        """Score an edit on all the examples, and make it the current prompt if it wins. An edit chosen
        by `best` is scored afresh, because the scoring that made it win was probably a lucky one."""
        result, current = self.try_prompt(edit["prompt"], train), self.state["current"]

        def better():
            return len(result["rows"]) == len(train) and result["cost"] < current["cost"] - 1e-9
        if better() and self.config["confirm_wins"]:
            result, current = self.rescored(result, train), self.rescored(current, train)
            self.state["current"] = current
        while better() and result["passes"] < self.repeats:
            result = self.rescored(result, train)
        kept = better()
        self.log("kept" if kept else "rejected", result, edit, passes=result["passes"], against=current["cost"])
        if kept:
            self.state.update(current=result, diagnosis=None)
        else:
            self.reject(edit, *what_changed(result, current, train, range(len(result["rows"])), self.task, self.config["changes_shown"]))
        return kept

    def step(self, train):
        state = self.state
        edits = self.usable(self.tuner.propose(state, train, state["step"] + 1))
        if len(edits) > 1:
            edits = [self.best(edits, train)]
        kept = any([self.try_edit(edit, train) for edit in edits])
        state["step"] += 1
        state["rejected_in_a_row"] = 0 if kept else state["rejected_in_a_row"] + 1
        state["rejections"] = [{**r, "earlier": r["earlier"] or kept} for r in state["rejections"]
                               if r["step"] > state["step"] - self.config["steps_remembered"]]
        self.save()

    def validate(self):
        """Score the current prompt on validation, if it is new."""
        prompt, scored = self.state["current"]["prompt"], self.state["validation"]
        if not scored or scored[-1]["prompt"] != prompt:
            step = self.state["step"]
            score = self.evaluate(prompt, "validation", f"step {step}" if step else "start")
            scored.append({"step": step, "prompt": prompt, "train": self.state["current"]["score"], "validation": score})
            self.save()

    @property
    def best_kept(self):
        """The kept prompt with the best validation score. The earliest wins a tie."""
        return max(self.state["validation"], key=lambda v: v["validation"])

    def stalled(self):
        """True after `patience` kept edits in a row without a new best validation score, or after
        too many steps in a row without a kept edit. Either limit may be off."""
        scored, patience, losses = self.state["validation"], self.config["patience"], self.config["max_rejections_in_a_row"]
        return bool(patience and len(scored) - 1 - scored.index(self.best_kept) >= patience
                    or losses and self.state["rejected_in_a_row"] >= losses)

    def run(self, max_steps=None):
        try:
            return self._run(self.config["max_steps"] if max_steps is None else max_steps)
        finally:
            self.save_spent()

    def _run(self, limit):
        train = self.task.examples("train")
        random.Random(self.seed).shuffle(train)
        if not self.state:
            self.begin(train)
        self.state["finished"] = False
        self.save()
        self.validate()
        while self.state["step"] < limit and not self.stalled():
            self.step(train)
            self.validate()
            print(f"step {self.state['step']}: cost {self.state['current']['cost']:.2f}, score {self.state['current']['score']:.3f}, "
                  f"validation {self.state['validation'][-1]['validation']:.3f}, ${self.llm.spent:.2f}", flush=True)
        best = self.best_kept
        write_prompt(self.dir, "start", self.task.prompt)
        write_prompt(self.dir, "best", best["prompt"])
        self.evaluate(best["prompt"], "validation", "best")
        print(f"Best on validation: step {best['step']}, {best['validation']:.3f}", flush=True)
        self.state["finished"] = True
        self.save()
        return self.state

    def evaluate(self, prompt, split, name):
        """Score a prompt on a split once. The stored score is reused while the split, the labels
        and the classifier stay the same."""
        path = self.dir / f"scores-{split}.json"
        scores = json.loads(path.read_text()) if path.exists() else {}
        key = digest(prompt_id(prompt), json.dumps(self.config["models"]["classifier"], sort_keys=True), self.task.version(split), str(self.repeats))
        if key not in scores:
            try:
                runs = [self.classifier.run(prompt, self.task.examples(split), split) for _ in range(self.repeats)]
            finally:
                self.save_spent()
            rows, calls = runs[0], [r for run in runs for r in run]
            for passes, run in enumerate(runs[1:], 1):
                rows = average(rows, run, passes)
            scores[key] = {"prompt": prompt_id(prompt), "score": mean_score(rows), "examples": len(rows),
                           "input_from_cache": round(cached_share(calls), 2), "usd": sum(r["usd"] for r in calls), "names": []}
            print(f"{name} on {split}: ${1000 * scores[key]['usd'] / len(calls):.3f} per 1,000 calls, "
                  f"{scores[key]['input_from_cache']:.0%} of the input read from the cache", flush=True)
            if self.price:
                scores[key]["inconsistency"] = inconsistency(rows, self.task.score)
                print(f"{name} on {split}: two runs disagree on {scores[key]['inconsistency']:.1%} of inputs", flush=True)
        if name not in scores[key]["names"]:
            scores[key]["names"].append(name)
        path.write_text(json.dumps(scores, indent=2))
        return scores[key]["score"]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("task")
    parser.add_argument("run")
    parser.add_argument("--config", help="JSON file with settings that replace the defaults")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--no-penalties", action="store_true", help="tune for accuracy only, with every weight at 0")
    parser.add_argument("--evaluate", choices=["validation", "test"], help="score a prompt instead of tuning")
    parser.add_argument("--prompt", default="best",
                        help="name of the prompts to evaluate: NAME-system.md and NAME-user.md in the run folder (best or start, default: best)")
    args = parser.parse_args()
    task = Task(args.task)
    config, seed = load_config(args.config), args.seed
    if args.no_penalties:
        config["weights"] = {kind: 0 for kind in config["weights"]}
    settings = Path(args.run) / "settings.json"
    if args.evaluate and settings.exists():
        saved = json.loads(settings.read_text())
        # Keeps the run's settings, except that --config may change the spend limit.
        limit = json.loads(Path(args.config).read_text()).get("max_spend_usd") if args.config else None
        config, seed = {**saved["config"], **({"max_spend_usd": limit} if limit else {})}, saved["seed"]
    climb = Climb(task, args.run, config, seed)
    try:
        if args.evaluate:
            score = climb.evaluate(task.prompt if args.prompt == "start" else read_prompt(climb.dir, args.prompt), args.evaluate, args.prompt)
            print(f"{args.evaluate} score: {score:.3f}, ${climb.llm.spent:.2f}")
        else:
            climb.run()
    except SpendLimit as stop:
        raise SystemExit(f"Stopped: {stop}. Raise max_spend_usd and run again to resume.")


if __name__ == "__main__":
    main()
