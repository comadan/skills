"""What done, stuck and late look like, in every view."""
import pytest

# The contrast of two colors, from 1 (the same) to 21.
CONTRAST = """([a, b]) => {
  const light = c => {
    const x = document.createElement("canvas").getContext("2d");
    x.fillStyle = c; x.fillRect(0, 0, 1, 1);
    const [r, g, b] = [...x.getImageData(0, 0, 1, 1).data].map(v => (v /= 255) <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4);
    return .2126 * r + .7152 * g + .0722 * b;
  };
  const [p, q] = [light(a), light(b)].sort((m, n) => n - m);
  return (p + .05) / (q + .05);
}"""


def css(page, selector, name):
    return page.locator(selector).first.evaluate("(e, n) => getComputedStyle(e)[n]", name)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_done_has_the_same_color_in_every_view(show, theme):
    page = show("mostly", "timeline", theme=theme)
    bar, decision = css(page, "[id='t-p-Build the page-1']", "backgroundColor"), css(page, "[id='t-p-Pick a design-1']", "backgroundColor")
    page.click("#b-pflow")
    assert css(page, "[id='m-p-Build the page-1'] circle", "fill") == bar
    assert css(page, "[id='m-p-Pick a design-1'] .dia", "fill") == decision
    # Lines to finished steps are soft, and the line to the running step isn't.
    assert page.locator("[data-b=Website] .v.soft").count() == 2
    assert page.locator("[data-b=Website] .v:not(.soft)").count() == 1


@pytest.mark.parametrize("plan", ["small", "many"])
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_done_bars_are_visible_and_readable(show, plan, theme):
    page = show(plan, "timeline", theme=theme)
    for bar in page.locator(".gb.done").all():
        fill, text = bar.evaluate("e => [getComputedStyle(e).backgroundColor, getComputedStyle(e).color]")
        # Gray bars have no color to stand out with, so they need more contrast.
        if plan == "small":
            assert page.evaluate(CONTRAST, [fill, css(page, "body", "backgroundColor")]) > 1.5
        assert page.evaluate(CONTRAST, [fill, text]) >= 4.5


@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_stuck_is_not_a_question(show, size):
    page = show("many", "timeline", size)
    bar = page.locator("[id='t-p-Do the main billing changes-1']")
    solid = css(page, ".gb.hot", "backgroundColor")
    assert bar.evaluate("e => getComputedStyle(e).backgroundColor") != solid
    assert "stuck" in bar.inner_text().lower()
    assert page.locator(".gb.hot").count() == 3
    page.click("#b-pflow")
    assert page.locator("[id='m-p-Do the main billing changes-1'] text").all_text_contents()[-1] == "stuck"


def test_stuck_with_a_question_asks_it(show):
    from conftest import step
    page = show({"title": "T", "steps": [step("A", "stuck", begin=-1, question="Which one?"), step("B", "planned", ["A"])]}, "timeline")
    assert page.locator(".gb.hot").count() == 1
    assert page.locator(".gb.stuck").count() == 0


def test_the_note_about_stripes_fits_the_view(show):
    page = show("mostly")
    assert "Striped bar: expected progress" in page.inner_text("#foot")
    for view in ["timeline", "flow"]:
        page.click(f"#b-p{view}")
        assert "trip" not in page.inner_text("#foot")
    page = show("loop", "timeline")
    assert "Stripes: running longer than expected" in page.inner_text("#foot")


@pytest.mark.parametrize("plan", ["small", "mostly", "many", "loop"])
@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_bars_stay_inside_the_timeline(show, plan, size):
    page = show(plan, "timeline", size)
    past = page.evaluate("""() => [...document.querySelectorAll(".gb")].filter(b => b.getBoundingClientRect().right > b.parentNode.getBoundingClientRect().right + .5).map(b => b.id)""")
    assert past == []


@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_next_steps_show_their_hours(show, size):
    page = show("forks", "timeline", size)
    for name, hours in {"Paint the outside twice": "8–11 h", "Put up the shelves": "1–2 h"}.items():
        bar = f"t-p-{name}-1"
        shown = page.locator(f"[id='{bar}'], [data-bar='{bar}']").all_text_contents()
        assert hours in "".join(shown)
