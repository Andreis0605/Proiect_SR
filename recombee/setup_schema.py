"""Creeaza proprietatile itemilor (joburi) si ale utilizatorilor in Recombee.

Scriptul e idempotent: daca o proprietate exista deja (409), e ignorata.
La final listeaza schema din Recombee si verifica tipurile.

Rulare (din radacina proiectului):
    python3 -m recombee.setup_schema
"""
from __future__ import annotations

import logging
import sys

from recombee_api_client.api_requests import (
    AddItemProperty,
    AddUserProperty,
    ListItemProperties,
    ListUserProperties,
)

from recombee.recombee_client import JobMatchRecombee

ITEM_PROPERTIES: dict[str, str] = {
    "title": "string",
    "title_short": "string",
    "company": "string",
    "country": "string",
    "remote": "boolean",
    "schedule": "set",
    "salary_year": "double",      # poate fi null
    "skills": "set",
    "has_skills": "boolean",
    "posted_at": "timestamp",
}

USER_PROPERTIES: dict[str, str] = {
    "target_role": "string",
    "skills": "set",
    "country": "string",
    "accepts_remote": "boolean",
    "schedule": "set",
    "min_salary": "double",
    "is_synthetic": "boolean",
}


def check_schema(kind: str, expected: dict[str, str], actual: list[dict]) -> bool:
    actual_types = {p["name"]: p["type"] for p in actual}
    ok = True
    print(f"\n{kind}:")
    for name, typ in expected.items():
        got = actual_types.get(name)
        status = "OK" if got == typ else ("LIPSA" if got is None else f"TIP GRESIT ({got})")
        ok &= got == typ
        print(f"  {name:<15} {typ:<10} {status}")
    extra = set(actual_types) - set(expected)
    if extra:
        print(f"  (proprietati in plus in Recombee: {', '.join(sorted(extra))})")
    return ok


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    rc = JobMatchRecombee()
    print(f"Baza de date: {rc.db_id}")

    reqs = [AddItemProperty(n, t) for n, t in ITEM_PROPERTIES.items()]
    reqs += [AddUserProperty(n, t) for n, t in USER_PROPERTIES.items()]
    res = rc.send_batch(reqs, ignore_codes={409})
    print(f"Proprietati create: {res.ok}, existau deja: {res.ignored}, erori: {res.failed}")

    items_ok = check_schema("Itemi (joburi)", ITEM_PROPERTIES, rc.send(ListItemProperties()))
    users_ok = check_schema("Utilizatori", USER_PROPERTIES, rc.send(ListUserProperties()))

    print(f"\nConsum luna aceasta: {rc.usage.current()}")
    if not (items_ok and users_ok and res.failed == 0):
        print("\nSchema NU e completa. Vezi mesajele de mai sus.")
        return 1
    print("\nSchema e gata.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
