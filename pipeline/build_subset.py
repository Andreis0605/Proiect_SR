"""IDF pe tot setul curatat, subsetul de 19.000 de joburi pentru Recombee si setul de test.

Scrie in data/: idf.json, subset_recombee.parquet, test_set.parquet.

    python3 -m pipeline.build_subset
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"

SUBSET_SIZE = 19_000
# tarile din demo: Romania intra toata, din Germania luam o parte
DEMO_COUNTRIES = {"Romania": None, "Germany": 1_500}
TEST_PER_ROLE = 50
SEED = 42

# coloanele cerute de recombee/load_catalog.py
SUBSET_COLUMNS = [
    "item_id", "title", "title_short", "company", "country", "remote", "schedule",
    "salary_year", "skills", "has_skills", "posted_at",
]


def compute_idf(jobs: pd.DataFrame) -> dict:
    # idf(s) = log(N / df(s)), N = joburi cu competente
    with_skills = jobs[jobs["has_skills"]]
    n = len(with_skills)
    df = Counter(s for skills in with_skills["skills"] for s in skills)
    idf = {s: round(math.log(n / c), 6) for s, c in sorted(df.items(), key=lambda x: -x[1])}
    return {"n_jobs": n, "idf": idf}


def role_quotas(pool: pd.DataFrame, total: int) -> dict[str, int]:
    # proportional cu radical din numarul de joburi, ca rolurile mici sa nu dispara
    counts = pool["title_short"].value_counts()
    weights = np.sqrt(counts)
    raw = weights / weights.sum() * total
    quotas = raw.astype(int)
    # ce ramane dupa rotunjire merge la rolurile cu cea mai mare parte zecimala
    for role in (raw - quotas).sort_values(ascending=False).index[: total - quotas.sum()]:
        quotas[role] += 1
    return {r: int(min(q, counts[r])) for r, q in quotas.items()}


def stratified(pool: pd.DataFrame, n: int, seed: int) -> pd.DataFrame:
    # in cadrul unui rol, fiecare tara primeste o parte proportionala
    if n >= len(pool):
        return pool
    frac = n / len(pool)
    picked = pool.groupby("country", group_keys=False).sample(frac=frac, random_state=seed)
    rest = pool.drop(index=picked.index)
    if len(picked) < n:
        picked = pd.concat([picked, rest.sample(n=n - len(picked), random_state=seed)])
    return picked.sample(n=n, random_state=seed) if len(picked) > n else picked


def build_subset(jobs: pd.DataFrame, size: int, seed: int) -> pd.DataFrame:
    pool = jobs[jobs["has_skills"] & (jobs["schedule"].str.len() > 0) & jobs["country"].notna()]

    demo_parts = []
    for country, cap in DEMO_COUNTRIES.items():
        part = pool[pool["country"] == country]
        if cap is not None and len(part) > cap:
            part = part.groupby("title_short", group_keys=False).sample(frac=cap / len(part), random_state=seed)
        demo_parts.append(part)
    demo = pd.concat(demo_parts)

    rest = pool.drop(index=demo.index)
    rest = rest[~rest["country"].isin(DEMO_COUNTRIES)]
    quotas = role_quotas(rest, size - len(demo))
    parts = [stratified(rest[rest["title_short"] == role], q, seed) for role, q in quotas.items()]

    subset = pd.concat([demo, *parts])
    return subset.sort_values("posted_at", ascending=False).reset_index(drop=True)


def build_test_set(subset: pd.DataFrame, per_role: int, seed: int) -> pd.DataFrame:
    test = subset.groupby("title_short", group_keys=False).sample(n=per_role, random_state=seed)
    return test.reset_index(drop=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--size", type=int, default=SUBSET_SIZE)
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()

    jobs = pd.read_parquet(DATA_DIR / "jobs_clean.parquet")

    idf = compute_idf(jobs)
    (DATA_DIR / "idf.json").write_text(json.dumps(idf, indent=1), encoding="utf-8")

    subset = build_subset(jobs, args.size, args.seed)
    assert subset["item_id"].is_unique
    subset[SUBSET_COLUMNS].to_parquet(DATA_DIR / "subset_recombee.parquet", index=False)

    test = build_test_set(subset, TEST_PER_ROLE, args.seed)
    test[SUBSET_COLUMNS].to_parquet(DATA_DIR / "test_set.parquet", index=False)

    print(f"IDF: {len(idf['idf'])} competente, N = {idf['n_jobs']:,}")
    for s in ["sql", "python", "excel", "tableau", "spark", "airflow", "dbt" if "dbt" in idf["idf"] else "kafka"]:
        print(f"  {s:<10} {idf['idf'][s]:.2f}")
    print(f"\nSubset: {len(subset):,} joburi")
    print(subset["title_short"].value_counts().to_string())
    print(f"\nTari: {subset['country'].nunique()}; Romania {(subset['country'] == 'Romania').sum():,}, "
          f"Germania {(subset['country'] == 'Germany').sum():,}")
    print(f"Remote: {subset['remote'].sum():,}; cu salariu: {subset['salary_year'].notna().sum():,}")
    print(f"\nSet de test: {len(test)} joburi ({TEST_PER_ROLE} pe rol)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
