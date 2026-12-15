"""Demo pentru MVP-ul din Etapa 3, pe profilurile Ana si Mihai.

Pentru fiecare profil: salveaza profilul, cere 200 de candidati de la Recombee,
ii reordoneaza dupa scorul local si afiseaza top 10 cu "Ai X din Y" si competentele lipsa.
Verifica si conditia "Gata cand": top 10 reordonat, fiecare job are lista competentelor lipsa,
toate trec filtrul.

Cu --interact trimite cateva interactiuni (cu recommId) pe primul profil
si cere din nou recomandarile.

Rulare (din radacina proiectului):
    python3 -m recombee.demo_mvp
    python3 -m recombee.demo_mvp --profile demo-ana --interact
    python3 -m recombee.demo_mvp --fake-score      # forteaza scorul provizoriu
"""
from __future__ import annotations

import argparse
import logging
import sys

from recombee.profiles import DEMO_PROFILES
from recombee.recombee_client import JobMatchRecombee
from recombee.recommender import (
    N_CANDIDATES,
    TOP_K,
    Recommendations,
    get_scorer,
    log_interaction,
    recommend,
    save_profile,
)
from recombee.reql import job_matches

# (pozitia in top 10, actiunea) trimise cu --interact
DEMO_ACTIONS = [(1, "view"), (1, "bookmark"), (2, "view"), (2, "apply"), (3, "like"), (-1, "dislike")]


def show(recs: Recommendations, profile: dict) -> None:
    print(f"  scor local: {recs.scorer} | candidati Recombee: {recs.n_candidates} | "
          f"recommId: {recs.recomm_id}")
    for pos, job in enumerate(recs.jobs, 1):
        v = job.values
        where = "remote" if v.get("remote") else v.get("country")
        role = "*" if v.get("title_short") == profile["target_role"] else " "
        print(f"  {pos:>2}. {role} {job.score:>4.0%}  {str(v.get('title'))[:42]:<42} | "
              f"{str(v.get('company'))[:18]:<18} | {str(where)[:14]:<14} | Recombee #{job.recombee_rank}")
        if job.local.get("no_skills"):
            print("        (jobul nu are competente; potrivit doar dupa titlu)")
        else:
            missing = ", ".join(job.missing[:6]) + (" ..." if len(job.missing) > 6 else "")
            print(f"        Ai {job.local['matched']} din {job.local['total']} competente. "
                  f"Iti lipsesc: {missing or '-'}")


def check(recs: Recommendations, profile: dict) -> list[str]:
    """Conditia 'Gata cand' din Etapa 3. Intoarce lista de probleme."""
    problems = []
    expected = min(TOP_K, recs.n_candidates)
    if len(recs.jobs) != expected:
        problems.append(f"top are {len(recs.jobs)} joburi, asteptat {expected}")
    scores = [job.final for job in recs.jobs]
    if scores != sorted(scores, reverse=True):
        problems.append("top-ul nu e ordonat dupa scorul final")
    for job in recs.jobs:
        if not isinstance(job.local.get("missing"), list):
            problems.append(f"{job.item_id} nu are lista de competente lipsa")
        if not job_matches(profile, job.values):
            problems.append(f"{job.item_id} nu trece filtrul")
    if recs.n_candidates == 0:
        problems.append("Recombee nu a intors niciun candidat")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", choices=sorted(DEMO_PROFILES), help="doar un profil")
    parser.add_argument("--interact", action="store_true", help="trimite interactiuni demo pe primul profil")
    parser.add_argument("--fake-score", action="store_true", help="foloseste scorul provizoriu Jaccard")
    parser.add_argument("--candidates", type=int, default=N_CANDIDATES)
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    rc = JobMatchRecombee()
    score_fn, scorer_name = get_scorer(force_fallback=args.fake_score)

    profiles = {args.profile: DEMO_PROFILES[args.profile]} if args.profile else DEMO_PROFILES
    all_ok = True
    for user_id, profile in profiles.items():
        print(f"\n{'=' * 100}\n{user_id}: {profile['target_role']} | {profile['country']} | "
              f"remote={profile['accepts_remote']} | competente: {', '.join(profile['skills'])}")
        save_profile(rc, user_id, profile, is_synthetic=True)
        recs = recommend(rc, user_id, profile, n_candidates=args.candidates,
                         score_fn=score_fn, scorer_name=scorer_name)
        show(recs, profile)

        moved_up = sum(job.recombee_rank > TOP_K for job in recs.jobs)
        print(f"\n  Reordonare: {moved_up} din {len(recs.jobs)} joburi nu erau in top {TOP_K} Recombee.")
        problems = check(recs, profile)
        all_ok &= not problems
        print("  Verificare: OK" if not problems else "  Verificare: PROBLEME")
        for p in problems:
            print(f"    ! {p}")

        if args.interact and recs.jobs:
            print("\n  Interactiuni trimise:")
            for pos, action in DEMO_ACTIONS:
                if pos > len(recs.jobs):
                    continue
                job = recs.jobs[pos - 1] if pos > 0 else recs.jobs[pos]
                log_interaction(rc, user_id, job.item_id, action, recs.recomm_id)
                print(f"    {action:<8} -> {job.values.get('title')} ({job.item_id})")

            after = recommend(rc, user_id, profile, n_candidates=args.candidates,
                              score_fn=score_fn, scorer_name=scorer_name)
            before_ids = [j.item_id for j in recs.jobs]
            after_ids = [j.item_id for j in after.jobs]
            print(f"\n  Dupa interactiuni (recommId nou: {after.recomm_id}):")
            show(after, profile)
            print(f"  Au iesit din top: {len(set(before_ids) - set(after_ids))}, "
                  f"au intrat: {len(set(after_ids) - set(before_ids))}, "
                  f"ordinea s-a schimbat: {before_ids != after_ids}")
            args.interact = False  # doar pe primul profil

    print(f"\n{'=' * 100}\n{'Etapa 3: OK' if all_ok else 'Etapa 3: PROBLEME'}")
    print(f"Consum luna aceasta: {rc.usage.current()}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
