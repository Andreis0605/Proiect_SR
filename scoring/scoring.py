"""Scorul local: cat de bine se potriveste un job cu profilul candidatului.

S_local = 0.65 * S_skill + 0.25 * S_titlu + 0.10 * S_atribute
S_skill = F1 intre acoperire (cat din ce cere jobul ai) si relevanta (cat din ce ai foloseste jobul),
          ambele ponderate cu IDF

Initial S_skill era 0.7 * acoperire + 0.3 * Jaccard, dar asa ieseau primele joburile care cer
doar 1-2 competente comune (ex. python, sql), pentru ca au acoperire 100% pentru oricine.
"""
from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

from pipeline.skills import canonical

IDF_FILE = Path(__file__).resolve().parent.parent / "data" / "idf.json"

W_SKILL, W_TITLE, W_ATTR = 0.65, 0.25, 0.10
# un titlu asemanator nu trebuie sa bata rolul exact
TITLE_PARTIAL_MAX = 0.8


@lru_cache(maxsize=1)
def load_idf(path: str = str(IDF_FILE)) -> dict[str, float]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)["idf"]


def _as_list(value: Any) -> list:
    # din Recombee vin liste, din parquet vin array-uri numpy
    if value is None or isinstance(value, str):
        return [value] if value else []
    if isinstance(value, float):
        return []
    return list(value)


def _skills(value: Any) -> set[str]:
    return {canonical(s) for s in _as_list(value) if str(s).strip()}


def _missing(value: Any) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))


def _words(text: Any) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def skill_score(user: set[str], job: set[str], idf: Mapping[str, float]) -> dict[str, float]:
    # o competenta necunoscuta e tratata ca una rara
    default = max(idf.values()) if idf else 1.0
    weight = {s: idf.get(s, default) for s in user | job}
    common = sum(weight[s] for s in user & job)
    coverage = common / sum(weight[s] for s in job)
    relevance = common / sum(weight[s] for s in user) if user else 0.0
    f1 = 2 * coverage * relevance / (coverage + relevance) if common else 0.0
    jaccard = len(user & job) / len(user | job)
    return {"skill": f1, "coverage": coverage, "relevance": relevance, "jaccard": jaccard}


def title_score(target_role: Any, job: Mapping[str, Any]) -> float:
    if not target_role:
        return 0.0
    if str(job.get("title_short") or "").strip().lower() == str(target_role).strip().lower():
        return 1.0
    role = _words(target_role)
    title = _words(job.get("title_short")) | _words(job.get("title"))
    if not role:
        return 0.0
    return TITLE_PARTIAL_MAX * len(role & title) / len(role)


def attribute_score(profile: Mapping[str, Any], job: Mapping[str, Any]) -> float:
    # tara / remote
    if not profile.get("country"):
        location = 1.0
    elif job.get("country") == profile.get("country"):
        location = 1.0
    else:
        location = 1.0 if (bool(job.get("remote")) and bool(profile.get("accepts_remote"))) else 0.0

    # program
    wanted = set(_as_list(profile.get("schedule")))
    offered = set(_as_list(job.get("schedule")))
    if not wanted:
        schedule = 1.0
    elif not offered:
        schedule = 0.5
    else:
        schedule = 1.0 if wanted & offered else 0.0

    # salariu (lipseste la majoritatea joburilor)
    min_salary = profile.get("min_salary")
    salary = job.get("salary_year")
    if _missing(min_salary) or not min_salary:
        pay = 1.0
    elif _missing(salary):
        pay = 0.5
    else:
        pay = 1.0 if float(salary) >= float(min_salary) else 0.0

    return (location + schedule + pay) / 3


def score_local(profile: Mapping[str, Any], job: Mapping[str, Any],
                idf: Mapping[str, float] | None = None) -> dict[str, Any]:
    idf = load_idf() if idf is None else idf
    user_skills = _skills(profile.get("skills"))
    job_skills = _skills(job.get("skills"))

    s_title = title_score(profile.get("target_role"), job)
    s_attr = attribute_score(profile, job)

    # joburile fara competente se potrivesc doar dupa titlu (si atribute)
    if not job_skills:
        return {
            "score": W_TITLE * s_title + W_ATTR * s_attr,
            "matched": 0, "total": 0, "missing": [], "no_skills": True,
            "parts": {"skill": 0.0, "coverage": 0.0, "relevance": 0.0, "jaccard": 0.0,
                      "title": s_title, "attributes": s_attr},
        }

    skill = skill_score(user_skills, job_skills, idf)
    missing = sorted(job_skills - user_skills, key=lambda s: (-idf.get(s, 0.0), s))
    return {
        "score": W_SKILL * skill["skill"] + W_TITLE * s_title + W_ATTR * s_attr,
        "matched": len(user_skills & job_skills),
        "total": len(job_skills),
        "missing": missing,
        "no_skills": False,
        "parts": {**skill, "title": s_title, "attributes": s_attr},
    }
