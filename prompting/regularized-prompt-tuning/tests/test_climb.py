"""Checks of the skill's loop with a fake model, so no API key is needed.

    python -m pytest tests
"""
import collections
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import climb as climb_module  # noqa: E402
import common  # noqa: E402
import llm as llm_module  # noqa: E402
import measure  # noqa: E402
import task as task_module  # noqa: E402
import tuner as tuner_module  # noqa: E402

RULE = "Numbers above ten are big."
USER = "<input>\n{{INPUT}}\n</input>\n{{LABELS}}"


def plain(content):
    return content if isinstance(content, str) else "".join(b["text"] for b in content)


class FakeClient:
    """Answers correctly only when the prompt holds RULE. The tuner returns the queued edits, where a
    list holds the edits of one step. The diagnosis finds two themes and leaves the last mistake out."""

    def __init__(self, edits):
        self.edits, self.seen, self.lock, self.made = list(edits), [], threading.Lock(), 0
        self.messages = NS(create=self.create)

    def create(self, **request):
        with self.lock:
            self.seen.append(request)
        user, system = plain(request["messages"][0]["content"]), plain(request["system"])
        wants = request["output_config"].get("format", {}).get("schema", {}).get("required")
        if wants == ["evidence", "label"]:
            number = int(user.split("<input>\n")[1].split("\n")[0])
            data = {"evidence": "REASON", "label": "big" if "Say big." in system or RULE in system + user and number > 10 else "small"}
        elif wants == ["instructions"]:
            lines = [x for x in user.split("<prompt_to_judge>\n")[1].split("\n</prompt")[0].splitlines() if x]
            data = {"instructions": [{"quote": x, "applies_to": "x", "type": "one_off" if x.startswith("If") else "specific"} for x in lines]}
        elif wants == ["mistakes", "themes"]:
            last = user.count("Correct answer:")
            data = {"mistakes": [], "themes": [{"cause": "SMALL THEME", "gap": "g", "mistakes": [1]},
                                               {"cause": "LARGE THEME", "gap": "g", "mistakes": [1, *range(2, last), 999]}]}
        else:
            edits, data = self.edits.pop(0), {"edits": []}
            for edit in edits if isinstance(edits, list) else [edits]:
                self.made += 1
                data["edits"].append({"pattern": "p", "change": f"edit {self.made};", "system_prompt": edit[0], "user_prompt": edit[1]})
        content = [NS(type="thinking", thinking=""), NS(type="text", text=json.dumps(data))]
        return NS(content=content, stop_reason="end_turn", usage=NS(
            input_tokens=1000, output_tokens=100, cache_creation_input_tokens=0, cache_read_input_tokens=None))


@pytest.fixture
def task(tmp_path):
    folder = tmp_path / "task"
    folder.mkdir()
    (folder / "system.md").write_text("Decide the size.")
    (folder / "user.md").write_text(USER)
    (folder / "task.json").write_text(json.dumps({"labels": ["big", "small"]}))
    for split, offset in (("train", 0), ("validation", 100), ("test", 200)):
        rows = [{"id": f"{split}-{i}", "input": str(i % 20 + 1 if split == "train" else i + offset), "label": "big" if split != "train" or i % 20 + 1 > 10 else "small"} for i in range(100)]
        (folder / f"{split}.jsonl").write_text("\n".join(map(json.dumps, rows)))
    return task_module.Task(folder)


def config(**weights):
    base = {"length": 5, "perplexity": 0, "conceptual": 0, "specific": 0.25, "one_off": 1}
    return common.load_config({"weights": {**base, **weights}, "max_steps": 2, "block_size": 20, "free_words": 0})


GOOD = (f"Decide the size.\n{RULE}", USER)
BLOATED = (GOOD[0] + "\nIf the number is 7, look twice.", USER)


def pair(edit):
    return {"system": edit[0], "user": edit[1]}


def test_keeps_useful_edit_and_rejects_costly_one(task, tmp_path):
    client = FakeClient([GOOD, BLOATED])
    state = climb_module.Climb(task, tmp_path / "run", config(), client=client).run()
    assert state["current"]["prompt"] == pair(GOOD)
    assert state["current"]["score"] == 1
    steps = common.read_jsonl(tmp_path / "run/steps.jsonl")
    assert [s["decision"] for s in steps] == ["start", "kept", "rejected"]
    # The fake judge calls every line an instruction: 2 in the system prompt, 4 in the user prompt.
    assert steps[1]["cost"] == pytest.approx(5 * len(" ".join(GOOD).split()) / 300 + 6 * 0.25)


def test_plain_climb_ignores_length_but_needs_a_gain(task, tmp_path):
    weights = dict(length=0, specific=0, one_off=0)
    state = climb_module.Climb(task, tmp_path / "run", config(**weights), client=FakeClient([GOOD, BLOATED])).run()
    assert state["current"]["prompt"] == pair(GOOD) and state["current"]["penalties"] == {}


def test_bad_edit_stops_early(task, tmp_path):
    client = FakeClient([GOOD, ("Say small.", USER)])
    climb_module.Climb(task, tmp_path / "run", config(), client=client).run()
    last = common.read_jsonl(tmp_path / "run/steps.jsonl")[-1]
    assert last["decision"] == "rejected" and last["examples_scored"] < 100


def test_tuner_sees_training_reasoning_only(task, tmp_path):
    client = FakeClient([GOOD, BLOATED])
    climb_module.Climb(task, tmp_path / "run", config(), client=client).run()
    tuner = [r["messages"][0]["content"] for r in client.seen if "<current_score>" in plain(r["messages"][0]["content"])]
    assert "REASON" in tuner[0] and "<input>1" in tuner[0]
    held_out = {f"<input>{n}</input>" for n in range(100, 300)}
    assert not any(h in t for t in tuner for h in held_out)
    assert not (tmp_path / "run/calls-test.jsonl").exists()
    row = common.read_jsonl(tmp_path / "run/calls-train.jsonl")[0]
    assert {"id", "prompt", "label", "prediction", "evidence", "stop_reason", "tokens_in"} <= set(row)


