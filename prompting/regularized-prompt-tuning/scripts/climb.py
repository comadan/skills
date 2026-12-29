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



def fields(**properties):
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


TEXT, NUMBER = {"type": "string"}, {"type": "integer"}
EDIT_SCHEMA = fields(pattern=TEXT, change=TEXT, system_prompt=TEXT, user_prompt=TEXT)
EDITS_SCHEMA = fields(edits={"type": "array", "items": EDIT_SCHEMA})
DIAGNOSIS_SCHEMA = fields(
    mistakes={"type": "array", "items": fields(number=NUMBER, cause=TEXT)},
    themes={"type": "array", "items": fields(cause=TEXT, gap=TEXT, mistakes={"type": "array", "items": NUMBER})})
PRICES = {
    "length": "{:g} points per 300 words over the free length", "perplexity": "{:g} points per unit of added surprise (unnatural wording)",
    "conceptual": "{:g} points per conceptual instruction", "specific": "{:g} points per specific instruction",
    "one_off": "{:g} points per one-off special case",
    "inconsistency": "{:g} points per 1% chance that two runs on the same input give different answers"}


class Room:
    """Limits how much example text one tuner call holds, at about 3 characters per token."""

    def __init__(self, tokens):
        self.left = 3 * tokens

    def fit(self, texts, least=0):
        """The first texts that fit. Always takes the first `least`, even if they are too long."""
        kept = []
        for text in texts:
            if len(kept) >= least and len(text) > self.left:
                break
            kept.append(text)
            self.left -= len(text)
        return kept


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


def count_types(pairs, most=10):
    """Counts of (correct answer, model's answer), most common first."""
    return [f"{n} times: correct answer {label}, model's answer {got or 'none'}"
            for (label, got), n in collections.Counter(pairs).most_common(most)]


def show_confusions(rows, labeled):
    """How often each correct answer was mistaken for another, so the tuner sees more than a sample."""
    wrong = [(r["label"], r["prediction"]) for r in rows if r["score"] < 1]
    if not labeled or not wrong:
        return ""
    return f"All {len(wrong)} failures by type, most common first:\n" + "\n".join(f"- {x}" for x in count_types(wrong)) + "\n\n"


