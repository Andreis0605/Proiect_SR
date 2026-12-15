"""Scor local PROVIZORIU, pana e gata scoring/scoring.py de la Matei.

Are aceeasi semnatura si acelasi format de rezultat ca score_local al lui Matei,
ca sa poata fi inlocuit fara alte schimbari:

    score_local(profil: dict, job: dict) -> {
        "score":     float in [0, 1],
        "matched":   int,        # cate competente ale jobului are candidatul ("Ai X ...")
        "total":     int,        # cate competente cere jobul ("... din Y")
        "missing":   list[str],  # competentele lipsa (la Matei: ordonate dupa IDF)
        "no_skills": bool,       # jobul nu are competente -> potrivit doar dupa titlu
    }

`profil` are formatul stabilit (target_role, skills, country, accepts_remote, schedule,
min_salary), iar `job` are proprietatile itemului din Recombee (title, title_short,
skills, ...), exact cum vin din RecommendItemsToUser(return_properties=True).

Aici: Jaccard simplu pe competente, lipsa ordonate alfabetic, joburile fara competente
primesc 0.
"""
from __future__ import annotations

from typing import Any, Mapping


def _skills(values: Any) -> set[str]:
    return {str(s).strip().lower() for s in (values or []) if str(s).strip()}


def score_local(profile: Mapping[str, Any], job: Mapping[str, Any]) -> dict[str, Any]:
    user_skills = _skills(profile.get("skills"))
    job_skills = _skills(job.get("skills"))

    if not job_skills:
        return {"score": 0.0, "matched": 0, "total": 0, "missing": [], "no_skills": True}

    common = user_skills & job_skills
    return {
        "score": len(common) / len(user_skills | job_skills),
        "matched": len(common),
        "total": len(job_skills),
        "missing": sorted(job_skills - user_skills),
        "no_skills": False,
    }