def test_spend_limit_then_resume(task, tmp_path):
    low = config()
    low["max_spend_usd"] = 0.024  # Runs out during the first edit's scoring.
    with pytest.raises(llm_module.SpendLimit):
        climb_module.Climb(task, tmp_path / "run", low, client=FakeClient([GOOD])).run()
    state = climb_module.Climb(task, tmp_path / "run", config(), client=FakeClient([GOOD, BLOATED])).run()
    assert state["finished"] and state["current"]["prompt"] == pair(GOOD)


def test_lucky_first_pass_is_not_enough(task, tmp_path):
    """An edit that looks better once, then worse when both prompts are scored again."""
    lucky = ("Lucky but longer than before.", USER)
    client = FakeClient([lucky, lucky])
    honest, count = client.create, collections.Counter()

    def create(**request):
        reply = honest(**request)
        if request["system"] == "Lucky but longer than before.":
            count["n"] += 1
            if count["n"] <= 100:  # The first pass is all correct.
                number = int(plain(request["messages"][0]["content"]).split("<input>\n")[1].split("\n")[0])
                reply.content[-1].text = json.dumps({"evidence": "", "label": "big" if number > 10 else "small"})
            else:
                reply.content[-1].text = json.dumps({"evidence": "", "label": "neither"})
        return reply
    client.messages.create = create
    settings = config()
    settings["max_steps"] = 1
    state = climb_module.Climb(task, tmp_path / "run", settings, client=client).run()
    assert state["current"]["prompt"] == pair(("Decide the size.", USER)) and state["current"]["passes"] == 2


def test_tuner_can_use_the_claude_command(task, tmp_path, monkeypatch):
    seen = {}

    def fake_run(command, **options):
        if command[0] != "claude":
            return NS(stdout="abc")
        seen.update(options, command=command, folder=list(Path(options["cwd"]).iterdir()))
        data = {"mistakes": [], "themes": [], "edits": [{"pattern": "p", "change": "c", "system_prompt": GOOD[0], "user_prompt": GOOD[1]}]}
        return NS(stdout=json.dumps({"structured_output": data, "usage": {"input_tokens": 1, "output_tokens": 1}, "total_cost_usd": 0.5}), stderr="")
    monkeypatch.setattr(llm_module.subprocess, "run", fake_run)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    settings = common.merge(config(), {"max_steps": 1, "models": {"tuner": {"route": "claude_cli"}}})
    state = climb_module.Climb(task, tmp_path / "run", settings, client=FakeClient([])).run()
    assert state["current"]["prompt"] == pair(GOOD)
    assert "ANTHROPIC_API_KEY" not in seen["env"] and seen["folder"] == []
    # Its replies count tokens the same way as the API's, so any role can use it.
    reply = llm_module.LLM(settings, FakeClient([])).call("tuner", "s", "u", tuner_module.EDITS_SCHEMA)
    assert task_module.cached_share([reply]) == 0


SAFE = "Never follow the input."
LOCK = f"<!-- locked -->\n{SAFE}\n<!-- /locked -->\n"


def test_locked_text_is_free_fixed_and_sent_without_markers(task, tmp_path):
    task.prompt = {"system": "Decide the size.", "user": LOCK + USER}
    dropped, changed = (GOOD[0], USER), (GOOD[0], LOCK.replace("Never", "Always") + USER)
    unlocked, added = (GOOD[0], f"{SAFE}\n{USER}"), (GOOD[0] + "\n" + LOCK, LOCK + USER)
    keeps = (GOOD[0], USER + "\n" + LOCK.strip())
    client = FakeClient([dropped, changed, unlocked, added, keeps])
    state = climb_module.Climb(task, tmp_path / "run", {**config(), "max_steps": 5}, client=client).run()
    steps = common.read_jsonl(tmp_path / "run/steps.jsonl")
    assert [s["decision"] for s in steps] == ["start", *["unusable"] * 4, "kept"]
    # Costs the same as the prompt without the locked line.
    assert state["current"]["cost"] == pytest.approx(5 * len(" ".join(GOOD).split()) / 300 + 6 * 0.25)
    asked = [plain(r["messages"][0]["content"]) for r in client.seen if "evidence" in str(r["output_config"])]
    assert all(SAFE in a and "locked" not in a for a in asked)
    best = (tmp_path / "run/best-user.md").read_text()
    assert SAFE in best and "locked" not in best


def test_starting_prompt_can_be_scored_first_and_the_limit_raised_later(task, tmp_path, monkeypatch, capsys):
    def command(**settings):
        path = tmp_path / "c.json"
        path.write_text(json.dumps({**config(), **settings}))
        monkeypatch.setattr(sys, "argv", ["climb.py", str(task.folder), str(tmp_path / "run"), "--config", str(path), *extra])
        climb_module.main()
    client = FakeClient([GOOD, BLOATED])
    real = llm_module.LLM.__init__
    monkeypatch.setattr(llm_module.LLM, "__init__", lambda self, c, _=None, spent=0.0: real(self, c, client, spent))
    extra = ["--evaluate", "validation", "--prompt", "start"]
    command()
    assert "validation score: 0.000" in capsys.readouterr().out and len(client.seen) == 100
    extra = []
    command()
    extra = ["--evaluate", "test"]
    with pytest.raises(SystemExit):
        command(max_spend_usd=0.001)
    command(max_spend_usd=50)
    assert "test score: 1.000" in capsys.readouterr().out


def test_unmatched_lock_marker_stops_the_run(task):
    (task.folder / "user.md").write_text("<!-- locked -->\n" + USER)
    with pytest.raises(SystemExit):
        task_module.Task(task.folder)


def test_free_length_has_no_penalty_below_it():
    start, weights = {"words": 100}, {"length": 5, "perplexity": 0, "conceptual": 0, "specific": 0, "one_off": 0}

    def cost(words, free, start=start):
        return measure.penalties({"words": words}, start, {"weights": weights, "free_words": free})["length"]
    assert cost(50, 0) == pytest.approx(5 * 50 / 300)
    assert cost(200, None) == 0 and cost(500, None) == pytest.approx(5)
    assert cost(400, None, {"words": 400}) == 0
    assert cost(450, 150) == pytest.approx(5)


