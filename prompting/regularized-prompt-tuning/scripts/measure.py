"""Measure a prompt: words, perplexity and instruction counts.

    python measure.py system.md [user.md] [--config overrides.json] [--no-judge] [--no-perplexity]

Several files are measured together, as one prompt. Text between <!-- locked --> and
<!-- /locked --> is left out.
"""
import argparse
import json
import math
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from common import digest, fill, load_config, priced, template
from llm import LLM

TYPES = ("conceptual", "specific", "one_off")
OPENING = "The following text is a set of instructions.\n\n"
JUDGE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["instructions"],
    "properties": {"instructions": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["quote", "applies_to", "type"],
        "properties": {"quote": {"type": "string"}, "applies_to": {"type": "string"},
                       "type": {"type": "string", "enum": list(TYPES)}}}}}}

_models, _model_lock = {}, threading.Lock()


def surprise(text, model_name):
    """Average surprise per token (log perplexity) after a fixed opening, in overlapping windows."""
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    if model_name not in _models:
        device = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
        _models[model_name] = (AutoTokenizer.from_pretrained(model_name),
                               AutoModelForCausalLM.from_pretrained(model_name).to(device).eval(), device)
    tokenizer, model, device = _models[model_name]
    opening = tokenizer(OPENING)["input_ids"]
    ids = opening + tokenizer(text, verbose=False)["input_ids"]
    size = getattr(model.config, "max_position_embeddings", 1024)
    total, scored = 0.0, len(opening)
    while scored < len(ids):
        # Each window after the first keeps half a window of context.
        start = 0 if scored == len(opening) else scored - size // 2
        window = torch.tensor([ids[start:start + size]], device=device)
        with torch.no_grad():
            logp = torch.log_softmax(model(window).logits[0, :-1].float(), -1)
        losses = -logp.gather(1, window[0, 1:, None])[:, 0]
        total += losses[scored - start - 1:].sum().item()
        scored = start + window.shape[1]
    return total / max(1, len(ids) - len(opening))


def judge(llm, prompt):
    reply = llm.call("judge", template("judge-system"), fill(template("judge-user"), PROMPT=prompt), JUDGE_SCHEMA)
    if reply["data"] is None:
        raise RuntimeError(f"The judge gave no usable answer (stop reason: {reply['stop_reason']})")
    items = reply["data"]["instructions"]

    def plain(text):
        return " ".join(text.lower().replace("…", " ").replace("...", " ").split())
    return {"items": items, "unmatched_quotes": sum(plain(i["quote"]) not in plain(prompt) for i in items)}


def judge_repeatedly(llm, prompt, passes):
    with ThreadPoolExecutor(passes) as pool:
        return list(pool.map(lambda _: judge(llm, prompt), range(passes)))


def count(judged):
    return {t: sum(i["type"] == t for i in judged["items"]) for t in TYPES}


def median_pass(passes, weights):
    """The pass with the middle price. Using one whole pass keeps the price and its list of
    instructions in agreement."""
    def price(judged):
        return sum(weights[t] * n for t, n in count(judged).items()), len(judged["items"])
    return sorted(passes, key=price)[(len(passes) - 1) // 2]


class Measurer:
    """Measures prompts, skipping any part whose weight is zero unless asked for everything."""

    def __init__(self, config, llm=None, cache_dir=None, everything=False):
        self.config, self.llm, self.everything = config, llm, everything
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.judge_version = digest(template("judge-system"), template("judge-user"),
                                    json.dumps(config["models"]["judge"], sort_keys=True))

    def _cached(self, kind, version, prompt, compute):
        if not self.cache_dir:
            return compute()
        path = self.cache_dir / f"{kind}-{digest(version, prompt)}.json"
        if not path.exists():
            value = compute()
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(value, ensure_ascii=False))
        return json.loads(path.read_text())

    def _surprise(self, prompt, name):
        with _model_lock:  # Runs may share the model across threads.
            return surprise(prompt, name)

    def __call__(self, prompt):
        weights, out = self.config["weights"], {"words": len(prompt.split()), "characters": len(prompt)}
        if self.everything or weights["perplexity"]:
            name = self.config["perplexity_model"]
            out["surprise"] = self._cached("surprise", name + OPENING, prompt, lambda: self._surprise(prompt, name))
        if self.everything or any(weights[t] for t in TYPES):
            passes = self.config["judge_passes"]
            judged = median_pass(self._cached("judge", f"{self.judge_version} {passes} passes", prompt,
                                              lambda: judge_repeatedly(self.llm, prompt, passes)), weights)
            out.update(count(judged))
            out["unmatched_quotes"] = judged["unmatched_quotes"]
            out["instructions"] = judged["items"]
        return out


def free_words(config, start):
    """Words that cost nothing. By default 200, or the starting length if that is longer."""
    return max(200, start["words"]) if config["free_words"] is None else config["free_words"]


def penalties(measured, start, config):
    """Penalties in accuracy points. `start` is the measurement of the starting prompt."""
    weights, out = config["weights"], {}
    if weights["length"]:
        out["length"] = weights["length"] * max(0, measured["words"] - free_words(config, start)) / 300
    if weights["perplexity"]:
        out["perplexity"] = weights["perplexity"] * max(0.0, measured["surprise"] - start["surprise"])
    for kind in TYPES:
        if weights[kind]:
            out[kind] = weights[kind] * measured[kind]
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("prompts", nargs="+")
    parser.add_argument("--config")
    parser.add_argument("--no-judge", action="store_true")
    parser.add_argument("--no-perplexity", action="store_true")
    args = parser.parse_args()
    config = load_config(args.config)
    if args.no_judge:
        config["weights"].update({t: 0 for t in TYPES})
    if args.no_perplexity:
        config["weights"]["perplexity"] = 0
    llm = None if args.no_judge else LLM(config)
    measured = Measurer(config, llm, everything=not (args.no_judge or args.no_perplexity))(
        "\n\n".join(priced(Path(p).read_text().strip()) for p in args.prompts))
    items = measured.pop("instructions", [])
    if "surprise" in measured:
        measured["perplexity"] = round(math.exp(measured["surprise"]), 1)
    print(json.dumps(measured, indent=2))
    for item in items:
        print(f"{item['type']:<11} {item['quote']}")


if __name__ == "__main__":
    main()
