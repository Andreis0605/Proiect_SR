"""Testeaza filtrul si boosterul ReQL pe profilurile demo (Ana, Mihai).

Pentru fiecare profil:
  1. citeste tot catalogul din Recombee (ListItems cu proprietati);
  2. calculeaza in Python ce joburi ar trebui sa treaca (reql.job_matches);
  3. cere de la Recombee joburile care trec filtrul (ListItems cu filter);
  4. compara cele doua multimi: trebuie sa fie identice;
  5. salveaza profilul (SetUserValues) si cere top 10 cu RecommendItemsToUser
     (filter + booster): toate trebuie sa treaca filtrul, iar rolul dorit sa fie in fata.

Rulare (din radacina proiectului):
    python3 -m recombee.test_filters
    python3 -m recombee.test_filters --no-recommend   # doar pasii 1-4, mai putine cereri
"""
from __future__ import annotations

import argparse
import logging
import sys
from collections import Counter

from recombee_api_client.api_requests import ListItems, RecommendItemsToUser, SetUserValues

from recombee.profiles import DEMO_PROFILES
from recombee.recombee_client import JobMatchRecombee
from recombee.reql import build_booster, build_filter, job_matches

PAGE_SIZE = 1_000
TOP_N = 10


def paginate(rc: JobMatchRecombee, **kwargs) -> list:
    out: list = []
    offset = 0
    while True:
        page = rc.send(ListItems(count=PAGE_SIZE, offset=offset, **kwargs))
        out.extend(page)
        if len(page) < PAGE_SIZE:
            return out
        offset += PAGE_SIZE


def fetch_catalog(rc: JobMatchRecombee) -> dict[str, dict]:
    rows = paginate(rc, return_properties=True)
    return {row["itemId"]: row for row in rows}


def why(profile: dict, job: dict) -> str:
    """Motivul scurt pentru care un job trece filtrul (pentru afisare)."""
    where = "tara" if job.get("country") == profile.get("country") else "remote"
    salary = job.get("salary_year")
    pay = "fara salariu" if salary is None else f"{salary:,.0f}"
    return f"{where}, {pay}"


def check_profile(rc: JobMatchRecombee, user_id: str, profile: dict, catalog: dict, recommend: bool) -> bool:
    reql_filter = build_filter(profile)
    booster = build_booster(profile)
    print(f"\n{'=' * 70}\n{user_id}: {profile['target_role']}, {profile['country']}, "
          f"remote={profile['accepts_remote']}, {profile['schedule']}, min {profile['min_salary']}")
    print(f"  filter:  {reql_filter}")
    print(f"  booster: {booster}")

    expected = {item_id for item_id, job in catalog.items() if job_matches(profile, job)}
    got = set(paginate(rc, filter=reql_filter)) if reql_filter else set(catalog)
    ok = expected == got

    print(f"\n  Python: {len(expected)} joburi trec | Recombee: {len(got)} joburi trec "
          f"-> {'IDENTIC' if ok else 'DIFERIT'}")
    for label, ids in (("doar in Python", expected - got), ("doar in Recombee", got - expected)):
        for item_id in sorted(ids)[:5]:
            job = catalog.get(item_id, {})
            print(f"    ! {label}: {item_id} {job.get('title')} | {job.get('country')} | "
                  f"remote={job.get('remote')} | {job.get('schedule')} | {job.get('salary_year')}")

    matched = [catalog[i] for i in expected]
    reasons = Counter(why(profile, job).split(",")[0] for job in matched)
    no_salary = sum(job.get("salary_year") is None for job in matched)
    print(f"  Dintre ele: {dict(reasons)}; fara salariu: {no_salary}; "
          f"cu rolul dorit: {sum(job.get('title_short') == profile['target_role'] for job in matched)}")

    if not recommend:
        return ok

    rc.send(SetUserValues(user_id, {**profile, "is_synthetic": True}, cascade_create=True))
    response = rc.send(RecommendItemsToUser(
        user_id, TOP_N,
        filter=reql_filter, booster=booster,
        return_properties=True, cascade_create=True,
    ))
    recomms = response.get("recomms", [])
    print(f"\n  Top {len(recomms)} Recombee (recommId={response.get('recommId')}):")
    bad = 0
    for rank, rec in enumerate(recomms, 1):
        job = rec.get("values", {})
        passes = job_matches(profile, job)
        bad += not passes
        mark = " " if passes else "!"
        role = "*" if job.get("title_short") == profile["target_role"] else " "
        print(f"   {mark}{rank:>2}. {role} {str(job.get('title'))[:45]:<45} | "
              f"{str(job.get('company'))[:20]:<20} | {why(profile, job)}")
    in_role = sum(rec.get("values", {}).get("title_short") == profile["target_role"] for rec in recomms)
    print(f"  (* = rolul dorit: {in_role}/{len(recomms)}; ! = NU trece filtrul: {bad})")
    if len(recomms) < min(TOP_N, len(expected)):
        print(f"  ! Recombee a intors doar {len(recomms)} rezultate, desi {len(expected)} trec filtrul.")
    return ok and bad == 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--no-recommend", action="store_true", help="fara SetUserValues / RecommendItemsToUser")
    parser.add_argument("--profile", choices=sorted(DEMO_PROFILES), help="doar un profil")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("recombee").setLevel(logging.WARNING)  # fara mesajele de lot

    rc = JobMatchRecombee()
    catalog = fetch_catalog(rc)
    print(f"Catalog in Recombee: {len(catalog)} joburi.")
    if not catalog:
        print("Catalogul e gol. Ruleaza intai: python3 -m recombee.load_catalog --raw 2000")
        return 1

    profiles = {args.profile: DEMO_PROFILES[args.profile]} if args.profile else DEMO_PROFILES
    results = {uid: check_profile(rc, uid, p, catalog, not args.no_recommend) for uid, p in profiles.items()}

    print(f"\n{'=' * 70}")
    for uid, ok in results.items():
        print(f"  {uid}: {'OK' if ok else 'PROBLEME'}")
    print(f"Consum luna aceasta: {rc.usage.current()}")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
