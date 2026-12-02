"""Canary on fixtures: structure checks pass on real pages, fail on a redesign, and treat closed halls as ok."""

from pathlib import Path

import pytest

from scraper.navigator import OfflineSource
from scraper.run import FIXTURE_DATE

FIX = Path(__file__).parent / "fixtures"


class FixtureSite(OfflineSource):
    """OfflineSource plus the landing page, shaped like LiveSource for scraper.canary.check."""

    base = "https://example.invalid/"

    def __init__(self, fixtures, landing="pickmenu_landing.html"):
        super().__init__(fixtures)
        outer = self
        self.http = type("H", (), {"request": lambda self, m, u: (outer.fix / landing).read_text(encoding="utf-8")})()


def test_canary_ok_on_fixtures():
    from scraper.canary import check
    notes = check(FixtureSite(FIX), FIXTURE_DATE, ["04", "03", "05", "13"])
    assert any("report 42 rows" in n for n in notes)


def test_canary_detects_redesign(tmp_path):
    from scraper.canary import check
    from scraper.parsers import StructureError
    (tmp_path / "pickmenu_landing.html").write_text("<html><body>New site!</body></html>")
    with pytest.raises(StructureError):
        check(FixtureSite(tmp_path), FIXTURE_DATE, ["04"])


def test_canary_closed_halls_are_not_a_failure(tmp_path):
    from scraper.canary import check
    for f in ("pickmenu_landing.html", "pickmenu_nodata.html"):
        (tmp_path / f).write_bytes((FIX / f).read_bytes())
    notes = check(FixtureSite(tmp_path), FIXTURE_DATE, ["04", "03"])
    assert "closed" in notes[-1]
