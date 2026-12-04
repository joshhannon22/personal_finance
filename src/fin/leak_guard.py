"""Pre-commit leak guard: refuse commits that add Josh's real personal data to the repo.

The block list is built at commit time from the local, gitignored data (never written into the
repo): account digits from alert emails, Zelle counterparties, the employer on payroll deposits,
the card-holder name on alert emails, personal rules in data/rules.yaml, and any extra terms in
data/leak_denylist.txt (one per line). Only lines *added* by the staged diff are checked, and
files under data/ and secrets/ are ignored (they are gitignored anyway).

Install: `fin leak-guard --install` (sets git core.hooksPath=.githooks). Two hooks run it:
pre-commit (staged diff) and commit-msg (the message, minus the Co-Authored-By trailer).
Bypass in an emergency: `git commit --no-verify`.
"""

from __future__ import annotations

import re
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

MIN_TERM_LEN = 5
# Generic words that may appear in personal rules but are fine in code.
_GENERIC = {
    "ASSOC",
    "ASSOCIATES",
    "PAYMENTS",
    "PAYMENT",
    "PURCHASE",
    "SERVICES",
    "SERVICE",
    "CLOUD",
    "GOOGLE",
    "AMERICAS",
    "PAYROLL",
    "STREET",
    "AVENUE",
    "CREDIT",
    "DEBIT",
}


@dataclass(frozen=True)
class Term:
    pattern: re.Pattern[str]
    label: str  # shown to the user (masked)


def _mask(text: str) -> str:
    return text[:2] + "*" * max(1, len(text) - 3) + text[-1:] if len(text) > 3 else "***"


def _literal(text: str) -> Term | None:
    t = " ".join(text.split())
    if len(re.sub(r"[^A-Za-z0-9]", "", t)) < 4:
        return None
    body = r"\s+".join(re.escape(w) for w in t.split())
    return Term(re.compile(rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])", re.IGNORECASE), _mask(t))


def _rule_terms(rules_path: Path) -> list[Term]:
    if not rules_path.exists():
        return []
    try:
        data = yaml.safe_load(rules_path.read_text()) or {}
    except yaml.YAMLError:
        return []
    out = []
    for r in data.get("rules", []):
        rx = (r.get("match") or {}).get("merchant_regex") or ""
        letters = re.sub(r"\\[sbdwSBDW]|[^A-Za-z0-9]", "", rx)
        words = [
            w
            for w in re.findall(r"[A-Za-z]{3,}", re.sub(r"\\[sbdwSBDW]", " ", rx))
            if w.upper() not in _GENERIC
        ]
        if len(letters) >= MIN_TERM_LEN and words:
            try:
                out.append(Term(re.compile(rx, re.IGNORECASE), _mask(" ".join(words))))
            except re.error:
                continue
    return out


def _db_terms(db_path: Path) -> list[Term]:
    if not db_path.exists():
        return []
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    terms: list[Term] = []
    try:
        for (hint,) in conn.execute(
            "SELECT DISTINCT account_hint FROM alert_transactions WHERE account_hint IS NOT NULL"
        ):
            if len(hint) >= 4:
                terms.append(Term(re.compile(rf"(?<!\d){re.escape(hint)}(?!\d)"), _mask(hint)))
        for (raw,) in conn.execute(
            "SELECT DISTINCT merchant_raw FROM transactions WHERE merchant_raw LIKE 'ZEL%'"
        ):
            name = re.sub(r"^(?:ZELLE|ZEL)\s+(?:TO|FROM)\s+", "", raw.upper()).strip()
            if (t := _literal(name)) is not None:
                terms.append(t)
        for (raw,) in conn.execute(
            "SELECT DISTINCT merchant_raw FROM transactions WHERE merchant_raw LIKE '%PAYROLL%'"
        ):
            employer = raw.upper().split("PAYROLL")[0].strip()
            if (t := _literal(employer)) is not None:
                terms.append(t)
        for (body,) in conn.execute(
            "SELECT body_text FROM raw_emails WHERE body_text LIKE '%Dear %' LIMIT 50"
        ):
            m = re.search(r"Dear ([A-Z][A-Za-z.' -]{3,40}),", body or "")
            if m and (t := _literal(m.group(1))) is not None:
                terms.append(t)
    except sqlite3.Error:
        pass
    finally:
        conn.close()
    return terms


def load_terms(home: Path) -> list[Term]:
    terms = _db_terms(home / "data" / "fin.db") + _rule_terms(home / "data" / "rules.yaml")
    extra = home / "data" / "leak_denylist.txt"
    if extra.exists():
        for line in extra.read_text().splitlines():
            if line.strip() and not line.startswith("#") and (t := _literal(line.strip())):
                terms.append(t)
    unique: dict[str, Term] = {t.pattern.pattern: t for t in terms}
    return list(unique.values())


def added_lines(diff: str) -> list[tuple[str, str]]:
    """(file, line) for every added line in a unified diff, skipping data/ and secrets/."""
    out, current = [], ""
    for line in diff.splitlines():
        if line.startswith("+++ "):
            current = line[6:] if line.startswith("+++ b/") else line[4:]
        elif (
            line.startswith("+")
            and not line.startswith("+++")
            and not current.startswith(("data/", "secrets/"))
        ):
            out.append((current, line[1:]))
    return out


def scan(diff: str, terms: list[Term]) -> list[tuple[str, str]]:
    hits = []
    for file, line in added_lines(diff):
        for t in terms:
            if t.pattern.search(line):
                hits.append((file, t.label))
    return hits


def main(argv: list[str] | None = None) -> int:
    """No args: check the staged diff. `--message FILE`: check a commit message."""
    argv = list(sys.argv[1:] if argv is None else argv)
    home = Path.cwd()
    if argv[:1] == ["--message"] and len(argv) == 2:
        text = Path(argv[1]).read_text()
        lines = "\n".join("+" + ln for ln in text.splitlines() if not ln.startswith("#"))
        diff = f"+++ b/COMMIT_MESSAGE\n{lines}"
    else:
        diff = subprocess.run(
            ["git", "diff", "--cached", "-U0", "--no-color"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
    hits = scan(diff, load_terms(home))
    if not hits:
        return 0
    print(
        "leak-guard: staged changes contain personal data from your local finance data:",
        file=sys.stderr,
    )
    for file, label in sorted(set(hits)):
        print(f"  {file}: {label}", file=sys.stderr)
    print(
        "Replace it with synthetic values (see CLAUDE.md), or bypass with "
        "`git commit --no-verify` if you're sure.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
