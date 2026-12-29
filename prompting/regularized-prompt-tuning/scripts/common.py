"""Shared parts: config, prompt text, tasks and scoring."""
import hashlib
import importlib.util
import json
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent


def merge(base, extra):
    out = dict(base)
    for key, value in (extra or {}).items():
        out[key] = merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


def load_config(overrides=None):
    config = json.loads((SKILL / "config.json").read_text())
    if isinstance(overrides, (str, Path)):
        overrides = json.loads(Path(overrides).read_text())
    return merge(config, overrides)


def template(name):
    return (SKILL / "prompts" / f"{name}.md").read_text().strip()


def fill(text, **values):
    """Fill {{NAME}} slots in one pass, so slot-like text inside a value is left alone."""
    parts = text.split("{{")
    out = [parts[0]]
    for part in parts[1:]:
        name, closed, rest = part.partition("}}")
        out.append(str(values[name]) + rest if closed and name in values else "{{" + part)
    return "".join(out)


def digest(*parts):
    return hashlib.sha256("\x00".join(map(str, parts)).encode()).hexdigest()[:12]


MARKER = re.compile(r"^<!-- /?locked -->\n|<!-- /?locked -->", re.M)
LOCKED = re.compile(r"<!-- locked -->(.*?)<!-- /locked -->", re.S)


def locked(text):
    """The sections between <!-- locked --> and <!-- /locked -->. They can't be edited and cost nothing."""
    sections = LOCKED.findall(text)
    if len(MARKER.findall(text)) != 2 * len(sections) or any(MARKER.search(s) for s in sections):
        raise ValueError("a <!-- locked --> marker has no matching <!-- /locked --> marker")
    return [s.strip() for s in sections]


def clean(text):
    """The text a model sees, without the lock markers."""
    return MARKER.sub("", text).strip()


def priced(text):
    """The text that is measured and priced, without the locked sections."""
    return re.sub(r"\n{3,}", "\n\n", LOCKED.sub("", text)).strip() if locked(text) else text


def joined(prompt, view=clean):
    """Both prompts as one text."""
    return f"{view(prompt['system'])}\n\n{view(prompt['user'])}".strip()


def total_words(prompt):
    return len(joined(prompt).split())


def prompt_id(prompt):
    return digest(clean(prompt["system"]), clean(prompt["user"]))


def read_prompt(folder, name=""):
    """Read a pair of prompts, such as best-system.md and best-user.md for the name "best"."""
    prefix = f"{name}-" if name else ""
    return {part: (Path(folder) / f"{prefix}{part}.md").read_text().strip() for part in ("system", "user")}


def write_prompt(folder, name, prompt):
    """Write a pair of prompts ready to use, without lock markers."""
    for part, text in prompt.items():
        (Path(folder) / f"{name}-{part}.md").write_text(clean(text) + "\n")


def slots(text):
    return sorted(re.findall(r"\{\{.*?\}\}", text))


