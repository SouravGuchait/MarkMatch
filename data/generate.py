"""Generate the deterministic synthetic trades, statements, fixings and truth set."""

from __future__ import annotations

import argparse
import csv
import hashlib
import random
import tempfile
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from app.core.config import Settings
from app.core.policy_parameters import POLICY_PARAMETERS_PATH, load_policy_parameters
from app.domain.detection import assign_break_ids, detect
from app.schema.detection_models import DetectedBreak, InternalLine, StatementLine
from app.schema.market_data import SnapshotManifest
from app.schema.policy_parameters import PolicyParameters
from app.schema.synthetic_data_model import Anchor, PlantContext, TruthEntry, TruthFile
from data.parser.csvWriter import (
    create_run_directory,
    serialise_json,
    write_bytes,
    write_generated_files,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "data/market/fixtures/fx_reference_fixture.csv"
MASSIVE_MANIFEST = ROOT / "data/market/snapshots/massive_fx_manifest.json"
OUT = ROOT / "data/out"
FIXTURE_RUNS = OUT / "runs"
MASSIVE_RUNS = Path.home() / ".local" / "share" / "markmatch" / "generated-runs"
SEED = 20260101
TRADES_PER_COUNTERPARTY = 40
TRADE_COUNT = 120
VALUATION_COUNT = 720
STATEMENT_COUNT = 598
FX_RATE_COUNT = 60
INSTRUMENT_CYCLE = 5
FX_INSTRUMENTS_PER_CYCLE = 3
ALPHA_FX_TARGET_COUNT = 4
GAMMA_FX_TARGET_COUNT = 8
ALPHA_GBP_END = 12
ALPHA_CHF_END = 20
GAMMA_GBP_END = 12
GAMMA_CHF_END = 16
GAMMA_FIRST_TRADE = 81
GAMMA_LAST_FX_TRADE = 88
METHODOLOGY_CLUSTER_SIZE = 4
ALPHA_FX_LAST_TRADE = ALPHA_FX_TARGET_COUNT
GAMMA_FX_FIRST_TRADE = TRADES_PER_COUNTERPARTY * 2 + 1
GAMMA_FX_LAST_TRADE = GAMMA_FX_FIRST_TRADE + GAMMA_FX_TARGET_COUNT - 1
CURRENCY_BY_COUNTERPARTY = {
    "CP-ALPHA": ("EUR",) * 4 + ("GBP",) * 8 + ("USD",) * 28,
    "CP-GAMMA": ("CHF",) * 8 + ("GBP",) * 4 + ("JPY",) * 4 + ("USD",) * 24,
}
CENT = Decimal("0.0001")
BREAK_DATES = tuple(date(2026, 3, day) for day in range(2, 7))
LOOKBACK_DATE = date(2026, 2, 27)
ALL_DATES = (LOOKBACK_DATE, *BREAK_DATES)
CURRENCIES = ("EUR", "GBP", "JPY", "CHF", "USD")
SOURCES = {"CP-ALPHA": "ECB_1415", "CP-BETA": "WMR_1600", "CP-GAMMA": "ECB_1415"}
CAUSE_TARGETS = {
    "TIMING": 12,
    "FX_SOURCE": 12,
    "MISSING_TRADE": 10,
    "METHODOLOGY": 12,
    "ROUNDING": 8,
    "MULTI": 6,
}
CSV_FIELDS = {
    "counterparties.csv": ("cpty_id", "name", "statement_fx_source", "valuation_method"),
    "trades.csv": (
        "trade_id",
        "cpty_id",
        "instrument",
        "ccy",
        "notional_local",
        "maturity_date",
        "direction",
        "booking_ref",
        "cpty_ref",
    ),
    "valuations_internal.csv": (
        "trade_id",
        "val_date",
        "mtm_local",
        "fx_rate_used",
        "fx_source",
        "mtm_usd",
        "method",
    ),
    "statements_cpty.csv": (
        "cpty_id",
        "cpty_ref",
        "val_date",
        "asof_date",
        "instrument",
        "ccy",
        "maturity_date",
        "direction",
        "notional_reported",
        "mtm_local",
        "fx_rate_used",
        "fx_source",
        "mtm_usd",
        "method",
        "account_ref",
    ),
    "fx_rates.csv": (
        "source",
        "ccy",
        "rate_date",
        "rate_to_usd",
        "rate_kind",
        "anchor_snapshot_id",
        "origin",
    ),
}


def main() -> int:
    """Generate data using Settings and optional CLI overrides."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--market-data-mode", choices=("synthetic_fixture", "massive_fx"))
    parser.add_argument("--anchors", type=Path)
    parser.add_argument("--snapshot-manifest", type=Path, default=MASSIVE_MANIFEST)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    settings = Settings()
    mode = args.market_data_mode or settings.market_data_mode
    seed = args.seed if args.seed is not None else settings.generator_seed
    anchor_path = args.anchors or (
        FIXTURE if mode == "synthetic_fixture" else ROOT / "data/market/raw/massive_fx_daily.csv"
    )
    manifest_path = args.snapshot_manifest if mode == "massive_fx" else None
    output_root = args.out or (FIXTURE_RUNS if mode == "synthetic_fixture" else MASSIVE_RUNS)
    temp_root = Path(tempfile.gettempdir()).resolve()
    if output_root.resolve().is_relative_to(temp_root):
        raise ValueError("runtime output must not be written under a temporary directory")
    if mode == "massive_fx" and output_root.resolve().is_relative_to(ROOT):
        raise ValueError("massive_fx output must be written outside the repository")
    run_dir = create_run_directory(output_root)
    generate(seed, mode, anchor_path, run_dir, manifest_path)
    print(f"Generated dataset files: {run_dir}")
    return 0


def generate(
    seed: int,
    mode: str,
    anchor_path: Path,
    out_dir: Path,
    snapshot_manifest: Path | None = None,
) -> dict[str, object]:
    """Generate all fixture-mode CSVs, truth, and a content-addressed manifest."""
    if mode not in {"synthetic_fixture", "massive_fx"}:
        raise ValueError("unsupported market data mode")
    if mode == "massive_fx" and out_dir.resolve().is_relative_to(ROOT):
        raise ValueError("massive_fx output must be written outside the repository")
    if mode == "massive_fx":
        if snapshot_manifest is None:
            raise ValueError("massive_fx requires the matching snapshot manifest")
        _verify_snapshot_manifest(anchor_path, snapshot_manifest)
    parameters = load_policy_parameters(POLICY_PARAMETERS_PATH)
    anchors = load_anchors(anchor_path)
    snapshot_id = hashlib.sha256(anchor_path.read_bytes()).hexdigest()
    rng = random.Random(seed)
    counterparties = _counterparties()
    trades = _trades(rng)
    rates = _fixing_rates(anchors, rng, snapshot_id)
    valuations, statements, truth_causes = _records(trades, rates, rng, parameters)
    breaks = detect_generated_breaks(trades, valuations, statements, parameters)
    truth = _truth(breaks, truth_causes)
    _assert_dataset(trades, valuations, statements, rates, truth)
    rows = {
        "counterparties.csv": counterparties,
        "trades.csv": trades,
        "valuations_internal.csv": valuations,
        "statements_cpty.csv": statements,
        "fx_rates.csv": rates,
    }
    files = write_generated_files(out_dir, CSV_FIELDS, rows, truth)
    file_hashes = sorted(str(item["sha256"]) for item in files.values())
    joined_hashes = "|".join(file_hashes)
    content_hash = hashlib.sha256(joined_hashes.encode()).hexdigest()
    dataset_payload = f"{seed}|{mode}|{snapshot_id}|{joined_hashes}"
    manifest: dict[str, object] = {
        "dataset_id": "DS-" + hashlib.sha256(dataset_payload.encode()).hexdigest()[:16],
        "generator_seed": seed,
        "market_data_mode": mode,
        "market_snapshot_id": snapshot_id,
        "content_sha256": content_hash,
        "start_date": BREAK_DATES[0].isoformat(),
        "end_date": BREAK_DATES[-1].isoformat(),
        "files": files,
    }
    write_bytes(out_dir / "dataset_manifest.json", serialise_json(manifest))
    return manifest


def _verify_snapshot_manifest(anchor_path: Path, manifest_path: Path) -> None:
    if not manifest_path.is_file():
        raise FileNotFoundError(f"market snapshot manifest is missing: {manifest_path}")
    try:
        manifest = SnapshotManifest.model_validate_json(manifest_path.read_bytes())
    except ValueError:
        raise ValueError("market snapshot manifest has an invalid shape") from None
    expected = hashlib.sha256(anchor_path.read_bytes()).hexdigest()
    if manifest.snapshot_id != expected:
        raise ValueError("market snapshot CSV does not match its manifest")


def load_anchors(path: Path) -> dict[tuple[str, date], Anchor]:
    """Read a complete, validated frozen anchor snapshot."""
    if not path.is_file():
        raise FileNotFoundError(f"market anchor file is missing: {path}")
    found = _read_anchor_rows(path)
    expected = {(ccy, day) for ccy in CURRENCIES[:-1] for day in ALL_DATES}
    if set(found) != expected:
        missing = len(expected - set(found))
        extra = len(set(found) - expected)
        raise ValueError(f"market anchors are incomplete (missing={missing}, extra={extra})")
    _validate_anchor_levels(found)
    return found


def _read_anchor_rows(path: Path) -> dict[tuple[str, date], Anchor]:
    found: dict[tuple[str, date], Anchor] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            ticker = row.get("ticker", "")
            market = _anchor_market(ticker)
            if market is None:
                continue
            ccy, invert = market
            rate_date = date.fromisoformat(row["rate_date"])
            close = Decimal(row["close"])
            if close <= 0:
                raise ValueError(f"non-positive anchor for {ccy} {rate_date}")
            if invert:
                close = Decimal(1) / close
            key = (ccy, rate_date)
            if key in found:
                raise ValueError(f"duplicate market anchor for {ccy} {rate_date}")
            found[key] = Anchor(ccy, rate_date, close)
    return found


def _anchor_market(ticker: str) -> tuple[str, bool] | None:
    symbol = ticker.removeprefix("C:")
    if symbol in {"EURUSD", "GBPUSD", "JPYUSD", "CHFUSD"}:
        return symbol[:3], False
    if symbol in {"USDJPY", "USDCHF"}:
        return symbol[3:], True
    return None


def _validate_anchor_levels(anchors: dict[tuple[str, date], Anchor]) -> None:
    ranges = {
        "EUR": (Decimal("0.5"), Decimal("2")),
        "GBP": (Decimal("0.5"), Decimal("2")),
        "JPY": (Decimal("0.001"), Decimal("0.02")),
        "CHF": (Decimal("0.5"), Decimal("2")),
    }
    for ccy in CURRENCIES[:-1]:
        prior = Decimal(0)
        for day in ALL_DATES:
            rate = anchors[(ccy, day)].rate_to_usd
            lower, upper = ranges[ccy]
            if not lower <= rate <= upper:
                raise ValueError(f"market anchor outside plausible range for {ccy} {day}")
            if prior and abs(rate / prior - 1) >= Decimal("0.03"):
                raise ValueError(f"market anchor move exceeds 3% for {ccy} {day}")
            prior = rate


def _counterparties() -> list[dict[str, str]]:
    return [
        {
            "cpty_id": cpty,
            "name": name,
            "statement_fx_source": source,
            "valuation_method": "OIS_DISC",
        }
        for cpty, name, source in (
            ("CP-ALPHA", "Alpha", SOURCES["CP-ALPHA"]),
            ("CP-BETA", "Beta", SOURCES["CP-BETA"]),
            ("CP-GAMMA", "Gamma", SOURCES["CP-GAMMA"]),
        )
    ]


def _trades(rng: random.Random) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for cpty_index, cpty in enumerate(SOURCES):
        for index in range(TRADES_PER_COUNTERPARTY):
            trade_number = cpty_index * TRADES_PER_COUNTERPARTY + index + 1
            ccy = _trade_currency(cpty, index)
            instrument = "FX_FWD" if index % INSTRUMENT_CYCLE < FX_INSTRUMENTS_PER_CYCLE else "IRS"
            target = (cpty == "CP-ALPHA" and index < ALPHA_FX_TARGET_COUNT) or (
                cpty == "CP-GAMMA" and index < GAMMA_FX_TARGET_COUNT
            )
            large = target or _large_notional_trade(cpty, index)
            notional = (
                50
                if target and cpty == "CP-ALPHA" and index == 0
                else (30 if target else (rng.randint(30, 50) if large else rng.randint(1, 29)))
            )
            maturity = date(2026, 3, 1) + timedelta(days=rng.randint(30, 730))
            direction = "BUY" if rng.randrange(2) else "SELL"
            ref = f"TRD-{trade_number:05d}"
            rows.append(
                {
                    "trade_id": ref,
                    "cpty_id": cpty,
                    "instrument": instrument,
                    "ccy": ccy,
                    "notional_local": _money(Decimal(notional) * Decimal("1000000")),
                    "maturity_date": maturity.isoformat(),
                    "direction": direction,
                    "booking_ref": f"BK-{trade_number:05d}",
                    "cpty_ref": ref,
                }
            )
    return rows


def _large_notional_trade(cpty: str, index: int) -> bool:
    large_indices = {
        "CP-ALPHA": {20, 21},
        "CP-BETA": {0, 1},
        "CP-GAMMA": {16, 17},
    }
    return index in large_indices[cpty]


def _trade_currency(cpty: str, index: int) -> str:
    currency_mix = CURRENCY_BY_COUNTERPARTY.get(cpty)
    if currency_mix is not None:
        return currency_mix[index]
    return CURRENCIES[index % len(CURRENCIES)]


def _fixing_rates(
    anchors: dict[tuple[str, date], Anchor], rng: random.Random, snapshot_id: str
) -> list[dict[str, str]]:
    rates: list[dict[str, str]] = []
    for ccy in CURRENCIES:
        for day in ALL_DATES:
            anchor = Decimal(1) if ccy == "USD" else anchors[(ccy, day)].rate_to_usd
            wmr, ecb = _fixing_pair(anchor, ccy, rng)
            for source, rate in (("WMR_1600", wmr), ("ECB_1415", ecb)):
                rates.append(
                    {
                        "source": source,
                        "ccy": ccy,
                        "rate_date": day.isoformat(),
                        "rate_to_usd": _rate(rate),
                        "rate_kind": "synthetic_fixing",
                        "anchor_snapshot_id": snapshot_id,
                        "origin": "normal",
                    }
                )
    for ccy, day in (("EUR", BREAK_DATES[0]), ("CHF", BREAK_DATES[1])):
        for row in rates:
            if (
                row["source"] == "ECB_1415"
                and row["ccy"] == ccy
                and row["rate_date"] == day.isoformat()
            ):
                row["rate_to_usd"] = _rate(Decimal(row["rate_to_usd"]) * Decimal("1.015"))
                row["origin"] = "planted_dislocation"
    return sorted(rates, key=lambda row: (row["source"], row["ccy"], row["rate_date"]))


def _fixing_pair(anchor: Decimal, ccy: str, rng: random.Random) -> tuple[Decimal, Decimal]:
    if ccy == "USD":
        return Decimal(1), Decimal(1)
    wmr = anchor * (Decimal(1) + _random_decimal(rng, "0.0015"))
    ecb = wmr * (Decimal(1) + _random_decimal(rng, "0.0003"))
    return wmr, ecb


def _records(
    trades: list[dict[str, str]],
    rates: list[dict[str, str]],
    rng: random.Random,
    parameters: PolicyParameters,
) -> tuple[list[dict[str, str]], list[dict[str, str]], dict[tuple[str, str, str], str]]:
    rate_map = {
        (row["source"], row["ccy"], row["rate_date"]): Decimal(row["rate_to_usd"]) for row in rates
    }
    valuations: list[dict[str, str]] = []
    statements: list[dict[str, str]] = []
    mtm_by_trade_day: dict[tuple[str, date], Decimal] = {}
    small_missing_refs = set(_small_missing_refs(trades))
    for trade in trades:
        base = _base_mtm(trade, rng, small_missing_refs)
        current = base
        for day in ALL_DATES:
            movement = Decimal(trade["notional_local"]) * _random_decimal(rng, "0.002")
            current += movement
            local = current.quantize(CENT, rounding=ROUND_HALF_UP)
            mtm_by_trade_day[(trade["trade_id"], day)] = local
            internal_rate = rate_map[("WMR_1600", trade["ccy"], day.isoformat())]
            valuations.append(
                {
                    "trade_id": trade["trade_id"],
                    "val_date": day.isoformat(),
                    "mtm_local": _money(local),
                    "fx_rate_used": _rate(internal_rate),
                    "fx_source": "WMR_1600",
                    "mtm_usd": _money(local * internal_rate),
                    "method": "OIS_DISC",
                }
            )
    truth_causes: dict[tuple[str, str, str], str] = {}
    for trade in trades:
        cpty = trade["cpty_id"]
        source = SOURCES[cpty]
        for day in BREAK_DATES:
            local = mtm_by_trade_day[(trade["trade_id"], day)]
            rate = rate_map[(source, trade["ccy"], day.isoformat())]
            usd = local * rate
            if trade["ccy"] == "USD":
                usd = local
            statements.append(
                {
                    "cpty_id": cpty,
                    "cpty_ref": trade["cpty_ref"],
                    "val_date": day.isoformat(),
                    "asof_date": day.isoformat(),
                    "instrument": trade["instrument"],
                    "ccy": trade["ccy"],
                    "maturity_date": trade["maturity_date"],
                    "direction": trade["direction"],
                    "notional_reported": trade["notional_local"],
                    "mtm_local": _money(local),
                    "fx_rate_used": _rate(rate),
                    "fx_source": source,
                    "mtm_usd": _money(usd),
                    "method": "OIS_DISC",
                    "account_ref": f"ACC-{trade['trade_id'][-4:]}-9921-{trade['trade_id'][-4:]}",
                }
            )
    truth_causes = _plant_breaks(trades, valuations, statements, rates, parameters)
    return valuations, statements, truth_causes


def _base_mtm(trade: dict[str, str], rng: random.Random, small_missing_refs: set[str]) -> Decimal:
    notional = Decimal(trade["notional_local"])
    if _fx_target_trade(trade):
        return notional * Decimal("0.04")
    if trade["trade_id"] in small_missing_refs:
        return notional * Decimal("0.005")
    return notional * _random_decimal(rng, "0.05")


def _fx_target_trade(trade: dict[str, str]) -> bool:
    number = int(trade["trade_id"].split("-")[-1])
    return (trade["cpty_id"] == "CP-ALPHA" and number <= ALPHA_FX_LAST_TRADE) or (
        trade["cpty_id"] == "CP-GAMMA" and GAMMA_FX_FIRST_TRADE <= number <= GAMMA_FX_LAST_TRADE
    )


def _plant_breaks(
    trades: list[dict[str, str]],
    valuations: list[dict[str, str]],
    statements: list[dict[str, str]],
    rates: list[dict[str, str]],
    parameters: PolicyParameters,
) -> dict[tuple[str, str, str], str]:
    internal = {(row["trade_id"], row["val_date"]): Decimal(row["mtm_usd"]) for row in valuations}
    context = PlantContext(trades, statements, rates, internal, parameters)
    _plant_fx_source(context)
    _plant_missing(context)
    _plant_timing(context, CAUSE_TARGETS["TIMING"], "TIMING", high_count=10)
    _plant_methodology(context, CAUSE_TARGETS["METHODOLOGY"])
    _plant_timing(context, CAUSE_TARGETS["MULTI"], "MULTI", "LIBOR_FALLBACK", high_count=4)
    _plant_rounding(context)
    actual = {
        cause: sum(value == cause for value in context.causes.values()) for cause in CAUSE_TARGETS
    }
    if actual != CAUSE_TARGETS:
        raise AssertionError(f"planted cause totals differ from targets: {actual}")
    return context.causes


def _plant_fx_source(context: PlantContext) -> None:
    trade_map = {row["trade_id"]: row for row in context.trades}
    for row in context.statements:
        trade = trade_map[row["cpty_ref"]]
        planted_rate = any(
            rate["origin"] == "planted_dislocation"
            and rate["ccy"] == row["ccy"]
            and rate["rate_date"] == row["val_date"]
            for rate in context.rates
        )
        if planted_rate and _fx_target_trade(trade):
            key = (row["cpty_id"], row["cpty_ref"], row["val_date"])
            context.causes[key] = "FX_SOURCE"
            context.occupied.add(key)


def _plant_timing(
    context: PlantContext,
    target: int,
    cause: str,
    method: str = "",
    high_count: int = 0,
) -> None:
    candidates: list[tuple[Decimal, dict[str, str], Decimal]] = []
    for row in context.statements:
        key = (row["cpty_id"], row["cpty_ref"], row["val_date"])
        if key in context.occupied:
            continue
        day_index = BREAK_DATES.index(date.fromisoformat(row["val_date"]))
        previous_day = ALL_DATES[day_index].isoformat()
        old = context.internal[(row["cpty_ref"], previous_day)]
        current = context.internal[(row["cpty_ref"], row["val_date"])]
        planted_value = old * Decimal("1.015") if method else old
        diff = abs(planted_value - current)
        if diff >= _planting_margin(current, context.parameters):
            candidates.append((diff, row, planted_value))
    candidates.sort(key=lambda item: (-item[0], item[1]["val_date"], item[1]["cpty_ref"]))
    high = [
        candidate
        for candidate in candidates
        if candidate[0] >= context.parameters.gate2_threshold_usd
    ]
    low = [
        candidate
        for candidate in candidates
        if candidate[0] < context.parameters.gate2_threshold_usd
    ]
    if len(high) < high_count or len(low) < target - high_count:
        raise AssertionError(f"not enough material timing candidates for {cause}")
    selected = high[:high_count] + low[: target - high_count]
    for _, row, planted_value in selected:
        day_index = BREAK_DATES.index(date.fromisoformat(row["val_date"]))
        previous_day = ALL_DATES[day_index].isoformat()
        row["asof_date"] = previous_day
        row["mtm_usd"] = _money(planted_value)
        if method:
            row["method"] = method
        key = (row["cpty_id"], row["cpty_ref"], row["val_date"])
        context.causes[key] = cause
        context.occupied.add(key)


def _plant_methodology(context: PlantContext, target: int) -> None:
    groups: dict[tuple[str, str, str], list[dict[str, str]]] = {}
    for row in context.statements:
        key = (row["cpty_id"], row["cpty_ref"], row["val_date"])
        if key not in context.occupied:
            groups.setdefault((row["cpty_id"], row["instrument"], row["val_date"]), []).append(row)
    ranked = sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))
    selected = _methodology_rows(ranked, context.occupied, target)
    if len(selected) != target:
        raise AssertionError("not enough methodology clusters")
    for row in selected:
        row["mtm_usd"] = _money(Decimal(row["mtm_usd"]) * Decimal("1.015"))
        row["method"] = "LIBOR_FALLBACK"
        key = (row["cpty_id"], row["cpty_ref"], row["val_date"])
        context.causes[key] = "METHODOLOGY"
        context.occupied.add(key)


def _methodology_rows(
    ranked: list[tuple[tuple[str, str, str], list[dict[str, str]]]],
    occupied: set[tuple[str, str, str]],
    target: int,
) -> list[dict[str, str]]:
    selected: list[dict[str, str]] = []
    for _, group in ranked:
        available = [row for row in group if _row_key(row) not in occupied]
        if len(available) < METHODOLOGY_CLUSTER_SIZE:
            continue
        available.sort(key=lambda row: (-abs(Decimal(row["mtm_usd"])), row["cpty_ref"]))
        selected.extend(available[:METHODOLOGY_CLUSTER_SIZE])
        if len(selected) == target:
            return selected
    return selected


def _plant_rounding(context: PlantContext) -> None:
    trade_map = {row["trade_id"]: row for row in context.trades}
    candidates: list[tuple[Decimal, dict[str, str], Decimal]] = []
    quantum = context.parameters.rounding_unit_usd
    for row in context.statements:
        if _row_key(row) in context.occupied:
            continue
        value = context.internal[(row["cpty_ref"], row["val_date"])]
        rounded = (value / quantum).quantize(Decimal(1), rounding=ROUND_HALF_UP) * quantum
        residual = abs(rounded - value)
        if (
            residual >= _planting_margin(value, context.parameters)
            and trade_map[row["cpty_ref"]]["ccy"] != "USD"
        ):
            candidates.append((residual, row, rounded))
    candidates.sort(key=lambda item: (-item[0], item[1]["val_date"], item[1]["cpty_ref"]))
    if len(candidates) < CAUSE_TARGETS["ROUNDING"]:
        raise AssertionError("not enough material rounding candidates")
    for _, row, rounded in candidates[: CAUSE_TARGETS["ROUNDING"]]:
        row["mtm_usd"] = _money(rounded)
        context.causes[_row_key(row)] = "ROUNDING"
        context.occupied.add(_row_key(row))


def _plant_missing(context: PlantContext) -> None:
    small_refs = _small_missing_refs(context.trades)
    missing_refs = {"TRD-00001", *small_refs[:3]}
    missing_day = BREAK_DATES[-1].isoformat()
    removed = [
        row
        for row in context.statements
        if row["cpty_ref"] in missing_refs and row["val_date"] == missing_day
    ]
    if len(removed) != len(missing_refs):
        raise AssertionError("could not prepare plain missing-line cases")
    context.statements[:] = [row for row in context.statements if row not in removed]
    for row in removed:
        key = (row["cpty_id"], row["cpty_ref"], row["val_date"])
        context.causes[key] = "MISSING_TRADE"
        context.occupied.add(key)
    mismatch_refs = small_refs[3:5]
    mismatch_day = BREAK_DATES[2].isoformat()
    for index, ref in enumerate(mismatch_refs, start=1):
        row = next(
            item
            for item in context.statements
            if item["cpty_ref"] == ref and item["val_date"] == mismatch_day
        )
        row["cpty_ref"] = f"REF-MISMATCH-{index}"
        key = (row["cpty_id"], row["cpty_ref"], row["val_date"])
        context.causes[key] = "MISSING_TRADE"
        context.occupied.add(key)
        trade = next(item for item in context.trades if item["trade_id"] == ref)
        missing_key = (trade["cpty_id"], ref, mismatch_day)
        context.causes[missing_key] = "MISSING_TRADE"
        context.occupied.add(missing_key)
    for index, ref in enumerate(small_refs[:2], start=1):
        original = next(
            item
            for item in context.statements
            if item["cpty_ref"] == ref and item["val_date"] == BREAK_DATES[1].isoformat()
        )
        extra = dict(original)
        extra["cpty_ref"] = f"CP-ONLY-{index:03d}"
        context.statements.append(extra)
        key = (extra["cpty_id"], extra["cpty_ref"], extra["val_date"])
        context.causes[key] = "MISSING_TRADE"
        context.occupied.add(key)


def _small_missing_refs(trades: list[dict[str, str]]) -> list[str]:
    ranked = sorted(
        (trade for trade in trades if trade["trade_id"] != "TRD-00001"),
        key=lambda trade: (Decimal(trade["notional_local"]), trade["trade_id"]),
    )
    return [trade["trade_id"] for trade in ranked[:6]]


def _row_key(row: dict[str, str]) -> tuple[str, str, str]:
    return row["cpty_id"], row["cpty_ref"], row["val_date"]


def _planting_margin(internal: Decimal, parameters: PolicyParameters) -> Decimal:
    percent = abs(internal) * parameters.tolerance_pct / Decimal("100")
    tolerance = max(parameters.tolerance_abs_usd, percent)
    return tolerance * Decimal("1.5")


def detect_generated_breaks(
    trades: list[dict[str, str]],
    valuations: list[dict[str, str]],
    statements: list[dict[str, str]],
    parameters: PolicyParameters,
) -> list[tuple[str, DetectedBreak]]:
    """Run domain detection and assign stable ids to generated rows."""
    trade_map = {row["trade_id"]: row for row in trades}
    target_dates = {day.isoformat() for day in BREAK_DATES}
    internals = [
        InternalLine(
            trade_id=row["trade_id"],
            cpty_id=trade_map[row["trade_id"]]["cpty_id"],
            cpty_ref=trade_map[row["trade_id"]]["cpty_ref"],
            val_date=date.fromisoformat(row["val_date"]),
            ccy=trade_map[row["trade_id"]]["ccy"],
            mtm_usd=Decimal(row["mtm_usd"]),
        )
        for row in valuations
        if row["val_date"] in target_dates
    ]
    external = [
        StatementLine(
            cpty_id=row["cpty_id"],
            cpty_ref=row["cpty_ref"],
            val_date=date.fromisoformat(row["val_date"]),
            ccy=row["ccy"],
            mtm_usd=Decimal(row["mtm_usd"]),
        )
        for row in statements
    ]
    return assign_break_ids(detect(internals, external, parameters))


def _truth(
    breaks: list[tuple[str, DetectedBreak]],
    causes: dict[tuple[str, str, str], str],
) -> TruthFile:
    entries: list[TruthEntry] = []
    seen_by_cause: dict[str, int] = {}
    for break_id, item in breaks:
        key = (item.cpty_id, item.line_key, item.val_date.isoformat())
        cause = causes.get(key, "NEGATIVE_CONTROL")
        cause_index = seen_by_cause.get(cause, 0)
        seen_by_cause[cause] = cause_index + 1
        entries.append(
            TruthEntry(
                break_id=break_id,
                trade_id=item.trade_id,
                cpty_id=item.cpty_id,
                cpty_ref=item.cpty_ref,
                line_key=item.line_key,
                line_side=_truth_line_side(item.side),
                val_date=item.val_date.isoformat(),
                truth_cause=cause,
                cause=cause,
                subtype=cause.lower(),
                truth_evidence=_truth_evidence(cause),
                truth_clauses=_truth_clauses(cause),
                expected_gate=item.gate,
                expected_behavior="escalate" if cause == "MULTI" else "classify",
                split="test" if cause_index % 2 else "dev",
            )
        )
    return {"targets": CAUSE_TARGETS, "breaks": entries}


def _truth_line_side(side: str) -> str:
    if side == "MISSING_CPTY":
        return "INTERNAL"
    if side == "MISSING_INTERNAL":
        return "COUNTERPARTY"
    return side


def _truth_evidence(cause: str) -> list[str]:
    evidence = {
        "TIMING": ["get_internal_valuation", "get_counterparty_line", "compare_valuation"],
        "FX_SOURCE": ["get_fx_rate:WMR_1600", "get_fx_rate:ECB_1415", "compare_valuation"],
        "MISSING_TRADE": ["find_candidate_match"],
        "METHODOLOGY": ["get_cluster_stats"],
        "ROUNDING": ["check_rounding_pattern"],
        "MULTI": ["get_internal_valuation", "get_fx_rate", "compare_valuation"],
    }
    return evidence[cause]


def _truth_clauses(cause: str) -> list[str]:
    clauses = {
        "TIMING": ["POL-TIME-1.2"],
        "FX_SOURCE": ["POL-FX-3.2", "POL-FX-3.12"],
        "MISSING_TRADE": ["POL-TRD-2.1", "POL-TRD-5.3"],
        "METHODOLOGY": ["POL-VAL-7.1"],
        "ROUNDING": ["POL-RND-8.1"],
        "MULTI": ["POL-ESC-10.2"],
    }
    return clauses[cause]


def _assert_dataset(
    trades: list[dict[str, str]],
    valuations: list[dict[str, str]],
    statements: list[dict[str, str]],
    rates: list[dict[str, str]],
    truth: TruthFile,
) -> None:
    if (
        len(trades) != TRADE_COUNT
        or len(valuations) != VALUATION_COUNT
        or len(statements) != STATEMENT_COUNT
        or len(rates) != FX_RATE_COUNT
    ):
        raise AssertionError("generated row counts differ from the specification")
    cause_counts = {
        cause: sum(entry["truth_cause"] == cause for entry in truth["breaks"])
        for cause in CAUSE_TARGETS
    }
    if cause_counts != CAUSE_TARGETS:
        raise AssertionError(f"detected cause totals differ from targets: {cause_counts}")
    if len(truth["breaks"]) != sum(CAUSE_TARGETS.values()):
        raise AssertionError("detected break count differs from the planting targets")


def _random_decimal(rng: random.Random, extent: str) -> Decimal:
    value = Decimal(rng.randint(-10000, 10000)) / Decimal(10000)
    return value * Decimal(extent)


def _money(value: Decimal) -> str:
    return str(value.quantize(CENT, rounding=ROUND_HALF_UP))


def _rate(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.0000000001"), rounding=ROUND_HALF_UP))


if __name__ == "__main__":
    raise SystemExit(main())