def spread_sample(wrong, size, pick):
    """A random sample of (row, example) pairs with each type of mistake in proportion."""
    wrong = sorted(pick.sample(wrong, len(wrong)), key=lambda p: (str(p[0]["label"]), str(p[0]["prediction"])))
    size = min(size, len(wrong))
    return [wrong[i * len(wrong) // size] for i in range(size)]


def show_themes(diagnosis, pairs, size, pick, room, repeats=False):
    """The causes found by the diagnosis, largest first, with up to `size` failures shared among them.
    Returns the text and the ids of the failures shown."""
    themes = diagnosis["themes"]
    sorted_out = sum(len(t["ids"]) for t in themes)
    lines = [f"{diagnosis['read']} failures were sorted by cause. The causes, largest first:"]
    lines += [f"{n}. {t['cause']} ({len(t['ids'])} failures) What the instructions lack: {t['gap']}" for n, t in enumerate(themes, 1)]
    if diagnosis["read"] > sorted_out:
        lines.append(f"{diagnosis['read'] - sorted_out} more share no cause with the others.")
    queues = [pick.sample(t["ids"], len(t["ids"])) for t in themes]
    turns = [(n, i) for row in itertools.zip_longest(*queues) for n, i in enumerate(row, 1) if i is not None]
    known = {e["id"]: (r, e) for r, e in pairs}
    texts = room.fit([f"Cause {n}\n{show_example(*known[i], repeats=repeats)}" for n, i in turns[:size]], least=1)
    shown = sorted(zip(turns, texts), key=lambda t: t[0][0])
    return "\n".join(lines) + "\n\nExamples:\n\n" + "\n\n".join(t for _, t in shown), [i for (_, i), _ in shown]


def show_effects(effects, labeled):
    """Which part of the cost a rejected edit moved, and how many answers it changed, of which types."""
    moved = [f"{k.replace('_', '-')} {a:.2f} to {b:.2f}" for k, (a, b) in effects["points"].items() if abs(a - b) >= 0.005]
    lines = [f"  Points: {', '.join(moved) or 'no change'}.",
             f"  Fixed {len(effects['fixed'])} and broke {len(effects['broke'])} of the {effects['scored']} answers checked."]
    if labeled:
        for title, kind, key in (("removed", "fixed", "was"), ("added", "broke", "now")):
            types = count_types([(c["label"], c[key]) for c in effects[kind]], 3)
            if types:
                lines.append(f"  Most common mistakes {title}: {'; '.join(types)}.")
    return lines


def show_rejections(rejections, inputs=None, labeled=None, size=0, room=None):
    """Rejected edits, oldest first, split by whether they were tried on the current prompts. Those
    tried on the current prompts show up to `size` answers they fixed and broke. The newest get room first."""
    examples = {}
    for n, r in reversed(list(enumerate(rejections))):
        if r.get("effects") and not r["earlier"]:
            pairs = itertools.zip_longest(*([(kind, c) for c in r["effects"][kind][:size]] for kind in ("fixed", "broke")))
            examples[n] = room.fit([f"  {kind.capitalize()}: <input>{inputs[c['id']]}</input> Correct answer: {c['label']}. "
                                    f"Before: {c['was'] or 'none'}. After: {c['now'] or 'none'}."
                                    for kind, c in filter(None, itertools.chain(*pairs))])
    parts = []
    for title, earlier in (("Tried on earlier versions of the prompts, before the last accepted edit:", True),
                           ("Tried on the current prompts:", False)):
        lines = []
        for n, r in enumerate(rejections):
            if r["earlier"] == earlier:
                lines.append(f"- {r['change']} ({r['result']})")
                if r.get("effects"):
                    lines += show_effects(r["effects"], labeled) + sorted(examples.get(n, []), key=lambda x: x.startswith("  Broke"))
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


def counterparts(result, current):
    """The current prompt's rows for the examples that a new prompt was scored on."""
    return [current["rows"][i] for i in result.get("indexes") or range(len(result["rows"]))]


def changed_answers(result, current, score):
    """The points an edit moved, and the answers it fixed and broke. Where a prompt ran several times, every run must be better
    (or worse) than every run of the other prompt, so that answers which vary anyway are left out."""
    def span(row):
        scores = [0.0 if a is None else score(a, row["label"]) for a in answers(row)]
        return min(scores), max(scores)
    before = counterparts(result, current)
    parts = [{"wrong answers": 100 * (1 - mean_score(rows)), **prices}
             for rows, prices in ((before, current["penalties"]), (result["rows"], result["penalties"]))]
    changed = {"scored": len(result["rows"]), "fixed": [], "broke": [],
               "points": {k: [parts[0][k], parts[1][k]] for k in parts[0] if k in parts[1]}}
    for new, old in zip(result["rows"], before):
        (new_low, new_high), (old_low, old_high) = span(new), span(old)
        if new_low > old_high or new_high < old_low:
            changed["fixed" if new_low > old_high else "broke"].append(
                {"id": new["id"], "label": new["label"], "was": old["prediction"], "now": new["prediction"]})
    return changed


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

    def diagnose(self, wrong, pick):
        """Sort a large sample of the mistakes by cause. Done once for each version of the prompts."""
        current = self.state["current"]
        saved = self.state.get("diagnosis")
        if saved and saved["prompt_id"] == prompt_id(current["prompt"]):
            return saved
        def shown(size):
            sample = spread_sample(wrong, size, random.Random(seed))
            return sample, [f"Mistake {n}\n{show_example(*p, repeats=bool(self.price))}" for n, p in enumerate(sample, 1)]
        seed, size = pick.random(), min(self.config["failures_diagnosed"], len(wrong))
        while size > 1 and sum(map(len, shown(size)[1])) > 3 * self.config["max_example_tokens"]:
            size -= 1  # Take fewer of every type, rather than cut off the last types.
        sample, texts = shown(size)
        reply = self.llm.call(
            "tuner", template("diagnosis-system"),
            fill(template("diagnosis-user"), SYSTEM=current["prompt"]["system"], USER=current["prompt"]["user"],
                 MISTAKES="\n\n".join(texts)),
            DIAGNOSIS_SCHEMA)
        themes, left = [], {n: p[1]["id"] for n, p in enumerate(sample, 1)}
        for theme in (reply["data"] or {}).get("themes", []):
            ids = [left.pop(n) for n in theme["mistakes"] if n in left]  # A mistake counts for one theme only.
            if ids:
                themes.append({"cause": theme["cause"], "gap": theme["gap"], "ids": ids})
        themes.sort(key=lambda t: -len(t["ids"]))
        self.state["diagnosis"] = {"prompt_id": prompt_id(current["prompt"]), "read": len(sample), "themes": themes}
        append_jsonl(self.dir / "diagnoses.jsonl", [{"step": self.state["step"] + 1, **self.state["diagnosis"], **reply}])
        return self.state["diagnosis"]

    def propose(self, train, step):
        """Ask the tuner for edits. Returns a list, which is empty when there is no usable answer."""
        current, pick, config = self.state["current"], random.Random(f"{self.seed}-{step}"), self.config
        pairs, repeats, room = list(zip(current["rows"], train)), bool(self.price), Room(config["max_example_tokens"])
        wrong = [p for p in pairs if p[0]["score"] < 1]
        right = [p for p in pairs if p[0]["score"] == 1]
        diagnosis = self.diagnose(wrong, pick) if config["failures_diagnosed"] and wrong else None
        failures = show_confusions(current["rows"], self.task.labels)
        if diagnosis and diagnosis["themes"]:
            text, shown = show_themes(diagnosis, pairs, config["failures_shown"], pick, room, repeats)
            failures += text
        else:
            diagnosis, sample = None, pick.sample(wrong, min(len(wrong), config["failures_shown"]))
            texts = room.fit([show_example(*p, repeats=repeats) for p in sample], least=1)
            shown = [p[1]["id"] for p, _ in zip(sample, texts)]
            failures += "A random sample of them:\n\n" if failures else ""
            failures += "\n\n".join(texts)
        right = pick.sample(right, min(len(right), config["successes_shown"]))
        advice, count, rejections = config["advice"], config["edits_per_step"], self.state["recent_rejections"]
        request = [f"Make {count} different edits, each to the current prompts." if count > 1 else "Make one edit."]
        if diagnosis:
            request.append("Prefer the causes behind the most failures, unless the rejected edits show that a cause is hard to fix.")
        if any(r.get("effects") for r in rejections):
            request.append("If a rejected edit fixed many answers but broke others, consider a new version that keeps the gains "
                           "and avoids the losses. A few answers change by chance.")
        reply = self.llm.call(
            "tuner", fill(template("tuner-system"), ADVICE=f"\n## Advice\n\n{advice}" if advice else "",
                          SEVERAL="\n" + fill(template("tuner-several"), COUNT=count) + "\n" if count > 1 else "").strip(),
            fill(template("tuner-user"), SYSTEM=current["prompt"]["system"], USER=current["prompt"]["user"], COST=show_cost(current, self.state["start"], config),
                 FAILURES=failures or "None",
                 SUCCESSES="\n\n".join(room.fit(show_example(*p, with_evidence=False) for p in right)) or "None",
                 REJECTED=show_rejections(rejections, {e["id"]: e["input"] for e in train}, self.task.labels, config["effects_shown"], room),
                 REQUEST=" ".join(request)), EDITS_SCHEMA if count > 1 else EDIT_SCHEMA)
        append_jsonl(self.dir / "edits.jsonl", [{"step": step, "failures_shown": shown, **reply}])
        if not reply["data"]:
            return []
        return reply["data"]["edits"][:count] if count > 1 else [reply["data"]]

    def problem(self, prompt, others):
        """Why an edited prompt can't be scored, or None."""
        limit = self.config["max_words"]
        if prompt == self.state["current"]["prompt"]:
            return "nothing changed"
        if prompt in others:
            return "it is the same as another edit"
        problem = self.task.problem(prompt)
        if not problem and limit and total_words(prompt) > limit:
            problem = f"it has {total_words(prompt)} words, over the hard limit of {limit}"
        return problem

    def rejection(self, change, note, result=None):
        entry = {"change": change, "result": note, "earlier": False}
        if result and self.config["effects_shown"]:
            entry["effects"] = changed_answers(result, self.state["current"], self.task.score)
        return entry

    def cost_change(self, result):
        """A prompt scored on some of the examples is compared on those."""
        current = self.state["current"]
        old = 100 * (1 - mean_score(counterparts(result, current))) + sum(current["penalties"].values())
        return f"ost went from {old:.2f} to {result['cost']:.2f}"

    def first_block(self, prompt, train, order):
        """Score a prompt on one block, to choose between the edits of one step."""
        indexes = order[:self.config["block_size"]]
        rows = self.classifier.run(prompt, [train[i] for i in indexes], "train")
        return {**self.scored(prompt, rows, self.measure_roughly(joined(prompt, priced))), "indexes": indexes}

    def try_prompt(self, prompt, train, order):
        """Score in blocks. Stops early when the prompt is clearly worse than the current one."""
        measured, current = self.measure(joined(prompt, priced)), self.state["current"]
        extra = sum(penalties(measured, self.state["start"], self.config).values()) - sum(current["penalties"].values())
        rows, size, compared = [], self.config["block_size"], [current["rows"][i] for i in order]
        while len(rows) < len(train):
            if rows and clearly_worse(rows, compared, extra):
                return {**self.scored(prompt, rows, measured), "indexes": order[:len(rows)]}
            rows += self.classifier.run(prompt, [train[i] for i in order[len(rows):len(rows) + size]], "train")
        return self.scored(prompt, [row for _, row in sorted(zip(order, rows), key=lambda pair: pair[0])], measured)

    def rescored(self, result, train):
        """Score a prompt again and average, so one lucky pass does not decide."""
        rows = average(result["rows"], self.classifier.run(result["prompt"], train, "train"), result["passes"])
        return self.scored(result["prompt"], rows, result["measured"], result["passes"] + 1)

    def step(self, train):
        state, number = self.state, self.state["step"] + 1
        usable, rejections, kept, order = [], [], False, list(range(len(train)))
        for edit in self.propose(train, number) or [None]:
            prompt = {part: (edit or {}).get(f"{part}_prompt", "").strip() for part in ("system", "user")}
            problem = self.problem(prompt, [p for _, p in usable]) if edit else "no usable answer"
            if not problem:
                usable.append((edit, prompt))
                continue
            append_jsonl(self.dir / "steps.jsonl", [{"step": number, "decision": "unusable", "problem": problem, "usd": self.llm.spent}])
            if edit:
                rejections.append(self.rejection(edit["change"], f"Not scored: {problem}."))
        if len(usable) > 1:
            # Start at another place each step, so that the choice is not always made on the same examples.
            start = random.Random(f"order-{self.seed}-{number}").randrange(len(train))
            order = order[start:] + order[:start]
            trials = sorted(((edit, self.first_block(prompt, train, order)) for edit, prompt in usable), key=lambda t: t[1]["cost"])
            for edit, result in trials[1:]:
                self.log(number, "not chosen", result, pattern=edit["pattern"], change=edit["change"])
                rejections.append(self.rejection(
                    edit["change"], f"On {len(result['rows'])} examples, the c{self.cost_change(result)}. Another edit did better.", result))
            # The winner is scored afresh, because the pass that made it win was probably a lucky one.
            usable = [(trials[0][0], trials[0][1]["prompt"])]
        for edit, prompt in usable:
            result, current = self.try_prompt(prompt, train, order), state["current"]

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
            if kept:
                state["current"] = result
            else:
                rejections.append(self.rejection(edit["change"], f"C{self.cost_change(result)}.", result))
        state["recent_rejections"] += rejections
        if kept:
            for rejection in state["recent_rejections"]:
                rejection["earlier"] = True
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
