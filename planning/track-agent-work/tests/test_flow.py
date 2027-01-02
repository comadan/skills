"""The Flow view, and the names of the lines in Steps and Flow."""
import pytest


def test_rings_show_progress(show):
    page = show("many", "flow")
    counted = page.locator("[id='m-p-Do the main backend changes-1'] .ring")
    guessed = page.locator("[id='m-p-Do the main frontend changes-1'] .ring")
    assert counted.get_attribute("data-part") == "0.22"  # 13 of 60
    assert counted.get_attribute("stroke-dasharray") == ""
    assert guessed.get_attribute("stroke-dasharray") != ""
    assert page.locator(".ring").count() == 12
    # The ring is as long as the progress it shows.
    assert counted.evaluate("e => e.getTotalLength()") == pytest.approx(13 / 60 * 2 * 3.1416 * 9, abs=0.3)
    assert "Dashed ring: expected progress" in page.inner_text("#foot")
    assert "Dashed ring" not in show("small", "flow").inner_text("#foot")


@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_each_line_is_named_once(show, size):
    page = show("many", size=size)
    names = page.locator(".linename").all_text_contents()
    assert len(names) == len(set(names)) == 14
    page.click("#b-pflow")
    assert set(page.locator(".bn").all_text_contents()) == set(names)
    assert show("small", size=size).locator(".linename").count() == 0


@pytest.mark.parametrize("plan", ["mostly", "many"])
@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_line_names_cover_nothing(show, plan, size):
    page = show(plan, "flow", size)
    hits = page.evaluate("""() => {
      const box = e => e.getBoundingClientRect(), others = [...document.querySelectorAll(".map .st text, .map .st circle, .map .st .dia")];
      return [...document.querySelectorAll(".bn")].flatMap(n => others.filter(o => {
        const a = box(n), b = box(o);
        return a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 3 && b.top < a.bottom - 3;
      }).map(o => n.textContent + " / " + (o.textContent || o.tagName)));
    }""")
    assert hits == []


def test_edges_fade_only_where_the_chart_goes_on(show):
    page = show("mostly", "flow", "phone")
    left, right = page.locator(".edge.left"), page.locator(".edge.right")
    assert left.is_visible() and not right.is_visible()
    page.click("#b-pfit")
    page.wait_for_timeout(100)
    assert not left.is_visible() and not right.is_visible()
    page = show("mostly", "flow")
    assert page.locator(".edge:visible").count() == 0


@pytest.mark.parametrize("plan", ["mostly", "many", "forks"])
@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_lines_stay_clear_of_step_names(show, plan, size):
    page = show(plan, "flow", size)
    crossed = page.evaluate("""() => {
      const names = [...document.querySelectorAll(".map .st text")].filter(t => /\\w/.test(t.textContent)).map(t => [t.textContent, t.getBBox()]), found = new Set();
      for (const line of document.querySelectorAll(".map .v")) {
        for (let d = 0, all = line.getTotalLength(); d <= all; d += 2) {
          const { x, y } = line.getPointAtLength(d);
          for (const [name, b] of names) if (x > b.x - 2 && x < b.x + b.width + 2 && y > b.y && y < b.y + b.height) found.add(name);
        }
      }
      return [names.length > 5, [...found]];
    }""")
    assert crossed == [True, []]
