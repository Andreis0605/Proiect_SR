"""Verificarea Etapei 5: alfa, combinarea scorurilor si stergerea profilului (GDPR).

  1. alfa = 1 / (1 + n / 10) da 1 la n = 0, 0.5 la n = 10, 0.25 la n = 30 (fara cereri);
  2. top 10 pentru Ana cu n = 0 / 10 / 30, pe ACEIASI 200 de candidati (o cerere):
     arata cum se muta greutatea de la profil spre Recombee ("Ana dupa o saptamana");
  3. get_recombee_scores (pentru evaluarea lui Matei): 200 de scoruri in [0, 1] (o cerere);
  4. GDPR: creeaza un utilizator temporar, o interactiune, il sterge si verifica ca a
     disparut si din Recombee, si din evidenta locala (~10 cereri).

Rulare (din radacina proiectului):
    python3 -m recombee.demo_stage5
    python3 -m recombee.demo_stage5 --skip-gdpr
"""
from __future__ import annotations

import argparse
import logging
import math
import sys
import time
import uuid

from recombee_api_client.api_requests import GetUserValues
from recombee_api_client.exceptions import ResponseException

from recombee.profiles import DEMO_PROFILES
from recombee.recombee_client import JobMatchRecombee
from recombee.recommender import (
    NOVELTY_WEIGHT,
    TOP_K,
    alpha_for,
    count_interactions,
    delete_user_data,
    fetch_candidates,
    get_recombee_scores,
    get_scorer,
    log_interaction,
    rerank,
    save_profile,
)
from recombee.user_store import UserStore

EXPECTED_ALPHA = {0: 1.0, 10: 0.5, 30: 0.25}


def check_alpha() -> list[str]:
    print("1. alfa = 1 / (1 + n / 10)")
    problems = []
    for n, expected in EXPECTED_ALPHA.items():
        got = alpha_for(n)
        ok = math.isclose(got, expected)
        problems += [] if ok else [f"alfa({n}) = {got}, asteptat {expected}"]
        print(f"   n = {n:>2}: alfa = {got:.2f} (asteptat {expected:.2f}) {'OK' if ok else 'GRESIT'}")
    return problems


def show_alpha_effect(rc: JobMatchRecombee, user_id: str) -> list[str]:
    profile = DEMO_PROFILES[user_id]
    score_fn, scorer_name = get_scorer()
    response, _, _ = fetch_candidates(rc, user_id, profile)
    recomms = response.get("recomms", [])
    print(f"\n2. Top {TOP_K} pentru {user_id} pe aceiasi {len(recomms)} candidati ({scorer_name})")
    if not recomms:
        return ["Recombee nu a intors candidati"]

    tops = {}
    for n in EXPECTED_ALPHA:
        alpha = alpha_for(n)
        jobs = rerank(recomms, profile, score_fn, TOP_K, alpha, NOVELTY_WEIGHT)
        tops[n] = [job.item_id for job in jobs]
        print(f"\n   n = {n}, alfa = {alpha:.2f}")
        print(f"   {'#':>3} {'final':>6} {'S_local':>7} {'S_rec':>6} {'nou':>4}  titlu (Recombee #)")
        for pos, job in enumerate(jobs, 1):
            print(f"   {pos:>3} {job.final:>6.2f} {job.score:>7.2f} {job.s_recombee:>6.2f} {job.novelty:>4.2f}  "
                  f"{str(job.values.get('title'))[:45]} (#{job.recombee_rank})")

    median_rank = {n: sorted(recomms_rank(recomms, ids))[len(ids) // 2] for n, ids in tops.items()}
    print(f"\n   Comune cu top-ul de la n = 0: n = 10 -> {len(set(tops[0]) & set(tops[10]))}/{TOP_K}, "
          f"n = 30 -> {len(set(tops[0]) & set(tops[30]))}/{TOP_K}")
    print(f"   Pozitia mediana in lista Recombee: " +
          ", ".join(f"n = {n} -> #{r}" for n, r in median_rank.items()))
    print("   (cu cat n creste, top-ul vine mai de sus din lista Recombee)")
    return []


def recomms_rank(recomms: list[dict], ids: list[str]) -> list[int]:
    position = {rec["id"]: k + 1 for k, rec in enumerate(recomms)}
    return [position[i] for i in ids]


def check_recombee_scores(rc: JobMatchRecombee, user_id: str) -> list[str]:
    scores = get_recombee_scores(user_id, DEMO_PROFILES[user_id], rc=rc)
    values = list(scores.values())
    print(f"\n3. get_recombee_scores({user_id!r}): {len(values)} scoruri", end="")
    if not values:
        print()
        return ["get_recombee_scores nu a intors nimic"]
    print(f", intre {min(values):.2f} si {max(values):.2f}")
    ok = math.isclose(max(values), 1.0) and (len(values) == 1 or math.isclose(min(values), 0.0))
    return [] if ok else ["scorurile Recombee nu sunt normalizate in [0, 1]"]


def user_exists(rc: JobMatchRecombee, user_id: str) -> bool:
    try:
        rc.send(GetUserValues(user_id))
        return True
    except ResponseException as exc:
        if getattr(exc, "status_code", None) == 404:
            return False
        raise


def check_gdpr(rc: JobMatchRecombee, item_id: str) -> list[str]:
    store = UserStore()
    user_id = f"gdpr-check-{uuid.uuid4().hex[:6]}"
    profile = DEMO_PROFILES["demo-ana"]
    print(f"\n4. GDPR cu utilizatorul temporar {user_id}")

    save_profile(rc, user_id, profile, is_synthetic=True)
    store.save_profile(user_id, profile)
    log_interaction(rc, user_id, item_id, "view")
    store.add_interaction(user_id)
    before = (user_exists(rc, user_id), count_interactions(rc, user_id), store.get(user_id) is not None)
    print(f"   inainte: in Recombee = {before[0]}, interactiuni = {before[1]}, local = {before[2]}")

    result = delete_user_data(rc, user_id, store)
    print(f"   stergere: {result}")

    after = (True, None, None)
    for _ in range(5):          # stergerea poate ajunge cu mica intarziere
        after = (user_exists(rc, user_id), count_interactions(rc, user_id), UserStore().get(user_id) is not None)
        if not after[0] and after[1] == 0:
            break
        time.sleep(2)
    print(f"   dupa:    in Recombee = {after[0]}, interactiuni = {after[1]}, local = {after[2]}")

    problems = []
    if not before[0] or not before[2]:
        problems.append("utilizatorul temporar nu a fost creat corect")
    if after[0] or after[1] or after[2]:
        problems.append("utilizatorul nu a fost sters complet")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--user", default="demo-ana", choices=sorted(DEMO_PROFILES))
    parser.add_argument("--skip-gdpr", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")

    problems = check_alpha()
    rc = JobMatchRecombee()
    problems += show_alpha_effect(rc, args.user)
    problems += check_recombee_scores(rc, args.user)
    if not args.skip_gdpr:
        any_item = next(iter(get_recombee_scores(args.user, DEMO_PROFILES[args.user], n_candidates=1, rc=rc)), None)
        problems += check_gdpr(rc, any_item) if any_item else ["nu am gasit un job pentru testul GDPR"]

    print(f"\n{'=' * 70}")
    for p in problems:
        print(f"! {p}")
    print("Etapa 5: OK" if not problems else "Etapa 5: PROBLEME")
    print(f"Consum luna aceasta (local): {rc.usage.current()}")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
