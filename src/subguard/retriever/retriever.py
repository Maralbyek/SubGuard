"""Local TF-IDF vector search over the curated requirement/clause catalog."""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_CATALOG = Path(__file__).parents[3] / "data" / "requirement-clause-map.json"


@dataclass(frozen=True)
class RetrievedClause:
    """A clause record with the score from lexical-vector search."""

    clause_id: str
    source: str
    section_reference: str
    clause_text: str
    similarity: float
    requirement_codes: tuple[str, ...]


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.casefold())


class Retriever:
    """Retrieve mapped clauses directly or rank the local corpus by TF-IDF cosine."""

    def __init__(self, catalog_path: str | Path = DEFAULT_CATALOG) -> None:
        self.catalog_path = Path(catalog_path)
        catalog: Any = json.loads(self.catalog_path.read_text(encoding="utf-8"))
        if not isinstance(catalog, dict):
            raise ValueError("Clause catalog must contain a JSON object.")
        clauses = catalog.get("clauses")
        requirements = catalog.get("requirements")
        if not isinstance(clauses, list) or not isinstance(requirements, list):
            raise ValueError("Clause catalog must contain clauses and requirements lists.")

        self._clauses: dict[str, dict[str, Any]] = {}
        self._requirements: dict[str, dict[str, Any]] = {}
        for clause in clauses:
            if not isinstance(clause, dict) or not isinstance(clause.get("clause_id"), str):
                raise ValueError("Each clause must have a string clause_id.")
            if clause["clause_id"] in self._clauses:
                raise ValueError(f"Duplicate clause_id: {clause['clause_id']}")
            self._clauses[clause["clause_id"]] = clause
        for requirement in requirements:
            if (
                not isinstance(requirement, dict)
                or not isinstance(requirement.get("requirement_code"), str)
            ):
                raise ValueError("Each requirement must have a string requirement_code.")
            code = requirement["requirement_code"]
            if code in self._requirements:
                raise ValueError(f"Duplicate requirement_code: {code}")
            self._requirements[code] = requirement
            for clause_id in requirement.get("clause_ids", []):
                if clause_id not in self._clauses:
                    raise ValueError(
                        f"Requirement {code} references unknown clause {clause_id}."
                    )

        self._vectors = {
            clause_id: Counter(
                _tokens(
                    " ".join(
                        (
                            clause.get("section_reference", ""),
                            clause.get("clause_text", ""),
                        )
                    )
                )
            )
            for clause_id, clause in self._clauses.items()
        }
        document_frequency: Counter[str] = Counter()
        for vector in self._vectors.values():
            document_frequency.update(vector.keys())
        self._idf = {
            token: math.log((1 + len(self._vectors)) / (1 + frequency)) + 1
            for token, frequency in document_frequency.items()
        }
        self._weighted_vectors = {
            clause_id: self._weight(vector)
            for clause_id, vector in self._vectors.items()
        }

    def _weight(self, counts: Counter[str]) -> dict[str, float]:
        return {
            token: count * self._idf[token]
            for token, count in counts.items()
            if token in self._idf
        }

    @staticmethod
    def _cosine(left: dict[str, float], right: dict[str, float]) -> float:
        left_norm = math.sqrt(sum(value * value for value in left.values()))
        right_norm = math.sqrt(sum(value * value for value in right.values()))
        if not left_norm or not right_norm:
            return 0.0
        dot = sum(value * right.get(token, 0.0) for token, value in left.items())
        return dot / (left_norm * right_norm)

    def retrieve_for_requirement(self, requirement_code: str) -> tuple[RetrievedClause, ...]:
        """Return the manually curated governing clauses for a checklist row."""
        try:
            requirement = self._requirements[requirement_code]
        except KeyError as error:
            raise KeyError(f"Unknown requirement code: {requirement_code}") from error
        return tuple(
            self._as_result(self._clauses[clause_id], similarity=1.0)
            for clause_id in requirement["clause_ids"]
        )

    def search(self, query: str, *, limit: int = 5) -> tuple[RetrievedClause, ...]:
        """Rank clauses with sparse TF-IDF vectors and cosine similarity."""
        if limit < 1:
            raise ValueError("limit must be at least 1.")
        query_vector = self._weight(Counter(_tokens(query)))
        ranked = sorted(
            (
                (
                    self._cosine(query_vector, vector),
                    clause_id,
                )
                for clause_id, vector in self._weighted_vectors.items()
                if self._cosine(query_vector, vector) > 0
            ),
            key=lambda result: (-result[0], result[1]),
        )
        return tuple(
            self._as_result(self._clauses[clause_id], similarity=score)
            for score, clause_id in ranked[:limit]
        )

    @staticmethod
    def _as_result(
        clause: dict[str, Any], *, similarity: float
    ) -> RetrievedClause:
        return RetrievedClause(
            clause_id=clause["clause_id"],
            source=clause["source"],
            section_reference=clause["section_reference"],
            clause_text=clause["clause_text"],
            similarity=similarity,
            requirement_codes=tuple(clause.get("requirement_codes", ())),
        )
