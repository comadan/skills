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
KINDS = {"length": "Length", "conceptual": "Principles", "specific": "Rules", "one_off": "Special cases", "perplexity": "Unnatural wording"}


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


def shown_kinds(weights):
    """The parts of the complexity that have a price. Principles also show as free, next to priced rules."""
    return [k for k in KINDS if weights[k] or k == "conceptual" and (weights["specific"] or weights["one_off"])]


def explain_score(weights):
    """What the score is made of. Without prices, it is the accuracy alone."""
    inconsistency, kinds = weights.get("inconsistency"), shown_kinds(weights)
    if not kinds and not inconsistency:
        return "Raise the score, which is the accuracy (%). An edit is kept only if the score rises."
    meaning = {"length": "words beyond any free allowance",
               "conceptual": "guide judgment on most inputs" + ("" if weights["conceptual"] else ", and are free"),
               "specific": "each concrete rule or definition",
               "one_off": "each exception or rule for an unusual input" + (
                   ", which costs the most" if weights["one_off"] > max(weights["specific"], weights["conceptual"]) else ""),
               "perplexity": "an extra cost"}
    formula = " − ".join(["score = accuracy (%)"] + ["complexity"] * bool(kinds) + ["inconsistency"] * bool(inconsistency))
    parts = [("Complexity has a cost. " if kinds else "") + "Raise the score, which is computed as follows:", formula]
    if kinds:
        parts.append("Complexity is the sum of:\n\n" + "\n".join(f"- {KINDS[k]}: {meaning[k]}" for k in kinds))
    if inconsistency:
        parts.append("Inconsistency is the price of the chance that two runs on the same input give different answers.")
    parts.append("The current score lists the prices. An edit is kept only if the score rises.")
    if kinds and not weights["conceptual"]:
        parts[-1] += " Before adding a rule, ask what the prompt has failed to explain, and explain that instead."
    return "\n\n".join(parts)


def score_terms(accuracy, penalties):
    """The parts of the score: accuracy, and complexity and inconsistency if they have a price."""
    terms, complexity = {"accuracy": 100 * accuracy}, [penalties[k] for k in KINDS if k in penalties]
    if complexity:
        terms["complexity"] = sum(complexity)
    if "inconsistency" in penalties:
        terms["inconsistency"] = penalties["inconsistency"]
    return terms


def show_score(current, config, start):
    """The current score, and a table of what the complexity costs."""
    weights, penalties, measured = config["weights"], current["penalties"], current["measured"]
    terms, kinds = score_terms(current["score"], penalties), shown_kinds(weights)
    lines = [f"Score: {100 - current['cost']:.2f}" + (" = " + " − ".join(f"{v:.2f} {k}" for k, v in terms.items()) if len(terms) > 1 else "")]
    if kinds:
        lines += ["", "| Complexity | Price | This prompt | Cost |", "|---|---|---|---|"]
    for kind in kinds:
        if kind == "length":
            price, amount = f"{weights[kind]:g} per 300 words, after the first {free_words(config, start)}", f"{measured['words']} words"
        elif kind == "perplexity":
            price, amount = "varies", ""
        else:
            price, amount = (f"{weights[kind]:g} each", measured[kind]) if weights[kind] else ("free", "")
        lines.append(f"| {KINDS[kind]} | {price} | {amount} | {penalties.get(kind, 0):.2f} |")
    if weights.get("inconsistency"):
        lines += ["", f"Inconsistency costs {weights['inconsistency']:g} for each 1% chance of a different answer."]
    if config["max_words"]:
        lines += ["", f"Hard limit: {config['max_words']} words, locked sections included. The prompts now have {total_words(current['prompt'])}."]
    return "\n".join(lines)


def score_change(before, after, examples):
    """How an edit moved the score. Both are (accuracy as a share, penalties). An edit scored only once
    has no inconsistency yet, so only the parts that both have are compared."""
    old, new = score_terms(*before), score_terms(*after)
    shared = [k for k in old if k in new]
    was, now = (2 * terms["accuracy"] - sum(terms[k] for k in shared) for terms in (old, new))
    moves = ", ".join(f"{k} {new[k] - old[k]:+.2f}" for k in shared)
    return f"Score {was:.2f} to {now:.2f} on {examples} examples" + (f": {moves}." if len(shared) > 1 else ".")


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
    """What an edit did on the examples it was scored on: a one-line result, then details, which are the
    most common types of answers it fixed and broke, and up to `size` examples of each.

    Where a prompt ran several times, an answer counts only if every run is better (or worse) than
    every run of the other prompt. That leaves out answers which vary anyway.
    """
    def span(row):
        scores = [0.0 if a is None else task.score(a, row["label"]) for a in answers(row)]
        return min(scores), max(scores)
    old_rows = [current["rows"][i] for i in indexes]
    changed = {"Fixed": [], "Broke": []}
    for i, new, old in zip(indexes, result["rows"], old_rows):
        (new_low, new_high), (old_low, old_high) = span(new), span(old)
        if new_low > old_high or new_high < old_low:
            kind, wrong = ("Fixed", old) if new_low > old_high else ("Broke", new)
            changed[kind].append(((new["label"], wrong["prediction"]),
                                  f"{kind}: <input>{train[i]['input']}</input> Correct answer: {new['label']}. "
                                  f"Before: {old['prediction'] or 'none'}. After: {new['prediction'] or 'none'}."))
    moved = score_change((mean_score(old_rows), current["penalties"]), (result["score"], result["penalties"]), len(indexes))
    details = []
    for kind, items in changed.items():
        if items and task.labels:
            details.append(f"{kind} most often: {'; '.join(count_types([t for t, _ in items], 2))}.")
        details += [text for _, text in items[:size]]
    return f"{moved} Fixed {len(changed['Fixed'])} answers, broke {len(changed['Broke'])}.", details


def show_history(tried, tokens):
    """Every edit tried, in order. If they don't all fit, the oldest details go first, then the oldest rejected edits."""
    texts, left = [], 3 * tokens
    for edit in reversed(tried):
        text, details = f"- Step {edit['step']}, {edit['outcome']}: {edit['change']}\n  {edit['result']}", "".join(f"\n  {d}" for d in edit["details"])
        if len(text + details) <= left:
            text += details
        left -= len(text)
        if left >= 0 or edit["outcome"] == "accepted":
            texts.append(text)
    return "\n".join(reversed(texts)) or "None"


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
            "tuner", fill(template("tuner-system"), COUNT=config["edits_per_step"], SCORE=explain_score(config["weights"]),
                          ADVICE=f"\n## Advice\n\n{config['advice']}" if config["advice"] else "").strip(),
            fill(template("tuner-user"), COUNT=config["edits_per_step"], SYSTEM=current["prompt"]["system"], USER=current["prompt"]["user"],
                 SCORE=show_score(current, config, state["start"]),
                 FAILURES=self.show_failures(state["diagnosis"], wrong, pick) if wrong else "None",
                 SUCCESSES="\n\n".join(fit([show_example(*p, with_evidence=False) for p in right], config["max_example_tokens"])) or "None",
                 TRIED=show_history(state["tried"], config["max_example_tokens"])), EDITS_SCHEMA)
        append_jsonl(self.dir / "edits.jsonl", [{"step": step, **reply}])
        return (reply["data"] or {}).get("edits", [])[:config["edits_per_step"]]