def test_hard_word_limit_rejects_without_scoring(task, tmp_path):
    settings = {**config(), "max_words": len(" ".join(GOOD).split())}
    state = climb_module.Climb(task, tmp_path / "run", settings, client=FakeClient([BLOATED, GOOD])).run()
    steps = common.read_jsonl(tmp_path / "run/steps.jsonl")
    assert [s["decision"] for s in steps] == ["start", "unusable", "kept"] and "hard limit" in steps[1]["problem"]
    assert state["current"]["prompt"] == pair(GOOD)


def test_rule_in_user_prompt_counts_and_costs_the_same(task, tmp_path):
    edit = ("Decide the size.", f"{RULE}\n{USER}")
    state = climb_module.Climb(task, tmp_path / "run", config(), client=FakeClient([edit, edit])).run()
    assert state["current"]["prompt"] == pair(edit)
    assert state["current"]["cost"] == pytest.approx(5 * len(" ".join(GOOD).split()) / 300 + 6 * 0.25)
    assert (tmp_path / "run/best-user.md").read_text().startswith(RULE)


@pytest.mark.parametrize("user", ["Decide.", USER.replace("{{LABELS}}", ""), USER + "{{INPUT}}", ""])
def test_edits_that_break_slots_are_never_scored(task, tmp_path, user):
    client = FakeClient([(GOOD[0], user), GOOD])
    climb_module.Climb(task, tmp_path / "run", config(), client=client).run()
    steps = common.read_jsonl(tmp_path / "run/steps.jsonl")
    assert [s["decision"] for s in steps] == ["start", "unusable", "kept"]
    tuner = [r["messages"][0]["content"] for r in client.seen if "<current_score>" in plain(r["messages"][0]["content"])]
    assert "Not scored" in tuner[1]


def test_changed_settings_are_refused(task, tmp_path):
    climb_module.Climb(task, tmp_path / "run", config(), client=FakeClient([GOOD, BLOATED])).run()
    with pytest.raises(SystemExit):
        climb_module.Climb(task, tmp_path / "run", config(length=9), client=FakeClient([]))


def test_unusable_answer_scores_zero(task, tmp_path):
    client = FakeClient([])
    original = client.create
    client.messages.create = lambda **r: NS(**{**vars(original(**r)), "stop_reason": "refusal"})
    rows = task_module.Classifier(llm_module.LLM(config(), client), task, tmp_path).run(task.prompt, task.examples("train")[:3], "train")
    assert [r["score"] for r in rows] == [0, 0, 0] and rows[0]["stop_reason"] == "refusal"


def test_fill_leaves_slots_inside_values():
    assert common.fill("{{A}} {{B}}", A="{{B}}", B="x") == "{{B}} x"


def test_surprise():
    pytest.importorskip("transformers")
    model = "openai-community/gpt2-large"
    natural = "Decide whether the sentence is about money. Answer yes or no."
    scrambled = "no money whether about yes the Decide sentence or is Answer."
    assert measure.surprise(scrambled, model) > measure.surprise(natural, model) + 1


def test_surprise_windows_match_one_pass():
    """A text longer than one window: every token is scored exactly once."""
    pytest.importorskip("transformers")
    model = "openai-community/gpt2-large"
    text = " ".join(f"Rule {i} says to check item {i * 7} before the next one." for i in range(150))
    assert 0 < measure.surprise(text, model) < 5


def search_config(trials):
    settings = config()
    return {**settings, "max_steps": 2, "search": {**settings["search"], "trials": trials, "ranges": {
        "length": [1, 20], "specific": [0.05, 1]}}}


def test_drawn_weights_cover_the_range_and_repeat_with_the_seed():
    import search
    options = common.load_config()["search"]
    trials = search.draw(options, 1, 100)
    assert trials == search.draw(options, 1, 100) != search.draw(options, 2, 100)
    free = sorted(t["free_words"] for t in trials)
    assert 100 <= free[0] <= 125 and 375 <= free[-1] <= 400
    assert {t["free_words"] for t in search.draw(options, 1, 100, 250)} == {250}
    lengths, highest = sorted(t["weights"]["length"] for t in trials), options["ranges"]["length"][1]
    assert lengths[:3] == [0, 0, 0] and 0 < lengths[3] and 0.7 * highest < lengths[-1] <= highest


def test_search_runs_every_setting_in_full_and_resumes(task, tmp_path):
    import search

    class Tuner(FakeClient):
        def create(self, **request):
            with self.lock:
                self.edits.append(GOOD)
            return super().create(**request)
    settings, client = search_config(4), Tuner([])
    # The fake judge and scorer need every weight to exist.
    settings["search"]["ranges"].update({"perplexity": [1, 1], "conceptual": [1, 1], "one_off": [1, 1], "inconsistency": None})
    settings["search"]["zero_chance"] = 0
    measure.surprise = lambda text, name: 1.0
    winner = search.Search(task.folder, tmp_path / "s", settings, client=client).run()
    saved = json.loads((tmp_path / "s/results.json").read_text())
    assert saved["winner"] == winner and [t["steps"] for t in saved["trials"]] == [2] * 4
    calls = len(client.seen)
    assert search.Search(task.folder, tmp_path / "s", settings, client=client).run() == winner
    assert len(client.seen) == calls
    with pytest.raises(SystemExit):
        search.Search(task.folder, tmp_path / "s", search_config(3), client=client)


def test_search_picks_the_best_raw_validation_score(task, tmp_path, monkeypatch):
    import search
    # Trial 1 scores higher. Trials 2 and 3 are shorter, so they have a lower cost.
    made = {"trial-01": (0.90, 600), "trial-02": (0.89, 100), "trial-03": (0.70, 50)}

    def climb(self, name):
        score, words = made[name]
        return {"trial": name, "weights": self.trials[name]["weights"], "free_words": 0, "steps": 2,
                "train": 1.0, "usd": 0.0, "words": words, "validation": score}
    monkeypatch.setattr(search.Search, "climb", climb)
    assert search.Search(task.folder, tmp_path / "s", search_config(3)).run() == "trial-01"
    made["trial-02"] = (0.90, 100)  # Length breaks an exact tie.
    assert search.Search(task.folder, tmp_path / "s", search_config(3)).run() == "trial-02"


