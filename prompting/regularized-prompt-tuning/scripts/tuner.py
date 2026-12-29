"""The tuner's side of the climb: what it reads about the current prompts, and the edits it proposes."""
import collections
import itertools
import random

from common import answers, append_jsonl, fill, mean_score, template, total_words
from measure import free_words


def fields(**properties):
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


def list_of(items):
    return {"type": "array", "items": items}


TEXT, NUMBER = {"type": "string"}, {"type": "integer"}
EDITS_SCHEMA = fields(edits=list_of(fields(pattern=TEXT, change=TEXT, system_prompt=TEXT, user_prompt=TEXT)))
DIAGNOSIS_SCHEMA = fields(mistakes=list_of(fields(number=NUMBER, cause=TEXT)),
                          themes=list_of(fields(cause=TEXT, gap=TEXT, mistakes=list_of(NUMBER))))
PRICES = {
    "length": "{:g} points per 300 words over the free length", "perplexity": "{:g} points per unit of added surprise (unnatural wording)",
    "conceptual": "{:g} points per conceptual instruction", "specific": "{:g} points per specific instruction",
    "one_off": "{:g} points per one-off special case",
    "inconsistency": "{:g} points per 1% chance that two runs on the same input give different answers"}


def fit(texts, tokens):
    """The first texts that fit, at about 3 characters per token. Always keeps one."""
    kept, left = [], 3 * tokens
    for text in texts:
        left -= len(text)
        if kept and left < 0:
            break
        kept.append(text)
    return kept


def show_example(row, example, with_evidence=True, repeats=False):
    lines = [f"<input>{example['input']}</input>", f"Correct answer: {row['label']}",
             f"Model's answer: {row['prediction'] if row['prediction'] is not None else 'none'}"]
    if with_evidence:
        lines.append(f"Evidence the model gave: {row['evidence'] or 'none'}")
    if repeats and len(set(answers(row))) > 1:
        lines.append(f"The answer changes between runs: {', '.join(str(a) for a in answers(row))}")
    return "\n".join(lines)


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


def count_types(mistakes, most):
    """Counts of (correct answer, wrong answer), most common first."""
    return [f"{n} times: correct answer {label}, model's answer {got or 'none'}"
            for (label, got), n in collections.Counter(mistakes).most_common(most)]


def spread(wrong, pick):
    """Shuffle (row, example) pairs so that any first part holds each type of mistake in proportion."""
    types = collections.defaultdict(list)
    for pair in pick.sample(wrong, len(wrong)):
        types[pair[0]["label"], pair[0]["prediction"]].append(pair)
    placed = [((n + pick.random()) / len(pairs), pair) for pairs in types.values() for n, pair in enumerate(pairs)]
    return [pair for _, pair in sorted(placed, key=lambda p: p[0])]


def what_changed(result, current, train, indexes, task, size):
    """What an edit did on the examples it was scored on: a summary, and up to `size` answers it fixed and
    as many it broke.

    Where a prompt ran several times, an answer counts only if every run is better (or worse) than
    every run of the other prompt. That leaves out answers which vary anyway.
    """
    def span(row):
        scores = [0.0 if a is None else task.score(a, row["label"]) for a in answers(row)]
        return min(scores), max(scores)
    old_rows = [current["rows"][i] for i in indexes]
    before = {"wrong answers": 100 * (1 - mean_score(old_rows)), **current["penalties"]}
    after = {"wrong answers": 100 * (1 - result["score"]), **result["penalties"]}
    moved = [f"{k.replace('_', '-')} {before[k]:.2f} to {after[k]:.2f}" for k in before if abs(after.get(k, before[k]) - before[k]) >= 0.005]
    changed = {"Fixed": [], "Broke": []}
    for i, new, old in zip(indexes, result["rows"], old_rows):
        (new_low, new_high), (old_low, old_high) = span(new), span(old)
        if new_low > old_high or new_high < old_low:
            kind, wrong = ("Fixed", old) if new_low > old_high else ("Broke", new)
            changed[kind].append(((new["label"], wrong["prediction"]),
                                  f"{kind}: <input>{train[i]['input']}</input> Correct answer: {new['label']}. "
                                  f"Before: {old['prediction'] or 'none'}. After: {new['prediction'] or 'none'}."))
    summary = [f"On {len(indexes)} examples, the cost went from {sum(before.values()):.2f} to {result['cost']:.2f}"
               + (f" ({', '.join(moved)})." if moved else ".")]
    for kind, items in changed.items():
        types = count_types([t for t, _ in items], 2) if task.labels else []
        summary.append(f"{kind} {len(items)}" + (f" ({'; '.join(types)})." if types else "."))
    return " ".join(summary), [text for items in changed.values() for _, text in items[:size]]


