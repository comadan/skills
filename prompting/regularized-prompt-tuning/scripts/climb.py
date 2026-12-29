"""Tune a system and user prompt together by hill climbing on a regularized cost.

    python climb.py TASK_DIR RUN_DIR [--config overrides.json] [--seed 0]
    python climb.py TASK_DIR RUN_DIR --evaluate test [--prompt NAME]

The loop reads training examples only, then scores the first and last prompts on
validation. It never opens the test file, which only --evaluate reads. Running the
same command again resumes an unfinished run.
"""
import argparse
import collections
import itertools
import json
import math
import random
import statistics
from pathlib import Path

from common import (LLM, Classifier, SpendLimit, Task, append_jsonl, cached_share, digest, fill, joined, load_config, mean_score,
                    priced, prompt_id, read_prompt, skill_version, template, write_prompt)
from measure import Measurer, free_words, penalties

EDIT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["pattern", "change", "system_prompt", "user_prompt"],
    "properties": {k: {"type": "string"} for k in ("pattern", "change", "system_prompt", "user_prompt")}}
PRICES = {
    "length": "{:g} points per 300 words over the free length", "perplexity": "{:g} points per unit of added surprise (unnatural wording)",
    "conceptual": "{:g} points per conceptual instruction", "specific": "{:g} points per specific instruction",
    "one_off": "{:g} points per one-off special case",
    "inconsistency": "{:g} points per 1% chance that two runs on the same input give different answers"}


def show_example(row, example, with_evidence=True, repeats=False):
    lines = [f"<input>{example['input']}</input>", f"Correct answer: {row['label']}",
             f"Model's answer: {row['prediction'] if row['prediction'] is not None else 'none'}"]
    if with_evidence:
        lines.append(f"Evidence the model gave: {row['evidence'] or 'none'}")
    if repeats and len(set(answers(row))) > 1:
        lines.append(f"The answer changes between runs: {', '.join(str(a) for a in answers(row))}")
    return "\n".join(lines)


def total_words(prompt):
    return len(joined(prompt).split())


def show_cost(state, start, config):
    weights = config["weights"]
    lines = [f"Wrong answers: {100 - 100 * state['score']:.1f} points"]
    lines += [f"{kind.replace('_', '-').capitalize()}: {value:.2f} points, priced at {PRICES[kind].format(weights[kind])}"
              for kind, value in state["penalties"].items()]
    lines.append(f"Total: {state['cost']:.2f} points")
    if weights["length"]:
        lines.append(f"Length of both prompts, without locked sections: {state['measured']['words']} words. "
                     f"The first {free_words(config, start)} words are free.")
    if config["max_words"]:
        lines.append(f"Hard limit: {config['max_words']} words, locked sections included. "
                     f"The prompts now have {total_words(state['prompt'])}.")
    priced = [f"- {i['type']}: {i['quote']}" for i in state["measured"].get("instructions", []) if weights[i["type"]]]
    if priced:
        lines += ["Instructions that cost points:", *priced]
    return "\n".join(lines)


def show_confusions(rows, labeled):
    """How often each correct answer was mistaken for another, so the tuner sees more than a sample."""
    wrong = collections.Counter((r["label"], r["prediction"]) for r in rows if r["score"] < 1)
    if not labeled or not wrong:
        return ""
    lines = [f"- {n} times: correct answer {label}, model's answer {got or 'none'}" for (label, got), n in wrong.most_common(10)]
    return f"All {sum(wrong.values())} failures by type, most common first:\n" + "\n".join(lines) + "\n\nA random sample of them:\n\n"


def show_rejections(rejections):
    """Rejected edits, oldest first, split by whether they were tried on the current prompts."""
    parts = []
    for title, earlier in (("Tried on earlier versions of the prompts, before the last accepted edit:", True),
                           ("Tried on the current prompts:", False)):
        lines = [f"- {r['change']} ({r['result']})" for r in rejections if r["earlier"] == earlier]
        if lines:
            parts.append("\n".join([title, *lines]))
    return "\n\n".join(parts) or "None"