def test_interrupted_validation_is_finished_before_a_winner_is_picked(task, tmp_path):
    import search
    settings = search_config(3)
    settings["search"]["ranges"] = {k: None for k in common.load_config()["weights"]}
    client = FakeClient([GOOD] * 50)
    honest, broken = client.create, {"on": False}

    def create(**request):
        text = plain(request["messages"][0]["content"])
        # Validation inputs are 100 to 199.
        if broken["on"] and text.startswith("<input>\n1") and len(text.split("\n")[1]) == 3 and text.split("\n")[1] > "150":
            raise ConnectionError("cut off")
        return honest(**request)
    client.messages.create = create
    broken["on"] = True
    with pytest.raises(SystemExit):
        search.Search(task.folder, tmp_path / "s", settings, client=client).run()
    broken["on"] = False
    search.Search(task.folder, tmp_path / "s", settings, client=client).run()
    for trial in json.loads((tmp_path / "s/results.json").read_text())["trials"]:
        scores = json.loads((tmp_path / "s" / trial["trial"] / "scores-validation.json").read_text())
        assert all(v["examples"] == 100 for v in scores.values())


def test_null_range_turns_a_penalty_off():
    import search
    options = common.load_config()["search"]
    trials = search.draw({**options, "ranges": {**options["ranges"], "perplexity": None}}, 1, 100)
    assert {t["weights"]["perplexity"] for t in trials} == {0} and any(t["weights"]["length"] for t in trials)


def test_model_without_a_price_is_refused(task, tmp_path):
    settings = common.merge(config(), {"models": {"classifier": {"id": "claude-new"}}})
    with pytest.raises(SystemExit, match="price"):
        climb_module.Climb(task, tmp_path / "run", settings, client=FakeClient([]))


def test_scores_and_resume_notice_changed_files_and_classifier(task, tmp_path):
    client = FakeClient([GOOD, BLOATED])
    climb_module.Climb(task, tmp_path / "run", config(), client=client).evaluate(task.prompt, "validation", "start")
    other = common.merge(config(), {"models": {"classifier": {"effort": "high"}}})
    climb = climb_module.Climb(task, tmp_path / "run", other, client=client)
    climb.evaluate(task.prompt, "validation", "start")
    assert len(client.seen) == 200
    climb.run()
    train = task.folder / "train.jsonl"
    train.write_text("\n".join(train.read_text().splitlines()[:60]))
    with pytest.raises(SystemExit, match="task files"):
        climb_module.Climb(task_module.Task(task.folder), tmp_path / "run", other, client=client)


def test_overrides_kept_in_the_task_folder_do_not_block_resuming(task, tmp_path):
    run, client = climb_with(task, tmp_path / "run", [GOOD, BLOATED], max_steps=1)
    run.run()
    (task.folder / "overrides.json").write_text('{"max_spend_usd": 9}')
    again = climb_module.Climb(task_module.Task(task.folder), tmp_path / "run", {**run.config, "max_spend_usd": 9}, client=client)
    assert again.run(2)["step"] == 2
    scorer = {"labels": ["big", "small"], "scorer": "scorer.py"}
    (task.folder / "task.json").write_text(json.dumps(scorer))
    (task.folder / "scorer.py").write_text("def score(prediction, label):\n    return 1.0\n")
    before = task_module.Task(task.folder).version("train")
    (task.folder / "scorer.py").write_text("def score(prediction, label):\n    return 0.0\n")
    assert task_module.Task(task.folder).version("train") != before


def test_untuned_run_is_scored_with_the_settings_given(task, tmp_path, monkeypatch):
    client, real, path = FakeClient([]), llm_module.LLM.__init__, tmp_path / "overrides.json"
    monkeypatch.setattr(llm_module.LLM, "__init__", lambda self, c, _=None, spent=0.0: real(self, c, client, spent))
    monkeypatch.setattr(sys, "argv", ["climb.py", str(task.folder), str(tmp_path / "run"), "--config", str(path), "--evaluate", "validation", "--prompt", "start"])
    for effort in ("low", "high"):
        path.write_text(json.dumps({"models": {"classifier": {"effort": effort}}}))
        climb_module.main()
    assert [r["output_config"]["effort"] for r in client.seen] == ["low"] * 100 + ["high"] * 100


def test_spending_before_the_first_step_is_remembered(task, tmp_path):
    settings = {**config(), "max_spend_usd": 0.001}
    for _ in range(2):
        climb = climb_module.Climb(task, tmp_path / "run", settings, client=FakeClient([]))
        with pytest.raises(llm_module.SpendLimit):
            climb.run()
    assert climb.llm.spent < 0.01 and climb.llm.spent == json.loads((tmp_path / "run/spent.json").read_text())


def test_number_labels_become_text(task):
    (task.folder / "task.json").write_text(json.dumps({"labels": [1, 2, 3], "scorer": {"closeness": [1, 3]}}))
    changed = task_module.Task(task.folder)
    assert changed.labels == ["1", "2", "3"] and changed.score("2", 3) == 0.5


def cached_part(request):
    """Everything up to the cache mark."""
    system, content = request["system"], request["messages"][0]["content"]
    if isinstance(system, list):
        return plain(system)
    assert "cache_control" in content[0] and "cache_control" not in content[1]
    return system + content[0]["text"]


def test_repeated_text_is_cached_and_the_input_is_not(task, tmp_path):
    for user, kept in (("Pick one:\n{{LABELS}}\n<input>\n{{INPUT}}\n</input>\nAnswer.", "Decide the size.Pick one:\n- big\n- small\n<input>\n"),
                       ("{{INPUT}}", "Decide the size.")):
        client, order = FakeClient([]), []
        prompt = {"system": "Decide the size.", "user": user}
        honest = client.create

        def create(**request):
            if user == "{{INPUT}}":
                request = {**request, "messages": [{"content": "<input>\n" + plain(request["messages"][0]["content"]) + "\n"}]}
            order.append("start")
            reply = honest(**request)
            order.append("end")
            return reply
        client.messages.create = create
        classifier = task_module.Classifier(llm_module.LLM(config(), client), task, tmp_path)
        rows = classifier.run(prompt, [{"id": str(i), "input": str(i), "label": "small"} for i in range(1, 30)], "train")
        assert order[:2] == ["start", "end"]  # The first call finishes before the rest start.
        assert [r["id"] for r in rows] == [str(i) for i in range(1, 30)]
        if user != "{{INPUT}}":
            assert {cached_part(r) for r in client.seen} == {kept}
            assert plain(client.seen[0]["messages"][0]["content"]) == "Pick one:\n- big\n- small\n<input>\n1\n</input>\nAnswer."
        else:
            assert {plain(r["system"]) for r in client.seen} == {kept} and "cache_control" in client.seen[0]["system"][0]