def show_rejections(rejections, tokens):
    """Rejected edits, newest first. The oldest are left out if they don't fit."""
    texts = []
    for r in reversed(rejections):
        when = "Tried before the last accepted edit" if r["earlier"] else "Tried on the current prompts"
        texts.append("\n".join([f"- {when}: {r['change']}", f"  {r['result']}", *(f"  {e}" for e in r["examples"] if not r["earlier"])]))
    return "\n".join(fit(texts, tokens)) or "None"


class Tuner:
    def __init__(self, llm, task, config, run_dir, seed):
        self.llm, self.task, self.config, self.dir, self.seed = llm, task, config, run_dir, seed
        self.repeats = bool(config["weights"].get("inconsistency"))

    def show(self, titles, pairs):
        return fit([f"{title}\n{show_example(*p, repeats=self.repeats)}" for title, p in zip(titles, pairs)], self.config["max_example_tokens"])

    def diagnose(self, prompt, wrong, step, pick):
        """Sort a large sample of the mistakes by cause. Returns how many were read and the themes, largest first."""
        sample = spread(wrong, pick)[:self.config["failures_diagnosed"]]
        if not sample:
            return {"read": 0, "themes": []}
        texts = self.show((f"Mistake {n}" for n in itertools.count(1)), sample)
        reply = self.llm.call("tuner", template("diagnosis-system"), fill(
            template("diagnosis-user"), SYSTEM=prompt["system"], USER=prompt["user"], MISTAKES="\n\n".join(texts)), DIAGNOSIS_SCHEMA)
        left, themes = {n: p[1]["id"] for n, p in enumerate(sample[:len(texts)], 1)}, []
        for theme in (reply["data"] or {}).get("themes", []):
            ids = [left.pop(n) for n in theme["mistakes"] if n in left]  # A mistake counts for one theme only.
            if ids:
                themes.append({"cause": theme["cause"], "gap": theme["gap"], "ids": ids})
        themes.sort(key=lambda t: -len(t["ids"]))
        append_jsonl(self.dir / "diagnoses.jsonl", [{"step": step, "read": len(texts), "themes": themes, **reply}])
        return {"read": len(texts), "themes": themes}

    def show_failures(self, diagnosis, wrong, pick):
        """The types of all failures, the causes, and some failures from every cause in turn."""
        parts, themes = [], diagnosis["themes"]
        if self.task.labels:
            parts.append(f"All {len(wrong)} failures by type, most common first:\n" + "\n".join(
                f"- {x}" for x in count_types([(r["label"], r["prediction"]) for r, _ in wrong], 10)))
        if themes:
            parts.append(f"{diagnosis['read']} failures were sorted by cause. The causes, largest first:\n" + "\n".join(
                f"{n}. {t['cause']} ({len(t['ids'])} failures) What the instructions lack: {t['gap']}" for n, t in enumerate(themes, 1)))
        known = {e["id"]: (r, e) for r, e in wrong}
        groups = [[i for i in t["ids"] if i in known] for t in themes] or [list(known)]
        turns = itertools.zip_longest(*([(n, i) for i in pick.sample(ids, len(ids))] for n, ids in enumerate(groups, 1)))
        chosen = [t for turn in turns for t in turn if t][:self.config["failures_shown"]]
        parts += self.show((f"Example of cause {n}" if themes else "Example" for n, _ in chosen), [known[i] for _, i in chosen])
        return "\n\n".join(parts)

    def propose(self, state, train, step):
        """Ask for edits to the current prompts. Returns an empty list when the answer is unusable."""
        config, current, pick = self.config, state["current"], random.Random(f"{self.seed}-{step}")
        pairs = list(zip(current["rows"], train))
        wrong, right = [p for p in pairs if p[0]["score"] < 1], [p for p in pairs if p[0]["score"] == 1]
        if wrong and not state["diagnosis"]:  # Kept until the prompts change.
            state["diagnosis"] = self.diagnose(current["prompt"], wrong, step, pick)
        right = pick.sample(right, min(len(right), config["successes_shown"]))
        reply = self.llm.call(
            "tuner", fill(template("tuner-system"), COUNT=config["edits_per_step"],
                          ADVICE=f"\n## Advice\n\n{config['advice']}" if config["advice"] else "").strip(),
            fill(template("tuner-user"), COUNT=config["edits_per_step"], SYSTEM=current["prompt"]["system"], USER=current["prompt"]["user"],
                 COST=show_cost(current, state["start"], config),
                 FAILURES=self.show_failures(state["diagnosis"], wrong, pick) if wrong else "None",
                 SUCCESSES="\n\n".join(fit([show_example(*p, with_evidence=False) for p in right], config["max_example_tokens"])) or "None",
                 REJECTED=show_rejections(state["rejections"], config["max_example_tokens"])), EDITS_SCHEMA)
        append_jsonl(self.dir / "edits.jsonl", [{"step": step, **reply}])
        return (reply["data"] or {}).get("edits", [])[:config["edits_per_step"]]
