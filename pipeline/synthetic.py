"""Date pentru cold start: competentele tipice pe rol, persona sintetice si interactiuni sintetice.

Scrie in data/: role_skills.json, personas.parquet, synthetic_interactions.parquet.

    python3 -m pipeline.synthetic            # doar genereaza fisierele
    python3 -m pipeline.synthetic --upload   # si le trimite in Recombee

Interactiunile sunt generate pe baza scorului local, deci nu dovedesc singure ca sistemul merge.
Joburile din setul de test nu primesc interactiuni.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from scoring.scoring import score_local

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"

N_PERSONAS = 300
SEED = 42
TOP_ROLE_SKILLS = 40
MIN_CANDIDATES = 30

SCHEDULE_CHOICES = [(["Full-time"], 0.85), (["Full-time", "Contractor"], 0.08),
                    (["Internship"], 0.04), (["Part-time"], 0.03)]
SALARY_CHOICES = [(0.0, 0.6), (30_000.0, 0.1), (50_000.0, 0.15), (70_000.0, 0.1), (90_000.0, 0.05)]


def build_role_skills(jobs: pd.DataFrame) -> dict[str, dict[str, float]]:
    out = {}
    for role, group in jobs[jobs["has_skills"]].groupby("title_short"):
        counts = Counter(s for skills in group["skills"] for s in skills)
        out[role] = {s: round(c / len(group), 4) for s, c in counts.most_common(TOP_ROLE_SKILLS)}
    return out


def _pick(rng, choices):
    values, probs = zip(*choices)
    return values[rng.choice(len(values), p=probs)]


def to_jobs(subset: pd.DataFrame) -> list[dict]:
    jobs = []
    for r in subset.to_dict("records"):
        r["skills"] = list(r["skills"])
        r["schedule"] = list(r["schedule"])
        r["remote"] = bool(r["remote"])
        r["salary_year"] = None if math.isnan(r["salary_year"]) else float(r["salary_year"])
        jobs.append(r)
    return jobs


def passes_filter(p: dict, job: dict) -> bool:
    # acelasi filtru ca recombee/reql.py
    location = job["country"] == p["country"] or (job["remote"] and p["accepts_remote"])
    schedule = bool(set(p["schedule"]) & set(job["schedule"]))
    salary = not p["min_salary"] or job["salary_year"] is None or job["salary_year"] >= p["min_salary"]
    return location and schedule and salary


def make_personas(jobs: list[dict], role_skills: dict, n: int, rng) -> list[dict]:
    roles = Counter(j["title_short"] for j in jobs)
    role_names = sorted(roles)
    role_p = np.array([roles[r] for r in role_names], dtype=float)
    role_p /= role_p.sum()

    personas = []
    while len(personas) < n:
        role = role_names[rng.choice(len(role_names), p=role_p)]

        # tara dupa cum sunt distribuite joburile rolului
        countries = Counter(j["country"] for j in jobs if j["title_short"] == role)
        names = [c for c, k in countries.items() if k >= 10]
        weights = np.array([countries[c] for c in names], dtype=float)
        country = names[rng.choice(len(names), p=weights / weights.sum())]

        # competentele: cele tipice rolului, cu probabilitate dupa cat de des apar
        top = role_skills[role]
        names_s = list(top)
        w = np.array([top[s] for s in names_s])
        k = int(rng.integers(3, 9))
        skills = list(rng.choice(names_s, size=k, replace=False, p=w / w.sum()))

        p = {
            "user_id": f"synth-{len(personas) + 1:04d}",
            "target_role": role,
            "skills": sorted(skills),
            "country": country,
            "accepts_remote": bool(rng.random() < 0.5),
            "schedule": list(_pick(rng, SCHEDULE_CHOICES)),
            "min_salary": float(_pick(rng, SALARY_CHOICES)),
            "is_synthetic": True,
        }
        if sum(passes_filter(p, j) for j in jobs) >= MIN_CANDIDATES:
            personas.append(p)
    return personas


def make_interactions(personas: list[dict], jobs: list[dict], rng) -> list[dict]:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    rows = []
    for p in personas:
        candidates = [j for j in jobs if passes_filter(p, j)]
        scored = sorted(((score_local(p, j)["score"], j["item_id"]) for j in candidates), reverse=True)[:100]
        scores = np.array([s for s, _ in scored])
        ids = [i for _, i in scored]

        # vizualizari: mai probabile la joburile cu scor mare
        weights = scores ** 4
        n_views = min(len(ids), int(rng.integers(5, 16)))
        viewed = rng.choice(len(ids), size=n_views, replace=False, p=weights / weights.sum())

        t = now - timedelta(days=float(rng.uniform(1, 30)))
        for idx in viewed:
            item, score = ids[idx], float(scores[idx])
            t += timedelta(minutes=float(rng.uniform(1, 20)))
            rows.append({"user_id": p["user_id"], "item_id": item, "type": "view", "timestamp": t})
            if rng.random() < 0.5 * score:
                t += timedelta(minutes=1)
                rows.append({"user_id": p["user_id"], "item_id": item, "type": "bookmark", "timestamp": t})
                if rng.random() < 0.5 * score:
                    t += timedelta(minutes=5)
                    rows.append({"user_id": p["user_id"], "item_id": item, "type": "apply", "timestamp": t})
    return rows


def upload(personas: pd.DataFrame, interactions: pd.DataFrame) -> int:
    from recombee_api_client.api_requests import AddBookmark, AddDetailView, AddPurchase, SetUserValues

    from recombee.recombee_client import JobMatchRecombee
    from recombee.recommender import profile_values

    kinds = {"view": AddDetailView, "bookmark": AddBookmark, "apply": AddPurchase}
    reqs = [SetUserValues(p["user_id"], profile_values(p, is_synthetic=True), cascade_create=True)
            for p in personas.to_dict("records")]
    reqs += [kinds[r.type](r.user_id, r.item_id, timestamp=r.timestamp.isoformat(), cascade_create=False)
             for r in interactions.itertuples()]

    rc = JobMatchRecombee()
    res = rc.send_batch(reqs, chunk_size=1000)
    print(f"Trimise: {res.ok}, erori: {res.failed}")
    print(f"Consum luna aceasta: {rc.usage.current()}")
    return 1 if res.failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--n", type=int, default=N_PERSONAS)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--upload", action="store_true", help="trimite persona si interactiunile in Recombee")
    args = parser.parse_args()
    rng = np.random.default_rng(args.seed)

    clean_file = DATA_DIR / "jobs_clean.parquet"
    if clean_file.exists():
        role_skills = build_role_skills(pd.read_parquet(clean_file, columns=["title_short", "skills", "has_skills"]))
        (DATA_DIR / "role_skills.json").write_text(json.dumps(role_skills, indent=1), encoding="utf-8")
    else:
        role_skills = json.loads((DATA_DIR / "role_skills.json").read_text(encoding="utf-8"))

    subset = pd.read_parquet(DATA_DIR / "subset_recombee.parquet")
    test_ids = set(pd.read_parquet(DATA_DIR / "test_set.parquet", columns=["item_id"])["item_id"])
    jobs = to_jobs(subset[~subset["item_id"].isin(test_ids)])

    personas = make_personas(jobs, role_skills, args.n, rng)
    interactions = make_interactions(personas, jobs, rng)

    personas_df = pd.DataFrame(personas)
    inter_df = pd.DataFrame(interactions)
    personas_df.to_parquet(DATA_DIR / "personas.parquet", index=False)
    inter_df.to_parquet(DATA_DIR / "synthetic_interactions.parquet", index=False)

    print(f"Persona: {len(personas_df)}")
    print(personas_df["target_role"].value_counts().to_string())
    print(f"Tari: {personas_df['country'].nunique()} (top: {personas_df['country'].value_counts().head(5).to_dict()})")
    print(f"\nInteractiuni: {len(inter_df)} -> {inter_df['type'].value_counts().to_dict()}")
    print(f"Joburi atinse: {inter_df['item_id'].nunique()}")
    print(f"Cost estimat in Recombee: ~{len(personas_df) + len(inter_df)} cereri")

    if args.upload:
        return upload(personas_df, inter_df)
    return 0


if __name__ == "__main__":
    sys.exit(main())