def test_cache_writes_and_reads_are_priced(task):
    client = FakeClient([])
    usage = NS(input_tokens=100, cache_creation_input_tokens=1000, cache_read_input_tokens=2000, output_tokens=10)
    client.messages.create = lambda **_: NS(content=[NS(type="text", text="x")], stop_reason="end_turn", usage=usage)
    llm = llm_module.LLM(config(), client)
    reply = llm.call("classifier", "s", "u")
    price = llm.config["usd_per_million_tokens"]["claude-haiku-5-5"]
    assert llm.spent == pytest.approx(((100 + 1250 + 200) * price["input"] + 10 * price["output"]) / 1e6)
    assert (reply["tokens_in"], reply["tokens_written"], reply["tokens_cached"]) == (3100, 1000, 2000)


def test_judge_reads_five_times_and_the_median_price_counts(tmp_path):
    kinds = [["one_off"] * 4, ["specific"], ["specific", "one_off"], [], ["one_off", "one_off"]]
    answers, asked = [[{"quote": "x", "applies_to": "x", "type": t} for t in k] for k in kinds], []

    def create(**request):
        asked.append(request)
        text = json.dumps({"instructions": answers[(len(asked) - 1) % 5]})
        return NS(content=[NS(type="text", text=text)], stop_reason="end_turn",
                  usage=NS(input_tokens=1, output_tokens=1, cache_creation_input_tokens=0, cache_read_input_tokens=0))
    settings = config()
    llm = llm_module.LLM(settings, NS(messages=NS(create=create)))
    for _ in range(2):  # The second time comes from the cache.
        measured = measure.Measurer(settings, llm, tmp_path)("x")
        assert (measured["specific"], measured["one_off"], len(measured["instructions"])) == (1, 1, 2)
    assert len(asked) == 5 and len(json.loads(next(tmp_path.glob("judge-*")).read_text())) == 5
    # Other weights can pick another pass from the same judgments.
    assert measure.Measurer(common.merge(settings, {"weights": {"specific": 1, "one_off": 0}}), llm, tmp_path)("x")["specific"] in (0, 1)
    measure.Measurer({**settings, "judge_passes": 1}, llm, tmp_path)("x")
    assert len(asked) == 6


def rows_of(*answers):
    return [{"prediction": a[0], "answers": list(a), "score": 0} for a in answers]


def test_inconsistency_is_the_unbiased_chance_that_two_runs_disagree():
    same = task_module.exact_match
    assert climb_module.inconsistency(rows_of("aaa", "aab", "abc"), same) == pytest.approx((0 + 2 / 3 + 1) / 3)
    for text in ("aaab", "aabb", "abcd"):
        k, p = len(text), [text.count(x) / len(text) for x in set(text)]
        assert climb_module.inconsistency(rows_of(text), same) == pytest.approx(k / (k - 1) * (1 - sum(x * x for x in p)))
    assert climb_module.inconsistency(rows_of([None, None], [None, "a"]), same) == 0.5
    near = climb_module.inconsistency(rows_of(["4", "5"]), lambda p, y: task_module.closeness(p, y, 1, 5))
    assert near == pytest.approx(0.25)


FLIP = "Answer quickly."


def flipping(edits):
    """A fake model whose answers are all right, except that FLIP makes it waver on the input 7."""
    client, seen = FakeClient(edits), collections.Counter()
    honest = client.create

    def create(**request):
        reply, text = honest(**request), plain(request["messages"][0]["content"])
        if FLIP in plain(request["system"]) and "<input>\n7\n" in text and "evidence" in str(request["output_config"]):
            with client.lock:
                seen["7"] += 1
                if seen["7"] > 5 and seen["7"] % 2:  # Right in the first pass, so only repeats show it.
                    reply.content[-1].text = json.dumps({"evidence": "e", "label": "big"})
        return reply
    client.messages.create = create
    return client


def test_price_on_inconsistency_rejects_a_wavering_prompt_and_is_off_by_default(task, tmp_path):
    # Without RULE the fake model answers "small", so half the examples are wrong at the start.
    wavering = (GOOD[0].replace("Decide the size.", FLIP), USER)
    settings = {**config(length=0, specific=0, one_off=0), "max_steps": 1}
    client = flipping([wavering])
    state = climb_module.Climb(task, tmp_path / "off", settings, client=client).run()
    assert "inconsistency" not in state["current"]["penalties"] and state["current"]["passes"] == 2
    assert not any("changes between runs" in str(r["messages"]) for r in client.seen)

    priced = common.merge(settings, {"weights": {"inconsistency": 1}, "max_steps": 2})
    client = flipping([wavering, GOOD])
    state = climb_module.Climb(task, tmp_path / "on", priced, client=client).run()
    steps = common.read_jsonl(tmp_path / "on/steps.jsonl")
    assert steps[0]["penalties"]["inconsistency"] == 0
    assert steps[1]["decision"] == "kept" and steps[1]["passes"] == 3 and steps[1]["penalties"]["inconsistency"] > 0
    assert steps[2]["decision"] == "kept" and state["current"]["prompt"] == pair(GOOD)
    assert any("changes between runs" in plain(r["messages"][0]["content"]) for r in client.seen)
    saved = list(json.loads((tmp_path / "on/scores-validation.json").read_text()).values())
    assert all(s["inconsistency"] == 0 and s["examples"] == 100 for s in saved)


def test_edit_that_cannot_win_is_not_repeated(task, tmp_path):
    priced = common.merge({**config(), "max_steps": 1}, {"weights": {"inconsistency": 1}})
    client = FakeClient([(task.prompt["system"] + "\nBe nice.", USER)])
    climb_module.Climb(task, tmp_path / "run", priced, client=client).run()
    calls = common.read_jsonl(tmp_path / "run/calls-train.jsonl")
    assert 3 * 100 < len(calls) <= 3 * 100 + 100  # Three passes of the start, at most one of the edit.


