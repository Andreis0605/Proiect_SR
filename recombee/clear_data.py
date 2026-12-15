"""Sterge itemii (joburile) si utilizatorii din Recombee, dar PASTREAZA schema.

Folosit dupa testele din Etapa 1, ca sa ramana baza goala inainte de incarcarea
subsetului curatat. Nu folosim ResetDatabase, pentru ca acela sterge si
proprietatile (schema). Stergerea unui item/utilizator sterge si interactiunile lui.

Rulare (din radacina proiectului):
    python3 -m recombee.clear_data              # arata ce s-ar sterge si cere confirmare
    python3 -m recombee.clear_data --users-only # doar utilizatorii
    python3 -m recombee.clear_data --items-only # doar joburile
"""
from __future__ import annotations

import argparse
import logging
import sys

from recombee_api_client.api_requests import DeleteItem, DeleteUser, ListItems, ListUsers

from recombee.recombee_client import JobMatchRecombee

PAGE_SIZE = 1_000


def list_all(rc: JobMatchRecombee, request_cls) -> list[str]:
    """Aduna toate ID-urile, pagina cu pagina (intai listam, apoi stergem)."""
    ids: list[str] = []
    offset = 0
    while True:
        page = rc.send(request_cls(count=PAGE_SIZE, offset=offset))
        ids.extend(page)
        if len(page) < PAGE_SIZE:
            return ids
        offset += PAGE_SIZE


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--items-only", action="store_true")
    group.add_argument("--users-only", action="store_true")
    parser.add_argument("--yes", action="store_true", help="nu mai cere confirmare")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    rc = JobMatchRecombee()

    items = [] if args.users_only else list_all(rc, ListItems)
    users = [] if args.items_only else list_all(rc, ListUsers)

    print(f"Baza de date: {rc.db_id}")
    print(f"De sters: {len(items)} joburi, {len(users)} utilizatori (schema ramane).")
    print(f"Cost estimat: ~{len(items) + len(users)} cereri.")
    if not items and not users:
        print("Nu e nimic de sters.")
        return 0

    if not args.yes:
        answer = input(f"Scrie numele bazei ({rc.db_id}) ca sa confirmi: ").strip()
        if answer != rc.db_id:
            print("Anulat. Nu am sters nimic.")
            return 1

    reqs = [DeleteItem(i) for i in items] + [DeleteUser(u) for u in users]
    # 404 = deja sters (de ex. la o rulare repetata) -> nu e eroare
    res = rc.send_batch(reqs, chunk_size=500, ignore_codes={404})
    print(f"\nSterse: {res.ok}, deja lipsa: {res.ignored}, erori: {res.failed}")

    left_items = 0 if args.users_only else len(rc.send(ListItems(count=10)))
    left_users = 0 if args.items_only else len(rc.send(ListUsers(count=10)))
    print(f"Ramase dupa stergere: {left_items} joburi, {left_users} utilizatori.")
    print(f"Consum luna aceasta: {rc.usage.current()}")
    return 1 if res.failed or left_items or left_users else 0


if __name__ == "__main__":
    sys.exit(main())
