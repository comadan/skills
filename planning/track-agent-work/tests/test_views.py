"""Every plan draws in every view, size and theme."""
from pathlib import Path

import pytest
from conftest import PLANS, SIZES


@pytest.mark.parametrize("plan", PLANS)
@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_every_view(show, request, plan, size, theme):
    page, folder = show(plan, size=size, theme=theme), request.config.getoption("--pictures")
    for view, chart in {"steps": ".steps", "timeline": ".gantt", "flow": ".map"}.items():
        page.click(f"#b-p{view}")
        page.mouse.move(0, 0)
        page.wait_for_selector(chart)
        assert page.locator("text=couldn’t be drawn").count() == 0
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{view} is wider than the screen"
        if folder:
            page.screenshot(path=Path(folder) / f"{plan}-{view}-{size}-{theme}.png", full_page=True)
