"""The list of steps and the lines above it."""
import pytest

NAMES = """() => [...document.querySelectorAll(".row .name")].map(e => e.textContent)"""


@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_running_steps_are_on_the_first_screen(show, size):
    page = show("many", size=size)
    assert page.evaluate(NAMES)[:2] == ["15 finished steps", "Do the main research changes"]
    assert page.evaluate("document.querySelector('.row.running').getBoundingClientRect().bottom < innerHeight")


def test_finished_steps_open_and_close(show):
    page = show("mostly")
    assert page.evaluate(NAMES) == ["6 finished steps", "Switch the domain", "Watch the first orders"]
    page.click("text=6 finished steps")
    assert len(page.evaluate(NAMES)) == 8
    page.click("text=Hide 6 finished steps")
    assert len(page.evaluate(NAMES)) == 3
    page.click("text=Expand all")
    assert len(page.evaluate(NAMES)) == 8
    page.click("text=Collapse all")
    assert len(page.evaluate(NAMES)) == 3


def test_the_circle_of_the_folded_row_opens_it_too(show):
    page = show("mostly")
    page.locator("svg [data-s]").first.click()
    assert len(page.evaluate(NAMES)) == 8


def test_selected_finished_steps_stay_in_the_list(show):
    page = show("mostly", "flow")
    page.locator("g[data-b=Website] .hit").first.dispatch_event("click")
    page.click("#b-psteps")
    names = page.evaluate(NAMES)
    assert {"Build the page", "Test the page", "4 finished steps"} <= set(names)


def test_a_few_finished_steps_and_running_loops_stay(show):
    assert "Prepare the data" in show("small").evaluate(NAMES)
    names = show("loop").evaluate(NAMES)
    assert names == ["3 finished steps", "Build the form", "Test the form", "Publish"]


def test_progress_matches_the_steps(show):
    page = show("many")
    bar = page.locator(".total")
    assert bar.get_attribute("aria-label") == "15 of 44 steps done, 12 running, 2 stuck"
    done, running, stuck, whole = page.evaluate("[...document.querySelectorAll('.total i'), document.querySelector('.total')].map(e => e.getBoundingClientRect().width)")
    assert done / whole == pytest.approx(15 / 44, abs=0.01)
    assert stuck / whole == pytest.approx(2 / 44, abs=0.01)
    assert running / whole == pytest.approx(12 / 44, abs=0.01)
    assert page.inner_text(".sum.last").startswith("15 done, 12 running, 15 to go, 2 stuck · 30 hours so far, first estimate 60–80 hours")


def test_the_top_is_short_on_a_phone(show):
    page = show("small", size="phone")
    # The first step is on the top half of the screen.
    assert page.evaluate("document.querySelector('.row').getBoundingClientRect().top < innerHeight / 2")
    assert page.evaluate("(e => e.offsetHeight < 1.5 * parseFloat(getComputedStyle(e).lineHeight))(document.querySelector('.sum.last'))")


@pytest.mark.parametrize("size", ["desktop", "phone"])
@pytest.mark.parametrize("view", ["steps", "timeline", "flow"])
def test_the_question_leads_to_its_step(show, view, size):
    page = show("small", view, size)
    assert page.locator(".ask button").count() == 1
    assert page.locator(".sum .link").count() == 0
    assert page.inner_text(".needs") == "Action needed (1)"
    for _ in range(2):
        page.click(".ask button")
        page.wait_for_timeout(50)
        assert page.locator(".more", has_text="Should I include").is_visible()
        focused = page.evaluate("(r => [document.activeElement.id, r.top >= 0 && r.bottom <= innerHeight])(document.activeElement.getBoundingClientRect())")
        assert "Compare the groups" in focused[0] and focused[1]


@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_a_finished_plan_is_one_line(show, size):
    from conftest import step
    page = show({"title": "Order form", "steps": [step("Plan it", "done", begin=-3, end=-2), step("Build it", "done", ["Plan it"], begin=-2, end=-1)]}, size=size)
    name, time, row = (page.locator(s).bounding_box() for s in [".row .name", ".row .time", ".row"])
    assert abs(name["y"] - time["y"]) < 5
    assert row["x"] + row["width"] - time["x"] - time["width"] == pytest.approx(8, abs=1)