def answers(row):
    """The answers from every pass so far."""
    return row.get("answers") or [row["prediction"]]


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

    def scored(self, prompt, rows, measured, passes=1):
        parts = penalties(measured, self.state["start"] if self.state else measured, self.config)
        score = mean_score(rows)
        if self.price and passes > 1:  # One pass can't show it, so the cost is then a lower bound.
            parts["inconsistency"] = self.price * 100 * inconsistency(rows, self.task.score)
        return {"prompt": prompt, "score": score, "penalties": parts, "measured": measured,
                "cost": 100 * (1 - score) + sum(parts.values()), "rows": rows, "passes": passes}

    def begin(self, train):
        prompt, limit = self.task.prompt, self.config["max_words"]
        if limit and total_words(prompt) > limit:
            raise SystemExit(f"The starting prompts have {total_words(prompt)} words, over the max_words limit of {limit}.")
        measured = self.measure(joined(prompt, priced))
        current = self.scored(prompt, self.classifier.run(prompt, train, "train"), measured)
        self.state = {"step": 0, "rejected_in_a_row": 0, "recent_rejections": [], "start": measured,
                      "current": current, "finished": False, "usd": 0.0}
        while current["passes"] < self.repeats:
            current = self.rescored(current, train)
        self.state["current"] = current
        self.log(0, "start", current)
        self.save()

    def log(self, step, decision, result, **extra):
        append_jsonl(self.dir / "steps.jsonl", [{
            "step": step, "decision": decision, "prompt_id": prompt_id(result["prompt"]), "prompt": result["prompt"],
            "score": result["score"], "examples_scored": len(result["rows"]), "cost": result["cost"],
            "penalties": result["penalties"], "words": result["measured"]["words"],
            "measured": {k: v for k, v in result["measured"].items() if k != "instructions"},
            "usd": self.llm.spent, **extra}])

    def propose(self, train, step):
        current, pick = self.state["current"], random.Random(f"{self.seed}-{step}")
        pairs = list(zip(current["rows"], train))
        wrong = [p for p in pairs if p[0]["score"] < 1]
        right = [p for p in pairs if p[0]["score"] == 1]
        wrong = pick.sample(wrong, min(len(wrong), self.config["failures_shown"]))
        right = pick.sample(right, min(len(right), self.config["successes_shown"]))
        advice = self.config["advice"]
        reply = self.llm.call(
            "tuner", fill(template("tuner-system"), ADVICE=f"\n## Advice\n\n{advice}" if advice else "").strip(),
            fill(template("tuner-user"), SYSTEM=current["prompt"]["system"], USER=current["prompt"]["user"], COST=show_cost(current, self.state["start"], self.config),
                 FAILURES=show_confusions(current["rows"], self.task.labels) + "\n\n".join(show_example(*p, repeats=bool(self.price)) for p in wrong) or "None",
                 SUCCESSES="\n\n".join(show_example(*p, with_evidence=False) for p in right) or "None",
                 REJECTED=show_rejections(self.state["recent_rejections"])), EDIT_SCHEMA)
        append_jsonl(self.dir / "edits.jsonl", [{"step": step, "failures_shown": [p[1]["id"] for p in wrong], **reply}])
        return reply["data"]

    def try_prompt(self, prompt, train):
        """Score in blocks. Stops early when the prompt is clearly worse than the current one."""
        measured, current = self.measure(joined(prompt, priced)), self.state["current"]
        extra = sum(penalties(measured, self.state["start"], self.config).values()) - sum(current["penalties"].values())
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

    def step(self, train):
        state, number = self.state, self.state["step"] + 1
        current, edit = state["current"], self.propose(train, number)
        prompt = {part: (edit or {}).get(f"{part}_prompt", "").strip() for part in ("system", "user")}
        limit = self.config["max_words"]
        problem = "no usable answer" if not edit else "nothing changed" if prompt == current["prompt"] else self.task.problem(prompt)
        if not problem and limit and total_words(prompt) > limit:
            problem = f"it has {total_words(prompt)} words, over the hard limit of {limit}"
        kept, outcome = False, f"Not scored: {problem}."
        if problem:
            append_jsonl(self.dir / "steps.jsonl", [{"step": number, "decision": "unusable", "problem": problem, "usd": self.llm.spent}])
        else:
            result = self.try_prompt(prompt, train)

            def better():
                return len(result["rows"]) == len(train) and result["cost"] < current["cost"] - 1e-9
            if better() and self.config["confirm_wins"]:
                result, current = self.rescored(result, train), self.rescored(current, train)
                state["current"] = current
            while better() and result["passes"] < self.repeats:
                result = self.rescored(result, train)
            kept = better()
            self.log(number, "kept" if kept else "rejected", result, pattern=edit["pattern"], change=edit["change"],
                     passes=result["passes"], against=current["cost"])
            # A prompt stopped early is compared on the examples it was scored on.
            old = 100 * (1 - mean_score(current["rows"][:len(result["rows"])])) + sum(current["penalties"].values())
            outcome = f"Cost went from {old:.2f} to {result['cost']:.2f}."
        if kept:
            state["current"] = result
            for rejection in state["recent_rejections"]:
                rejection["earlier"] = True
        elif edit:
            state["recent_rejections"].append({"change": edit["change"], "result": outcome, "earlier": False})
            del state["recent_rejections"][:max(0, len(state["recent_rejections"]) - self.config["rejections_shown"])]
        state["rejected_in_a_row"] = 0 if kept else state["rejected_in_a_row"] + 1
        state["step"] = number
        self.save()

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
        while self.state["step"] < limit and self.state["rejected_in_a_row"] < self.config["max_rejections_in_a_row"]:
            self.step(train)
            print(f"step {self.state['step']}: cost {self.state['current']['cost']:.2f}, "
                  f"score {self.state['current']['score']:.3f}, ${self.llm.spent:.2f}", flush=True)
        write_prompt(self.dir, "start", self.task.prompt)
        write_prompt(self.dir, "best", self.state["current"]["prompt"])
        for name, prompt in (("start", self.task.prompt), ("best", self.state["current"]["prompt"])):
            self.evaluate(prompt, "validation", name)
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
    parser.add_argument("--evaluate", choices=["validation", "test"], help="score a prompt instead of tuning")
    parser.add_argument("--prompt", default="best",
                        help="name of the prompts to evaluate: NAME-system.md and NAME-user.md in the run folder (best or start, default: best)")
    args = parser.parse_args()
    task = Task(args.task)
    config, seed = load_config(args.config), args.seed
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
