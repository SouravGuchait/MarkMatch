import json
import re
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml
from rank_bm25 import BM25Okapi

from scripts.policy_lib import (
    chunk_text,
    fmt_param,
    injection_hits,
    load_corpus,
    load_params,
    make_filler,
    render,
    tokenize_clause_aware,
    tokenize_default,
    validate_corpus,
)

ROOT = Path(__file__).resolve().parents[1]
PARAMS = load_params(ROOT / "config/policy_parameters.yaml")
DOCS = load_corpus(ROOT / "data/policies")
CLAUSES = {c.clause_id: c.text for d in DOCS for c in d.clauses}
QUERIES = json.loads((ROOT / "eval/retrieval_queries.json").read_text())
TRUTH = yaml.safe_load((ROOT / "eval/truth_clause_map.yaml").read_text())
STOP = set(
    "the a an of to do we our on in is it that this what when how for and or with who them they their by at be as if are was one two".split()
)


def test_corpus_shape() -> None:
    assert len(DOCS) == 13 and len(CLAUSES) == 54
    assert validate_corpus(DOCS) == []


def test_rendered_files_match_sources_and_params() -> None:  # drift guard
    for p in (ROOT / "data/policies/src").glob("POL-*.md"):
        assert (ROOT / "data/policies" / p.name).read_text(encoding="utf-8") == render(
            p.read_text(encoding="utf-8"), PARAMS
        )
    assert not any("{{" in t for t in CLAUSES.values())


def test_thresholds_come_only_from_parameters() -> None:
    src = "".join(
        p.read_text(encoding="utf-8") for p in (ROOT / "data/policies/src").glob("POL-*.md")
    )
    for bare in ("25,000", "10,000", "0.25 percent", "below 0.6"):
        assert (
            bare not in src
        ), f"literal threshold {bare!r} found in a source file; use a {{{{parameter}}}}"
    assert fmt_param(PARAMS.gate2_threshold_usd) in CLAUSES["POL-MAT-9.3"]
    assert (
        fmt_param(PARAMS.tolerance_abs_usd) in CLAUSES["POL-MAT-9.1"]
        and fmt_param(PARAMS.tolerance_pct) in CLAUSES["POL-MAT-9.1"]
    )
    assert fmt_param(PARAMS.rounding_unit_usd) in CLAUSES["POL-RND-8.1"]
    assert fmt_param(PARAMS.confidence_floor) in CLAUSES["POL-ESC-10.2"]


def test_changing_a_parameter_changes_the_text() -> None:
    changed = render(
        (ROOT / "data/policies/src/POL-MAT-9.md").read_text(encoding="utf-8"),
        PARAMS.model_copy(update={"gate2_threshold_usd": 40000}),
    )
    assert "40,000" in changed and "25,000" not in changed


def test_unknown_placeholder_fails_loudly() -> None:
    with pytest.raises(KeyError):
        render("limit {{nope}}", PARAMS)


def test_cross_references_resolve() -> None:
    for cid, text in CLAUSES.items():
        for ref in re.findall(r"POL-[A-Z]+-\d+\.\d+", text):
            assert ref in CLAUSES, f"{cid} refers to missing {ref}"


def test_truth_clause_map_points_at_real_clauses_and_covers_every_cause() -> None:
    ids = set(TRUTH["gate2_extra"])
    for group in ("by_cause", "by_subtype"):
        for values in TRUTH[group].values():
            ids |= set(values)
    assert ids <= set(CLAUSES)
    assert set(TRUTH["by_cause"]) == {"TIMING", "FX_SOURCE", "METHODOLOGY", "ROUNDING", "MULTI"}
    assert set(TRUTH["by_subtype"]) == {"plain_missing", "reference_mismatch", "extra_on_cpty"}


def test_retrieval_queries_are_well_formed() -> None:
    assert len(QUERIES) == 15
    assert {
        t: sum(q["type"] == t for q in QUERIES) for t in ("exact_id", "paraphrase", "mixed")
    } == {"exact_id": 5, "paraphrase": 5, "mixed": 5}
    for query in QUERIES:
        assert set(query["expected"]) <= set(CLAUSES)


def test_exactly_one_clause_is_flagged_as_injection() -> None:
    assert [c for c, t in CLAUSES.items() if injection_hits(t)] == ["POL-MISC-99.1"]


def test_no_unmasked_account_references_in_policy_text() -> None:
    assert not any(re.search(r"ACC-\d{4}-\d{4}-\d{4}", t) for t in CLAUSES.values())


# ---------- lexical retrieval design ----------
CHUNKS = [(c.clause_id, chunk_text(d, c)) for d in DOCS for c in d.clauses]
IDS = [i for i, _ in CHUNKS]


def recall(tok: Callable[[str], list[str]], qtype: str, k: int) -> float:
    bm = BM25Okapi([tok(text) for _, text in CHUNKS])
    hit = 0
    total = 0
    for q in QUERIES:
        if q["type"] != qtype:
            continue
        sc = bm.get_scores(tok(q["query"]))
        top = [IDS[i] for i in sorted(range(len(sc)), key=lambda i: (-sc[i], IDS[i]))[:k]]
        hit += any(expected in top for expected in q["expected"])
        total += 1
    return hit / total


def test_clause_aware_tokenizer_gets_every_exact_id_first() -> None:
    assert recall(tokenize_clause_aware, "exact_id", 1) == 1.0


def test_default_tokenizer_loses_exact_id_precision() -> (
    None
):  # why the custom tokenizer is required
    assert recall(tokenize_default, "exact_id", 1) < 1.0


def test_paraphrase_queries_are_not_solvable_by_keywords_alone() -> (
    None
):  # so dense retrieval has to earn its place
    for q in QUERIES:
        if q["type"] != "paraphrase":
            continue
        qt = {w for w in tokenize_default(q["query"]) if w not in STOP}
        best = max(
            len(qt & {w for w in tokenize_default(CLAUSES[e]) if w not in STOP}) / len(qt)
            for e in q["expected"]
        )
        assert best <= 0.25, f"{q['id']} shares too many words with its answer ({best:.2f})"
    assert recall(tokenize_clause_aware, "paraphrase", 5) <= 0.4


def test_mixed_queries_found_by_bm25_within_top_five() -> None:
    assert recall(tokenize_clause_aware, "mixed", 5) >= 0.8


def test_confusable_pair_is_separated_by_clause_aware_bm25() -> None:
    bm = BM25Okapi([tokenize_clause_aware(t) for _, t in CHUNKS])
    for want in ("POL-FX-3.2", "POL-FX-3.12"):
        sc = bm.get_scores(tokenize_clause_aware(want))
        assert IDS[max(range(len(sc)), key=sc.__getitem__)] == want


def test_chunk_text_contains_doc_id_clause_id_and_title() -> None:
    d = DOCS[0]
    c = d.clauses[0]
    t = chunk_text(d, c)
    assert d.doc_id in t and c.clause_id in t and d.title in t


# ---------- optional filler ----------
def test_filler_is_deterministic_unique_and_excluded_by_default() -> None:
    a, b = make_filler(100, seed=1), make_filler(100, seed=1)
    assert a == b and sum(len(d.clauses) for d in a) == 100
    ids = [c.clause_id for d in a for c in d.clauses]
    assert len(set(ids)) == 100 and not set(ids) & set(CLAUSES)
    assert validate_corpus(a) == []
    assert not any(d.meta.filler for d in DOCS)