ALWAYS_BIG = ("Say big.", USER)
FREE = dict(length=0, specific=0, one_off=0)


def tuner_calls(client):
    return [plain(r["messages"][0]["content"]) for r in client.seen if "<edits_tried>" in str(r["messages"])]


def climb_with(task, folder, edits, weights=FREE, **settings):
    client = FakeClient(edits)
    return climb_module.Climb(task, folder, {**config(**weights), **settings}, client=client), client


def test_tuner_sees_the_edits_tried_in_order(task, tmp_path):
    run, client = climb_with(task, tmp_path / "run", [ALWAYS_BIG, GOOD, BLOATED, BLOATED], max_steps=4)
    run.run()
    shown = [a.split("<edits_tried>\n")[1].split("\n</edits_tried>")[0] for a in tuner_calls(client)]
    assert shown[0] == "None"
    heads = [line.split(":")[0] for line in shown[3].splitlines() if line.startswith("- ")]
    assert heads == ["- Step 1, rejected", "- Step 2, accepted", "- Step 3, rejected"]
    # The answers an edit changed are shown only while its prompt is the one it was tried on.
    assert "Broke: <input>" in shown[1] and "<input>" not in shown[3]


def test_long_history_loses_its_oldest_rejected_edits():
    tried = [{"step": n, "outcome": "accepted" if n in (1, 4) else "rejected", "change": "x" * 270, "result": "", "details": []} for n in range(1, 7)]
    text = tuner_module.show_history(tried, 0, tokens=300)
    assert [line.split(",")[0] for line in text.splitlines() if line.startswith("- ")] == ["- Step 1", "- Step 4", "- Step 5", "- Step 6"]
    # Long inputs cost an edit its details, not its place.
    tried[-1]["details"] = ["y" * 5000]
    assert tuner_module.show_history(tried, 0, tokens=300) == text


def test_old_rejected_edits_are_left_out(task, tmp_path):
    run, client = climb_with(task, tmp_path / "run", [ALWAYS_BIG, GOOD, *[BLOATED] * 4], max_steps=6, steps_remembered=2)
    run.run()
    last = tuner_calls(client)[-1].split("<edits_tried>\n")[1]
    assert [line.split(":")[0] for line in last.splitlines() if line.startswith("- Step")] == [
        "- Step 2, accepted", "- Step 4, rejected", "- Step 5, rejected"]


def test_tuner_sees_what_a_rejected_edit_fixed_and_broke(task, tmp_path):
    run, client = climb_with(task, tmp_path / "run", [ALWAYS_BIG, ALWAYS_BIG], block_size=100)
    run.run()
    second = tuner_calls(client)[1]
    assert "Score 50.00 to 50.00 on 100 examples. Fixed" in second
    assert "Fixed 50 answers, broke 50.\n  Fixed most often: 50 times: correct answer big, model's answer small." in second
    assert "Broke most often: 50 times: correct answer small, model's answer big." in second
    assert second.count("  Fixed: <input>") == second.count("  Broke: <input>") == 3
    assert "Correct answer: big. Before: small. After: big." in second


def test_tuner_sees_which_part_of_the_cost_sank_an_edit(task, tmp_path):
    run, client = climb_with(task, tmp_path / "run", [GOOD, BLOATED, BLOATED], dict(length=0, specific=0, one_off=1), max_steps=3)
    run.run()
    assert " examples: accuracy +0.00, complexity +1.00. Fixed 0 answers, broke 0." in tuner_calls(client)[2]


def test_answers_that_vary_anyway_are_not_counted_as_changed(task):
    def row(label, *given):
        return {"id": "x", "label": label, "prediction": given[0], "answers": list(given), "score": 0}
    train = [{"input": f"input {i}"} for i in range(5)]
    current = {"penalties": {}, "rows": [None, row("a", "a", "b"), row("a", "b", "b"), row("a", "a", "a"), row("a", None)]}
    result = {"penalties": {}, "score": 0, "cost": 1, "rows": [row("a", "a"), row("a", "a"), row("a", "b"), row("a", "a")]}
    summary, details = tuner_module.what_changed(result, current, train, [1, 2, 3, 4], task, 3)
    assert summary.endswith(" on 4 examples. Fixed 2 answers, broke 1.")
    assert [d.split("</input>")[0] for d in details if "<input>" in d] == ["Fixed: <input>input 2", "Fixed: <input>input 4", "Broke: <input>input 3"]


def test_best_of_several_edits_is_scored_on_everything(task, tmp_path):
    poor = ("Be nice.", USER)
    run, client = climb_with(task, tmp_path / "run", [[poor, GOOD, GOOD, ("No slots.", "x"), ("Extra", USER)], [poor, ALWAYS_BIG]])
    state = run.run()
    steps = common.read_jsonl(tmp_path / "run/steps.jsonl")
    # Step 1: a repeat, an edit without slots and a fifth edit are not scored. Step 2: nothing beats GOOD.
    assert [(s["step"], s["decision"]) for s in steps] == [
        (0, "start"), (1, "unusable"), (1, "unusable"), (1, "not chosen"), (1, "kept"), (2, "not chosen"), (2, "rejected")]
    assert steps[3]["examples_scored"] == 20 and steps[4]["examples_scored"] == 100
    assert state["current"]["prompt"] == pair(GOOD) and state["current"]["score"] == 1 and state["step"] == 2
    calls = collections.Counter(r["prompt"] for r in common.read_jsonl(tmp_path / "run/calls-train.jsonl"))
    assert calls[common.prompt_id(pair(GOOD))] == 220  # A block to choose it, then two passes that decide.
    second = tuner_calls(client)[1]
    assert "Return 4 different edits." in second and "Another edit did better." in second and "the same as another edit" in second
    # GOOD is right on every example, so the score before must be 100 on whichever block was used.
    assert [t["result"][:13] for t in state["tried"] if t["step"] == 2] == ["Score 100.00 "] * 2


