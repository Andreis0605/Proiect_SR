"""Cold start: completarea profilului cand utilizatorul da prea putine competente."""
from __future__ import annotations

import csv
import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

from pipeline.skills import canonical

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
ROLE_SKILLS_FILE = DATA_DIR / "role_skills.json"
VOCAB_FILE = DATA_DIR / "skills_vocab.csv"

MIN_SKILLS = 5
SAME_CATEGORY_BONUS = 2.0


@lru_cache(maxsize=1)
def load_role_skills() -> dict[str, dict[str, float]]:
    # rol -> {competenta: ce parte din joburile rolului o cer}
    with open(ROLE_SKILLS_FILE, encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def load_categories() -> dict[str, str]:
    with open(VOCAB_FILE, encoding="utf-8") as f:
        return {row["skill"]: row["category"] for row in csv.DictReader(f)}


@lru_cache(maxsize=1)
def load_global_freq() -> dict[str, float]:
    with open(VOCAB_FILE, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    top = max(int(r["frequency"]) for r in rows)
    return {r["skill"]: int(r["frequency"]) / top for r in rows}


def suggest_skills(role: str | None, skills: list[str], n: int) -> list[str]:
    """Competentele cele mai frecvente pentru rol, cu prioritate cele din aceleasi categorii."""
    categories = load_categories()
    mine = {categories.get(s) for s in skills}
    base = load_role_skills().get(role or "") or load_global_freq()
    scored = []
    for skill, share in base.items():
        if skill in skills:
            continue
        bonus = SAME_CATEGORY_BONUS if categories.get(skill) in mine else 1.0
        scored.append((share * bonus, skill))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [s for _, s in scored[:n]]


def complete_profile(profile: Mapping[str, Any], min_skills: int = MIN_SKILLS) -> dict[str, Any]:
    """Daca profilul are sub min_skills competente, adauga cele mai probabile.

    Competentele adaugate sunt si in `added_skills`, ca aplicatia sa le poata arata separat.
    """
    skills = list(dict.fromkeys(canonical(s) for s in profile.get("skills") or [] if str(s).strip()))
    added = []
    if len(skills) < min_skills:
        added = suggest_skills(profile.get("target_role"), skills, min_skills - len(skills))
    return {**profile, "skills": skills + added, "added_skills": added}
