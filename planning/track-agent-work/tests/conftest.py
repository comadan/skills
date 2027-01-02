"""Opens the page in a real browser with made-up plans, so the checks see what a person sees.

    pip install pytest playwright
    python -m pytest planning/track-agent-work/tests

Uses Google Chrome if it's installed, and otherwise Playwright's own browser (playwright install chromium).
Add --pictures <folder> to save a picture of every view, to look at.
"""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from playwright.sync_api import Error, sync_playwright

PAGE = Path(os.environ.get("STATUS_PAGE", Path(__file__).resolve().parents[1] / "assets" / "page.html"))
SIZES = {"desktop": (1280, 800), "phone": (390, 844)}


def at(hours):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def step(name, status, after=(), hours=(2, 4), begin=None, end=None, **more):
    times = {k: at(v) for k, v in {"started": begin, "finished": end}.items() if v is not None}
    return {"name": name, "status": status, "agreed": True, "after": list(after), "hours": list(hours), **times, **more}


def small():
    """One straight line, with one question."""
    return {"title": "Local model tuning", "goal": "Find out which of the three groups writes the best prompt.", "details": "More.", "hours": [40, 48], "updated": at(-0.2), "steps": [
        step("Prepare the data", "done", begin=-20, end=-18),
        step("Tune the prompts", "running", ["Prepare the data"], (40, 50), -18, progress="312 of 750 rounds"),
        step("Compare the groups", "planned", ["Tune the prompts"], agreed=False, question="Should I include the runs that stopped early?"),
        step("Write the post", "planned", ["Compare the groups"]),
    ]}


def mostly():
    """Two branches after a decision, almost finished. The running step has no count."""
    return {"title": "Website relaunch", "goal": "A faster site.", "hours": [30, 40], "updated": at(-0.5), "branches": {"Website": "Lets people order without calling us."}, "steps": [
        step("Agree on the scope", "done", begin=-40, end=-39),
        step("Pick a design", "done", ["Agree on the scope"], begin=-39, end=-38, options=["Simple", "With photos"], chosen="With photos"),
        step("Build the page", "done", ["Pick a design"], begin=-38, end=-30, branch="Website"),
        step("Test the page", "done", ["Build the page"], begin=-30, end=-20, branch="Website"),
        step("Take the photos", "done", ["Pick a design"], begin=-38, end=-33, branch="Content"),
        step("Write the text", "done", ["Take the photos"], begin=-33, end=-26, branch="Content"),
        step("Switch the domain", "running", ["Test the page", "Write the text"], (2, 4), -1.5),
        step("Watch the first orders", "planned", ["Switch the domain"], (6, 8)),
    ]}


def many():
    """14 branches. Billing and Marketing are stuck, and Mobile, Security and Launch ops need approval."""
    names = ["Research", "Backend", "Frontend", "Mobile", "Billing", "Docs", "Support", "Security", "Analytics", "Marketing", "Legal", "Launch ops", "Partners", "Training"]
    steps = [step("Kick off", "done", begin=-30, end=-29)]
    for i, b in enumerate(names):
        begin, plan, work = -29 + i % 4, f"Plan {b.lower()} work", f"Do the main {b.lower()} changes"
        steps += [
            step(plan, "done", ["Kick off"], begin=begin, end=begin + 6, branch=b),
            step(work, "stuck" if i % 5 == 4 else "running", [plan], (24, 40 if i % 3 else 30), begin + 6, branch=b, **({"progress": f"{10 + i * 3} of 60 items"} if i % 2 else {})),
            step(f"Review {b.lower()}", "planned", [work], branch=b, agreed=i % 4 != 3),
        ]
    steps.append(step("Ship it all", "planned", [f"Review {b.lower()}" for b in names]))
    return {"title": "Company product launch", "goal": "Everything ready on the same day.", "hours": [60, 80], "updated": at(-5), "steps": steps}


def loop():
    """A loop in its second round, and a step that runs longer than expected."""
    return {"title": "Order form", "goal": "People can order.", "hours": [10, 20], "updated": at(-0.1), "steps": [
        step("Plan the form", "done", begin=-30, end=-28),
        step("Write the questions", "done", ["Plan the form"], begin=-28, end=-26),
        step("Draw the form", "done", ["Write the questions"], begin=-26, end=-24),
        step("Build the form", "done", ["Draw the form"], begin=-9, end=-8),
        step("Test the form", "running", ["Build the form"], (2, 4), -8, repeat={"from": "Build the form", "until": "5 of 5 people can order", "round": 2, "max": 3}),
        step("Publish", "planned", ["Test the form"]),
    ]}


def forks():
    """Lines without names that split and join, next to long step names, and a long step that's running."""
    return {"title": "Garden shed", "goal": "A dry place for the tools.", "hours": [60, 80], "updated": at(-0.1), "steps": [
        step("Measure the ground and the fence", "done", begin=-41, end=-40),
        step("Order the special-length timber", "done", ["Measure the ground and the fence"], begin=-40, end=-39),
        step("Borrow the neighbour's concrete mixer", "done", ["Measure the ground and the fence"], begin=-40, end=-39),
        step("Ask for building permission", "done", begin=-41, end=-40),
        step("Build 3 walls × 5 panels", "running", ["Order the special-length timber", "Ask for building permission", "Borrow the neighbour's concrete mixer"], (60, 70), -39, progress="461 of 750 screws"),
        step("Paint the outside twice", "planned", ["Build 3 walls × 5 panels"], (8, 11)),
        step("Put up the shelves", "planned", ["Paint the outside twice"], (1, 2)),
    ]}


PLANS = {"small": small, "mostly": mostly, "many": many, "loop": loop, "forks": forks}


def pytest_addoption(parser):
    parser.addoption("--pictures", help="save a picture of every view in this folder")


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="chrome")
        except Error:
            b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def show(browser):
    """show("small", "flow") opens that plan in that view. Any error on the page fails the test."""
    contexts, errors = [], []

    def open_page(plan, view="steps", size="desktop", theme="light"):
        width, height = SIZES[size]
        context = browser.new_context(viewport={"width": width, "height": height}, color_scheme=theme, has_touch=size == "phone", reduced_motion="reduce")
        contexts.append(context)
        page = context.new_page()
        saved = json.dumps({"p": PLANS[plan]() if isinstance(plan, str) else plan})

        def answer(route):
            path = route.request.url.removeprefix("http://plan.test/")
            if path == "":
                route.fulfill(content_type="text/html", body=PAGE.read_text())
            elif path == "plans.json":
                route.fulfill(content_type="application/json", body=saved)
            else:
                route.abort()

        page.route("**/*", answer)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and errors.append(m.text))
        page.goto("http://plan.test/")
        page.wait_for_selector("h1, .row")
        if view != "steps":
            page.click(f"#b-p{view}")
        page.wait_for_timeout(60)
        return page

    yield open_page
    for c in contexts:
        c.close()
    assert not errors