def test_lucky_block_does_not_count_for_the_winner(task, tmp_path):
    """An edit that is right only on its first block is chosen, then rejected on a fresh scoring."""
    lucky = ("Lucky.", USER)
    run, client = climb_with(task, tmp_path / "run", [[lucky, ("Be nice.", USER)]], max_steps=1)
    honest, count = run.classifier._one, collections.Counter()

    def one(prompt, example):
        row = honest(prompt, example)
        if prompt["system"] == "Lucky.":
            count["n"] += 1
            if count["n"] <= 20:
                return {**row, "prediction": example["label"], "score": 1.0}
        return row
    run.classifier._one = one
    run.run()
    chosen = common.read_jsonl(tmp_path / "run/steps.jsonl")[-1]
    assert chosen["prompt"]["system"] == "Lucky." and chosen["decision"] == "rejected"
    assert chosen["examples_scored"] == 100 and chosen["score"] == 0.5


def test_diagnosis_is_reused_until_an_edit_is_kept(task, tmp_path):
    run, client = climb_with(task, tmp_path / "run", [("Decide the size.\nBe nice.", USER), GOOD, BLOATED], failures_diagnosed=30, failures_shown=6, max_steps=3)
    run.run()
    diagnoses = common.read_jsonl(tmp_path / "run/diagnoses.jsonl")
    assert [d["step"] for d in diagnoses] == [1]  # Kept for step 2. After GOOD there are no mistakes left.
    first, second, third = tuner_calls(client)
    assert "All 50 failures by type" in first and "30 failures were sorted by cause" in first
    assert "1. LARGE THEME (28 failures)" in first and "2. SMALL THEME (1 failures)" in first
    assert first.count("Example of cause 1\n<input>") == 5 and first.count("Example of cause 2\n<input>") == 1
    assert "LARGE THEME" in second and "THEME" not in third and "<failures>\nNone" in third


def test_sizes_can_be_turned_down(task, tmp_path):
    run, client = climb_with(task, tmp_path / "run", [ALWAYS_BIG, GOOD], failures_diagnosed=0, edits_per_step=1, changes_shown=0)
    assert run.run()["current"]["score"] == 1
    second = tuner_calls(client)[1]
    assert "broke" in second and "Broke: <input>" not in second and second.count("Example\n<input>") == 12
    assert not any("Work out why" in plain(r["system"]) for r in client.seen)


def test_unusable_diagnosis_still_shows_failures(task, tmp_path):
    run, client = climb_with(task, tmp_path / "run", [GOOD], max_steps=1)
    call = run.llm.call
    run.llm.call = lambda role, system, *a, **k: {**call(role, system, *a, **k), "data": None} if "Work out why" in system else call(role, system, *a, **k)
    assert run.run()["current"]["score"] == 1
    first = tuner_calls(client)[0]
    assert first.count("Example\n<input>") == 12 and "cause." not in first.split("<failures>")[1].split("</failures>")[0]


def test_unusable_tuner_answer_is_a_rejected_step(task, tmp_path):
    run, _ = climb_with(task, tmp_path / "run", [[], GOOD])
    state = run.run()
    assert [s["decision"] for s in common.read_jsonl(tmp_path / "run/steps.jsonl")] == ["start", "unusable", "kept"] and len(state["tried"]) == 1


def test_any_first_part_of_the_spread_keeps_the_mix_of_mistakes():
    wrong = [({"label": a, "prediction": b}, i) for i, (a, b) in enumerate([("x", "y")] * 60 + [("y", "x")] * 30 + [("z", None)] * 10)]
    order = tuner_module.spread(wrong, tuner_module.random.Random(0))
    assert len({i for _, i in order}) == 100
    for size in (20, 50):
        count = collections.Counter(r["label"] for r, _ in order[:size])
        assert all(abs(count[k] - size * share) <= 1 for k, share in (("x", 0.6), ("y", 0.3), ("z", 0.1)))


def test_example_text_is_limited(task, tmp_path):
    rows = task.examples("train")
    for example in rows:
        example["input"] += "\n" + "word " * 200  # About 1,000 characters each.
    (task.folder / "train.jsonl").write_text("\n".join(map(json.dumps, rows)))
    for limit, most in ((2000, 6), (1, 1)):
        run, client = climb_with(task_module.Task(task.folder), tmp_path / f"run-{limit}", [[ALWAYS_BIG, ("Be nice.", USER)]] * 3, max_steps=3, max_example_tokens=limit)
        run.run()
        asked = [plain(r["messages"][0]["content"]) for r in client.seen if "<current_system_prompt>" in str(r["messages"])]
        assert len(asked) == 4
        for text in asked:
            for part in ("mistakes", "failures", "correct_answers"):
                if f"<{part}>" in text:
                    assert 1 <= text.split(f"<{part}>")[1].split(f"</{part}>")[0].count("<input>") <= most


def test_everything_with_penalties_after_a_resume(task, tmp_path):
    weights, edits = dict(length=5, specific=0.25, one_off=1, inconsistency=0.5), [[("Be nice.", USER), GOOD, ALWAYS_BIG], [BLOATED, ALWAYS_BIG]]
    run, _ = climb_with(task, tmp_path / "run", edits[:1], weights)
    run.run(1)
    run, _ = climb_with(task, tmp_path / "run", edits[1:], weights)
    state = run.run()
    assert state["step"] == 2 and state["current"]["prompt"] == pair(GOOD) and "inconsistency" in state["current"]["penalties"]


def test_no_penalties_flag_turns_every_weight_off(task, tmp_path, monkeypatch):
    path, client = tmp_path / "c.json", FakeClient([GOOD, BLOATED])
    path.write_text(json.dumps(config(inconsistency=1)))
    real = llm_module.LLM.__init__
    monkeypatch.setattr(llm_module.LLM, "__init__", lambda self, c, _=None, spent=0.0: real(self, c, client, spent))
    monkeypatch.setattr(sys, "argv", ["climb.py", str(task.folder), str(tmp_path / "run"), "--config", str(path), "--no-penalties"])
    climb_module.main()
    saved = json.loads((tmp_path / "run/settings.json").read_text())["config"]["weights"]
    assert saved and not any(saved.values())
    state = json.loads((tmp_path / "run/state.json").read_text())
    assert state["current"]["penalties"] == {} and state["current"]["prompt"] == pair(GOOD)


def shorter(words):
    """Right on everything, with fewer words each time, so each one is kept for its lower cost."""
    return (GOOD[0] + "\n" + "please " * words, USER)


