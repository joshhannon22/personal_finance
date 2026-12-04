"""Categorization: user rules -> merchant map -> bank CSV category -> (LLM, opt-in).

User rules (data/rules.yaml) always win. Manual categories (from `fin review`) are never
overwritten. LLM results are kept only while nothing deterministic matches.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from fin.db import iso, utcnow
from fin.money import from_cents

UNCATEGORIZED = "Uncategorized"


class RuleMatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    merchant_regex: str | None = None
    institution: str | None = None
    amount_range: tuple[Decimal, Decimal] | None = None
    direction: str | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> RuleMatch:
        if not any((self.merchant_regex, self.institution, self.amount_range, self.direction)):
            raise ValueError("rule match must specify at least one condition")
        if self.merchant_regex:
            re.compile(self.merchant_regex)
        return self


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    match: RuleMatch
    category: str


@dataclass
class TxnFacts:
    institution: str
    merchant_raw: str | None
    merchant_normalized: str | None
    amount: Decimal
    direction: str
    csv_category: str | None


@dataclass
class Categorizer:
    rules: list[Rule] = field(default_factory=list)
    merchant_map: list[tuple[re.Pattern[str], str]] = field(default_factory=list)
    csv_map: dict[str, dict[str, str]] = field(default_factory=dict)

    def rule_category(self, t: TxnFacts) -> str | None:
        text = f"{t.merchant_raw or ''}\n{t.merchant_normalized or ''}"
        for rule in self.rules:
            m = rule.match
            if m.institution and m.institution != t.institution:
                continue
            if m.direction and m.direction != t.direction:
                continue
            if m.amount_range and not (m.amount_range[0] <= t.amount <= m.amount_range[1]):
                continue
            if m.merchant_regex and not re.search(m.merchant_regex, text, re.IGNORECASE):
                continue
            return rule.category
        return None

    def map_category(self, t: TxnFacts) -> str | None:
        text = t.merchant_raw or t.merchant_normalized or ""
        return next((cat for pat, cat in self.merchant_map if pat.search(text)), None)

    def csv_category(self, t: TxnFacts) -> str | None:
        if not t.csv_category:
            return None
        table = self.csv_map.get(t.institution, {})
        if t.csv_category in table:
            return table[t.csv_category]
        prefixes = [(k[:-1], v) for k, v in table.items() if k.endswith("*")]
        return next((v for k, v in prefixes if t.csv_category.startswith(k)), None)

    def categorize(self, t: TxnFacts) -> tuple[str, str] | None:
        """Return (category, source) or None if nothing deterministic matches.

        A merchant-map entry of `Uncategorized` is terminal: it stops the chain so the row is
        left for `fin review` (used for Zelle, whose purpose can't be inferred).
        """
        for source, fn in (
            ("rule", self.rule_category),
            ("map", self.map_category),
            ("csv", self.csv_category),
        ):
            cat = fn(t)
            if cat == UNCATEGORIZED:
                return None
            if cat:
                return cat, source
        return None


def _package_yaml(name: str) -> Any:
    return yaml.safe_load(resources.files("fin.categorize").joinpath(name).read_text())


@lru_cache(maxsize=1)
def _builtin_maps() -> tuple[list[tuple[re.Pattern[str], str]], dict[str, dict[str, str]]]:
    # Left boundary on every alternative so 'MACY' never matches inside 'PHARMACY'.
    mm = [
        (re.compile(r"(?<![A-Za-z])(?:" + e["pattern"] + ")", re.IGNORECASE), e["category"])
        for e in _package_yaml("merchant_map.yaml")
    ]
    return mm, _package_yaml("csv_category_map.yaml")


def load_rules(path: Path) -> list[Rule]:
    if not path.exists():
        return []
    try:
        data = yaml.safe_load(path.read_text()) or {}
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" near line {mark.line + 1}" if mark is not None else ""
        raise ValueError(f"{path} is not valid YAML{where}; fix it or restore a backup") from exc
    try:
        return [Rule.model_validate(r) for r in data.get("rules", [])]
    except ValidationError as exc:
        raise ValueError(f"{path} has an invalid rule: {exc.errors()[0]['msg']}") from exc


def load_categorizer(rules_path: Path) -> Categorizer:
    mm, csv_map = _builtin_maps()
    return Categorizer(rules=load_rules(rules_path), merchant_map=mm, csv_map=csv_map)


def append_rule(path: Path, rule: Rule) -> None:
    data: dict[str, Any] = {"rules": []}
    if path.exists():
        data = yaml.safe_load(path.read_text()) or {"rules": []}
    data.setdefault("rules", [])
    # New rules go first so the most recent correction wins.
    data["rules"].insert(0, rule.model_dump(mode="json", exclude_none=True))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))


def known_categories(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM categories")}


@dataclass
class CategorizeResult:
    changed: int = 0
    by_source: dict[str, int] = field(default_factory=dict)
    uncategorized: int = 0


def facts(row: sqlite3.Row) -> TxnFacts:
    return TxnFacts(
        institution=row["institution"],
        merchant_raw=row["merchant_raw"],
        merchant_normalized=row["merchant_normalized"],
        amount=from_cents(row["amount_cents"]),
        direction=row["direction"],
        csv_category=row["csv_category"],
    )


def categorize_ledger(conn: sqlite3.Connection, cat: Categorizer) -> CategorizeResult:
    valid = known_categories(conn)
    for rule in cat.rules:
        if rule.category not in valid:
            raise ValueError(f"rule category {rule.category!r} is not a known category")
    result = CategorizeResult()
    now = iso(utcnow())
    rows = conn.execute(
        "SELECT * FROM transactions WHERE category_source IS NULL OR category_source != 'manual'"
    ).fetchall()
    with conn:
        for r in rows:
            got = cat.categorize(facts(r))
            if got is None:
                if r["category_source"] == "llm":
                    new: tuple[str, str | None] = (r["category"], "llm")
                else:
                    new = (UNCATEGORIZED, None)
            else:
                new = got
            src = new[1] or "none"
            result.by_source[src] = result.by_source.get(src, 0) + 1
            if new[0] == UNCATEGORIZED:
                result.uncategorized += 1
            if (r["category"], r["category_source"]) != new:
                needs_review = 1 if new[1] == "llm" else 0
                conn.execute(
                    "UPDATE transactions SET category=?, category_source=?, needs_review=?,"
                    " updated_at=? WHERE txn_id=?",
                    (new[0], new[1], needs_review, now, r["txn_id"]),
                )
                result.changed += 1
    return result
