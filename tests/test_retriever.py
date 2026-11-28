import json
from pathlib import Path

import pytest

from subguard.retriever import Retriever


def test_requirement_retrieval_returns_curated_clauses():
    retriever = Retriever()

    clauses = retriever.retrieve_for_requirement("T2-01")

    assert {clause.clause_id for clause in clauses} == {
        "ACT599-S12-1",
        "ACT599-S12-3",
        "ETT2024-SCHEDULE-6",
    }


def test_vector_search_ranks_service_availability_clause():
    results = Retriever().search("misleading claims about service availability", limit=3)

    assert results
    assert results[0].clause_id == "ACT599-S9-B"
    assert results[0].similarity > 0


def test_unknown_requirement_fails_explicitly():
    with pytest.raises(KeyError, match="Unknown requirement code"):
        Retriever().retrieve_for_requirement("T1-05")


def test_mapping_references_existing_clauses_and_skips_dropped_row():
    catalog_path = Path(__file__).parents[1] / "data" / "requirement-clause-map.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    clause_ids = {clause["clause_id"] for clause in catalog["clauses"]}
    requirement_codes = {
        requirement["requirement_code"] for requirement in catalog["requirements"]
    }

    assert "T1-05" not in requirement_codes
    assert all(
        clause_id in clause_ids
        for requirement in catalog["requirements"]
        for clause_id in requirement["clause_ids"]
    )