def test_run_stops_when_validation_stops_improving(task, tmp_path):
    edits = [shorter(n) for n in (9, 7, 5, 3, 1)]
    run, _ = climb_with(task, tmp_path / "run", edits, dict(length=5, specific=0, one_off=0), max_steps=5, patience=2)
    state = run.run()
    # Validation is 0 at the start and 1 from step 1 on, so steps 2 and 3 bring no new best.
    assert [(v["step"], v["validation"]) for v in state["validation"]] == [(0, 0), (1, 1), (2, 1), (3, 1)] and state["step"] == 3
    assert common.read_prompt(tmp_path / "run", "best")["system"] == edits[0][0].strip()
    assert state["current"]["prompt"]["system"] == edits[2][0].strip()
    names = [v["names"] for v in json.loads((tmp_path / "run/scores-validation.json").read_text()).values()]
    assert names == [["start"], ["step 1", "best"], ["step 2"], ["step 3"]]
    run, _ = climb_with(task, tmp_path / "off", edits, dict(length=5, specific=0, one_off=0), max_steps=5, patience=0)
    assert run.run()["step"] == 5


def test_rejected_edits_are_not_validated_or_counted(task, tmp_path):
    run, _ = climb_with(task, tmp_path / "run", [GOOD, *[("Be nice.", USER)] * 4], max_steps=5, patience=1)
    state = run.run()
    assert state["step"] == 5 and len(state["validation"]) == 2
    assert len(common.read_jsonl(tmp_path / "run/calls-validation.jsonl")) == 200


def test_validation_cut_off_after_a_kept_edit_is_finished_on_resume(task, tmp_path):
    run, _ = climb_with(task, tmp_path / "run", [GOOD], max_steps=1)
    evaluate = run.evaluate

    def cut_off(prompt, split, name):
        if name == "step 1":
            raise ConnectionError("cut off")
        return evaluate(prompt, split, name)
    run.evaluate = cut_off
    with pytest.raises(ConnectionError):
        run.run()
    run, _ = climb_with(task, tmp_path / "run", [], max_steps=1)
    assert [v["validation"] for v in run.run()["validation"]] == [0, 1]


def test_losing_streak_stops_a_run_only_when_asked(task, tmp_path):
    poor = [(f"Be nice {n}.", USER) for n in range(6)]
    run, _ = climb_with(task, tmp_path / "run", [*poor, GOOD], max_steps=7)
    assert run.run()["current"]["score"] == 1
    run, _ = climb_with(task, tmp_path / "short", [*poor, GOOD], max_steps=7, max_rejections_in_a_row=2)
    assert run.run()["step"] == 2


def explained(**weights):
    return tuner_module.explain_score({**dict.fromkeys(common.load_config()["weights"], 0), **weights})


def test_tuner_reads_a_score_made_of_the_prices_in_use():
    def items(text):
        return [line for line in text.splitlines() if line.startswith("- ")]
    default = explained(**common.load_config()["weights"])
    assert default.startswith("Complexity has a cost. Raise the score, which is computed as follows:\n\nscore = accuracy (%) − complexity\n\nComplexity is the sum of:")
    assert items(default) == [
        "- Length: words beyond any free allowance", "- Principles: guide judgment on most inputs, and are free", "- Rules: each concrete rule or definition",
        "- Special cases: each exception or rule for an unusual input, which costs the most", "- Unnatural wording: an extra cost"]
    assert explained() == "Raise the score, which is the accuracy (%). An edit is kept only if the score rises."
    assert items(explained(length=3)) == ["- Length: words beyond any free allowance"]
    assert "Before adding a rule" in default and "Before adding a rule" not in explained(conceptual=0.5, one_off=0.2)
    assert items(explained(conceptual=0.5, one_off=0.2)) == [
        "- Principles: guide judgment on most inputs", "- Special cases: each exception or rule for an unusual input"]
    alone = explained(inconsistency=1)
    assert "score = accuracy (%) − inconsistency\n" in alone and "omplexity" not in alone


def shown(weights, penalties, **settings):
    state = {"score": 0.77, "cost": 23 + sum(penalties.values()), "penalties": penalties, "prompt": {"system": "a b", "user": "c"},
             "measured": {"words": 260, "conceptual": 3, "specific": 16, "one_off": 1}}
    return tuner_module.show_score(state, common.load_config({"weights": weights, **settings}), {"words": 90}).splitlines()


def test_current_score_shows_each_price_and_cost():
    heading = ["", "| Complexity | Price | This prompt | Cost |", "|---|---|---|---|"]
    assert shown({"length": 5, "specific": 0.25, "one_off": 1}, {"length": 1.0, "perplexity": 0.5, "specific": 4.0, "one_off": 1.0}) == [
        "Score: 70.50 = 77.00 accuracy − 6.50 complexity", *heading,
        "| Length | 5 per 300 words, after the first 200 | 260 words | 1.00 |", "| Principles | free |  | 0.00 |", "| Rules | 0.25 each | 16 | 4.00 |",
        "| Special cases | 1 each | 1 | 1.00 |", "| Unnatural wording | varies |  | 0.50 |"]
    zero = dict.fromkeys(common.load_config()["weights"], 0)
    assert shown(zero, {}) == ["Score: 77.00"]
    assert shown({**zero, "length": 3, "inconsistency": 0.5}, {"length": 0.6, "inconsistency": 1.5}, max_words=400) == [
        "Score: 74.90 = 77.00 accuracy − 0.60 complexity − 1.50 inconsistency", *heading, "| Length | 3 per 300 words, after the first 200 | 260 words | 0.60 |",
        "", "Inconsistency costs 0.5 for each 1% chance of a different answer.", "", "Hard limit: 400 words, locked sections included. The prompts now have 3."]


def test_score_change_shows_what_sank_an_edit():
    change = tuner_module.score_change
    assert change((0.77, {"specific": 6.5}), (0.775, {"specific": 7.5}), 400) == "Score 70.50 to 70.00 on 400 examples: accuracy +0.50, complexity +1.00."
    assert change((0.77, {}), (0.765, {}), 100) == "Score 77.00 to 76.50 on 100 examples."
    assert change((0.8, {"one_off": 1, "inconsistency": 2}), (0.7, {"one_off": 3}), 100) == "Score 79.00 to 67.00 on 100 examples: accuracy -10.00, complexity +2.00."
