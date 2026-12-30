"""Shared parts: config, prompt text, files and answer schemas."""
import hashlib
import json
import re
import subprocess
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


def fields(**properties):
    """An answer schema: an object with these fields, all required, in this order."""
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


def list_of(items):
    return {"type": "array", "items": items}