def skill_version():
    """Commit of the skill, plus a hash of its files, since there may be uncommitted changes."""
    files = sorted([*SKILL.glob("scripts/*.py"), *SKILL.glob("prompts/*.md"), SKILL / "config.json"])
    content = digest(*(f.read_text() for f in files))
    git = subprocess.run(["git", "-C", str(SKILL), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    return {"commit": git.stdout.strip() or None, "files": content}


def read_jsonl(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def append_jsonl(path, rows):
    with open(path, "a") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def exact_match(prediction, label):
    return float(str(prediction).strip().lower() == str(label).strip().lower())


def closeness(prediction, label, low, high):
    """1 for the right number, falling to 0 at the far end of the scale."""
    try:
        return max(0.0, 1 - abs(float(prediction) - float(label)) / (high - low))
    except (TypeError, ValueError):
        return 0.0


class Task:
    """A folder with system.md, user.md, task.json and train, validation and test .jsonl files.

    system.md and user.md are the starting prompts, and both are tuned. user.md needs {{INPUT}}
    where each example goes, and may use {{LABELS}} for the allowed labels. Text between
    <!-- locked --> and <!-- /locked --> is never edited or priced. Each example is
    {"id", "input", "label"}. task.json may hold "labels" (the allowed
    answers) and "scorer": "exact_match", {"closeness": [low, high]}, or the path of a
    Python file that defines score(prediction, label) and returns 0 to 1.
    """

    def __init__(self, folder):
        self.folder = Path(folder)
        spec = json.loads((self.folder / "task.json").read_text())
        self.labels = [str(x) for x in spec.get("labels") or []] or None
        self.prompt = read_prompt(self.folder)
        if slots(self.prompt["user"]).count("{{INPUT}}") != 1 or "{{INPUT}}" in self.prompt["system"]:
            raise SystemExit(f"{self.folder / 'user.md'} needs {{{{INPUT}}}} exactly once, and system.md can't have it.")
        for part, text in self.prompt.items():
            try:
                locked(text)
            except ValueError as error:
                raise SystemExit(f"{self.folder / part}.md: {error}")
        self.score = self._scorer(spec.get("scorer", "exact_match"))

    def _scorer(self, spec):
        if spec == "exact_match":
            return exact_match
        if isinstance(spec, dict) and "closeness" in spec:
            low, high = spec["closeness"]
            return lambda p, y: closeness(p, y, low, high)
        module_spec = importlib.util.spec_from_file_location("scorer", self.folder / spec)
        module = importlib.util.module_from_spec(module_spec)
        module_spec.loader.exec_module(module)
        return module.score

    def version(self, *splits):
        """Hash of the prompts, labels, scorer and the named splits, to notice changed files."""
        files = [f for f in sorted(self.folder.iterdir()) if f.suffix in (".md", ".json", ".py")]
        return digest(*(f.read_text() for f in [*files, *(self.folder / f"{s}.jsonl" for s in splits)]))

    def problem(self, prompt):
        """Why an edited pair of prompts can't be used, or None."""
        if not prompt["system"] or not prompt["user"]:
            return "one of the prompts was empty"
        if any(slots(prompt[part]) != slots(self.prompt[part]) for part in prompt):
            return "it changed the slots in double braces"
        try:
            if any(locked(prompt[part]) != locked(self.prompt[part]) for part in prompt):
                return "it changed a locked section"
        except ValueError as error:
            return str(error)
        return None

    def examples(self, split):
        return read_jsonl(self.folder / f"{split}.jsonl")


class Classifier:
    """Runs a prompt on examples and logs every call, one file per split."""

    def __init__(self, llm, task, run_dir):
        self.llm, self.task, self.run_dir = llm, task, Path(run_dir)
        answer = {"type": "string", "enum": task.labels} if task.labels else {"type": "string"}
        # The evidence comes first, so the label has to follow from it.
        self.schema = {
            "type": "object", "additionalProperties": False, "required": ["evidence", "label"],
            "properties": {"evidence": {"type": "string"}, "label": answer}}
        self.labels = "\n".join(f"- {x}" for x in task.labels or [])
        self.used = {}  # When each prompt was last run, to know if it is still cached.

    def _one(self, prompt, example):
        before, after = (fill(x, LABELS=self.labels) for x in clean(prompt["user"]).split("{{INPUT}}"))
        reply = self.llm.call("classifier", fill(clean(prompt["system"]), LABELS=self.labels),
                              example["input"] + after, self.schema, before)
        data = reply.pop("data") or {}
        prediction = data.get("label")
        return {"id": example["id"], "prompt": prompt_id(prompt), "label": example["label"],
                "prediction": prediction, "evidence": data.get("evidence"),
                "score": 0.0 if prediction is None else self.task.score(prediction, example["label"]), **reply}

    def run(self, prompt, examples, split):
        """Finished calls are logged even if one fails, then the failure is raised."""
        key = prompt_id(prompt)
        with ThreadPoolExecutor(self.llm.config["workers"]) as pool:
            futures = [pool.submit(self._one, prompt, e) for e in examples[:1]]
            if time.monotonic() - self.used.get(key, -1e9) > 240:  # The cache lasts 5 minutes.
                wait(futures)  # This call fills the cache, so the parallel calls can read it.
            futures += [pool.submit(self._one, prompt, e) for e in examples[1:]]
        self.used[key] = time.monotonic()
        done = [f for f in futures if f.exception() is None]
        append_jsonl(self.run_dir / f"calls-{split}.jsonl", [f.result() for f in done])
        return [f.result() for f in futures]


def cached_share(rows):
    """Share of the input tokens that were read from the cache."""
    return sum(r["tokens_cached"] for r in rows) / max(1, sum(r["tokens_in"] for r in rows))


def answers(row):
    """The answers to one example from every pass so far."""
    return row.get("answers") or [row["prediction"]]


def mean_score(rows):
    return sum(r["score"] for r in rows) / len(rows)


def points(score, penalties):
    """The parts of the cost. They add up to the total."""
    return {"wrong answers": 100 * (1 - score), **penalties}
