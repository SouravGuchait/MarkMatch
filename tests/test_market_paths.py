"""Local market dumps stay out of git."""

from scripts.check_no_market_dumps import is_blocked, main


def test_raw_and_snapshots_are_blocked() -> None:
    assert is_blocked("data/market/raw/massive_fx_daily.csv")
    assert is_blocked("data/market/snapshots/massive_fx_manifest.json")
    assert main(["check", "data/market/raw/massive_fx_daily.csv"]) == 1


def test_fixtures_and_generated_output_are_allowed() -> None:
    assert not is_blocked("data/out/breaks.csv")
    assert not is_blocked("data/market/fixtures/fx_reference_fixture.csv")
    assert not is_blocked("data/market/raw_backup/bars.csv")
    assert main(["check", "data/out/breaks.csv"]) == 0
