"""Evaluarea offline pe setul de test.

Pentru fiecare job din setul de test facem un profil din competentele lui (scoatem 20-40%,
adaugam 1-2 in plus) si verificam daca jobul original apare in top 10.

    python3 -m eval.evaluate                 # cere candidatii de la Recombee (~500 de recomandari)
    python3 -m eval.evaluate --cached        # foloseste raspunsurile Recombee salvate

Scrie in eval/: results.md, results_by_role.csv, recombee_candidates.json si graficele.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from pipeline.synthetic import passes_filter, to_jobs
from recombee.fallback_scoring import score_local as jaccard_score
from recombee.reql import build_booster, build_filter
from scoring.scoring import score_local

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
EVAL_DIR = Path(__file__).resolve().parent
CACHE_FILE = EVAL_DIR / "recombee_candidates.json"

K = 10
N_CANDIDATES = 200
SEED = 42

METHODS = {
    "newest": "Cele mai noi din tara",
    "role": "Doar filtrul pe rol",
    "jaccard": "Jaccard simplu",
    "local": "S_local (scorul nostru)",
    "recombee": "Recombee singur",
    "system": "Recombee + S_local (sistemul)",
    "hybrid": "Hibrid cu alfa = 0.5",
}


# --------------------------------------------------------------------------- #
# Profilurile de test
# --------------------------------------------------------------------------- #
def make_profiles(test: pd.DataFrame, role_skills: dict, rng) -> list[tuple[dict, str]]:
    out = []
    for job in test.to_dict("records"):
        skills = list(job["skills"])
        n_remove = min(round(len(skills) * rng.uniform(0.2, 0.4)), len(skills) - 1)
        keep = list(rng.choice(skills, size=len(skills) - n_remove, replace=False))

        extra = [s for s in role_skills[job["title_short"]] if s not in skills]
        w = np.array([role_skills[job["title_short"]][s] for s in extra])
        keep += list(rng.choice(extra, size=int(rng.integers(1, 3)), replace=False, p=w / w.sum()))

        profile = {
            "target_role": job["title_short"],
            "skills": sorted(keep),
            "country": job["country"],
            "accepts_remote": bool(rng.random() < 0.5),
            "schedule": list(job["schedule"]),
            "min_salary": 0.0,
        }
        out.append((profile, job["item_id"]))
    return out


# --------------------------------------------------------------------------- #
# Candidatii Recombee
# --------------------------------------------------------------------------- #
def recombee_candidates(profiles: list[tuple[dict, str]]) -> list[list[str]]:
    from recombee_api_client.api_requests import DeleteUser, RecommendItemsToUser

    from recombee.recombee_client import JobMatchRecombee

    rc = JobMatchRecombee()
    # cate un utilizator nou per profil (fara interactiuni), sters la final
    users = [f"eval-{i:04d}" for i in range(len(profiles))]
    reqs = [RecommendItemsToUser(u, N_CANDIDATES, filter=build_filter(p), booster=build_booster(p),
                                 cascade_create=True)
            for u, (p, _) in zip(users, profiles)]
    try:
        res = rc.send_batch(reqs, chunk_size=100)
    finally:
        rc.send_batch([DeleteUser(u) for u in users], chunk_size=1000, ignore_codes=[404])
    if res.failed:
        raise SystemExit(f"{res.failed} cereri Recombee au esuat")
    return [[r["id"] for r in resp["json"]["recomms"]] for resp in res.responses]


# --------------------------------------------------------------------------- #
# Ordonarea pentru fiecare metoda
# --------------------------------------------------------------------------- #
def rank_local(profile: dict, candidates: list[dict], method: str) -> list[str]:
    # la egalitate castiga jobul mai nou
    jobs = sorted(candidates, key=lambda j: j["posted_at"], reverse=True)
    if method == "newest":
        return [j["item_id"] for j in jobs]
    if method == "role":
        return [j["item_id"] for j in sorted(jobs, key=lambda j: j["title_short"] != profile["target_role"])]
    fn = jaccard_score if method == "jaccard" else score_local
    return [j["item_id"] for j in sorted(jobs, key=lambda j: -fn(profile, j)["score"])]


def rank_recombee(profile: dict, ids: list[str], by_id: dict, method: str, alpha: float = 0.5) -> list[str]:
    if method == "recombee":
        return ids
    local = [score_local(profile, by_id[i])["score"] for i in ids]
    if method == "system":
        order = sorted(range(len(ids)), key=lambda k: (-local[k], k))
    else:
        # scorul Recombee din pozitie, normalizat min-max in [0, 1]
        n = max(len(ids) - 1, 1)
        rec = [1 - k / n for k in range(len(ids))]
        order = sorted(range(len(ids)), key=lambda k: (-(alpha * local[k] + (1 - alpha) * rec[k]), k))
    return [ids[k] for k in order]


# --------------------------------------------------------------------------- #
# Metrici
# --------------------------------------------------------------------------- #
def metrics_for(ranking: list[str], target: str) -> dict:
    top = ranking[:K]
    if target not in top:
        return {"hr": 0.0, "mrr": 0.0, "ndcg": 0.0}
    rank = top.index(target) + 1
    return {"hr": 1.0, "mrr": 1 / rank, "ndcg": 1 / math.log2(rank + 1)}


def evaluate(profiles, jobs, cands_recombee) -> tuple[pd.DataFrame, dict]:
    by_id = {j["item_id"]: j for j in jobs}
    rows, tops = [], {m: [] for m in METHODS}
    for i, (profile, target) in enumerate(profiles):
        candidates = [j for j in jobs if passes_filter(profile, j)]
        for m in METHODS:
            if m in ("recombee", "system", "hybrid"):
                ranking = rank_recombee(profile, cands_recombee[i], by_id, m)
            else:
                ranking = rank_local(profile, candidates, m)
            tops[m].append(ranking[:K])
            rows.append({"profile": i, "role": profile["target_role"], "method": m,
                         **metrics_for(ranking, target)})
    return pd.DataFrame(rows), tops


def long_tail(tops: dict, popular: set, n_items: int) -> pd.DataFrame:
    rows = []
    for m, lists in tops.items():
        items = [i for top in lists for i in top]
        rows.append({
            "method": m,
            "coverage": len(set(items)) / n_items,
            "tail_share": sum(i not in popular for i in items) / max(len(items), 1),
        })
    return pd.DataFrame(rows).set_index("method")


# --------------------------------------------------------------------------- #
# Rezultate
# --------------------------------------------------------------------------- #
def write_results(summary: pd.DataFrame, by_role: pd.DataFrame, recall: float, alpha_rows: list, path: Path):
    lines = [
        "# Rezultatele evaluarii offline",
        "",
        "Generat de `python3 -m eval.evaluate`. 500 de profiluri de test (50 pe rol), seed 42.",
        "Profil = competentele jobului, cu 20-40% scoase si 1-2 adaugate. Relevant = jobul original.",
        "",
        "| Metoda | HR@10 | MRR@10 | NDCG@10 | Acoperire catalog | Din coada lunga |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for m, r in summary.iterrows():
        lines.append(f"| {METHODS[m]} | {r.hr:.3f} | {r.mrr:.3f} | {r.ndcg:.3f} | "
                     f"{r.coverage:.1%} | {r.tail_share:.1%} |")
    lines += [
        "",
        f"Jobul cautat e printre cei {N_CANDIDATES} de candidati Recombee in **{recall:.1%}** din cazuri "
        "(limita de sus pentru metodele bazate pe Recombee).",
        "",
        "Coada lunga = joburile fara nicio interactiune (cele cu interactiuni sunt \"populare\").",
        "",
        "## Alfa (hibrid)",
        "",
        "`scor = alfa * S_local + (1 - alfa) * S_recombee`, `alfa = 1 / (1 + n / 10)`, n = interactiuni.",
        "",
        "| n | alfa | HR@10 | NDCG@10 |",
        "|---:|---:|---:|---:|",
    ]
    lines += [f"| {n} | {a:.2f} | {hr:.3f} | {nd:.3f} |" for n, a, hr, nd in alpha_rows]
    lines += ["", "## HR@10 pe rol", "", "| Rol | " + " | ".join(METHODS[m] for m in by_role.columns) + " |",
              "|---|" + "---:|" * len(by_role.columns)]
    lines += [f"| {role} | " + " | ".join(f"{v:.2f}" for v in r) + " |" for role, r in by_role.iterrows()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def plot(summary: pd.DataFrame, by_role: pd.DataFrame):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    blue, orange, ink, muted, grid = "#257de0", "#f47230", "#191919", "#666666", "#e6e6e6"
    plt.rcParams.update({"font.size": 10, "text.color": ink, "axes.labelcolor": muted,
                         "xtick.color": muted, "ytick.color": ink, "axes.edgecolor": grid})

    # 1. metricile pe metoda
    order = list(summary.sort_values("ndcg").index)
    labels = [METHODS[m] for m in order]
    fig, axes = plt.subplots(1, 3, figsize=(12, 4), sharey=True)
    for ax, (col, title) in zip(axes, [("hr", "HR@10"), ("mrr", "MRR@10"), ("ndcg", "NDCG@10")]):
        vals = summary.loc[order, col]
        ax.barh(labels, vals, color=blue, height=0.6)
        for y, v in enumerate(vals):
            ax.text(v + 0.01, y, f"{v:.2f}", va="center", fontsize=9, color=ink)
        ax.set_title(title, loc="left", fontsize=11, color=ink)
        ax.set_xlim(0, 1.05)
        ax.grid(axis="x", color=grid, linewidth=0.8)
        ax.set_axisbelow(True)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.tick_params(axis="y", length=0)
    fig.suptitle("Evaluare offline: jobul original in top 10 (500 de profiluri de test)",
                 x=0.01, ha="left", fontsize=12, color=ink)
    fig.tight_layout()
    fig.savefig(EVAL_DIR / "metrics_by_method.png", dpi=150)
    plt.close(fig)

    # 2. HR@10 pe rol: scorul nostru vs sistemul complet
    roles = list(by_role.sort_values("local").index)
    y = np.arange(len(roles))
    fig, ax = plt.subplots(figsize=(9, 5.5))
    h = 0.38
    ax.barh(y + h / 2, by_role.loc[roles, "local"], height=h - 0.03, color=blue, label=METHODS["local"])
    ax.barh(y - h / 2, by_role.loc[roles, "system"], height=h - 0.03, color=orange, label=METHODS["system"])
    ax.set_yticks(y, roles)
    ax.set_xlim(0, 1.05)
    ax.set_xlabel("HR@10")
    ax.grid(axis="x", color=grid, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.tick_params(axis="y", length=0)
    ax.legend(frameon=False, loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2)
    ax.set_title("HR@10 pe rol", loc="left", fontsize=12, color=ink, pad=28)
    fig.tight_layout()
    fig.savefig(EVAL_DIR / "hr_by_role.png", dpi=150)
    plt.close(fig)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cached", action="store_true", help="foloseste eval/recombee_candidates.json")
    args = parser.parse_args()
    rng = np.random.default_rng(SEED)

    subset = pd.read_parquet(DATA_DIR / "subset_recombee.parquet")
    jobs = to_jobs(subset)
    test = pd.read_parquet(DATA_DIR / "test_set.parquet")
    role_skills = json.loads((DATA_DIR / "role_skills.json").read_text(encoding="utf-8"))
    profiles = make_profiles(test, role_skills, rng)

    if args.cached:
        cands = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    else:
        cands = recombee_candidates(profiles)
        CACHE_FILE.write_text(json.dumps(cands), encoding="utf-8")

    results, tops = evaluate(profiles, jobs, cands)
    popular = set(pd.read_parquet(DATA_DIR / "synthetic_interactions.parquet")["item_id"])
    summary = results.groupby("method")[["hr", "mrr", "ndcg"]].mean().join(long_tail(tops, popular, len(jobs)))
    summary = summary.loc[list(METHODS)]
    by_role = results.pivot_table(index="role", columns="method", values="hr").loc[:, list(METHODS)]
    recall = float(np.mean([t in c for (_, t), c in zip(profiles, cands)]))

    # efectul lui alfa, pentru n = 0, 10, 30 interactiuni
    by_id = {j["item_id"]: j for j in jobs}
    alpha_rows = []
    for n in (0, 10, 30):
        a = 1 / (1 + n / 10)
        m = [metrics_for(rank_recombee(p, c, by_id, "hybrid", a), t) for (p, t), c in zip(profiles, cands)]
        alpha_rows.append((n, a, np.mean([x["hr"] for x in m]), np.mean([x["ndcg"] for x in m])))

    write_results(summary, by_role, recall, alpha_rows, EVAL_DIR / "results.md")
    by_role.rename(columns=METHODS).to_csv(EVAL_DIR / "results_by_role.csv")
    plot(summary, by_role)

    print(summary.rename(index=METHODS).round(3).to_string())
    print(f"\nJobul cautat e in cei {N_CANDIDATES} de candidati Recombee: {recall:.1%}")
    for n, a, hr, nd in alpha_rows:
        print(f"n = {n:>2}, alfa = {a:.2f}: HR@10 = {hr:.3f}, NDCG@10 = {nd:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
