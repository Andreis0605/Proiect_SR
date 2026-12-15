"""Filtrul si boosterul ReQL pentru JobMatch.

Filtrul e construit in Python din profilul candidatului (nu cu context_user),
ca sa poata fi folosit si cu ListItems / SearchItems si ca sa fie usor de testat.

Un job trece filtrul daca:
  1. e in tara candidatului SAU (e remote SI candidatul accepta remote);
  2. are cel putin unul dintre tipurile de program alese de candidat;
  3. salariul e cel putin cel minim SAU salariul lipseste.
Orice conditie pentru care profilul nu are valoare (ex. fara salariu minim) e sarita.

`job_matches` face exact acelasi lucru in Python; testele verifica ca
Recombee si Python dau acelasi rezultat.

Formatul profilului (stabilit cu Matei):
    {"target_role": str, "skills": list[str], "country": str,
     "accepts_remote": bool, "schedule": list[str], "min_salary": float}
"""
from __future__ import annotations

import json
import math
from typing import Any, Mapping

ROLE_BOOST = 2


def quote(value: Any) -> str:
    """Sir ReQL intre ghilimele duble, cu escape pentru ghilimele si backslash."""
    return json.dumps(str(value), ensure_ascii=False)


def _min_salary(profile: Mapping[str, Any]) -> float | None:
    value = profile.get("min_salary")
    if value is None or (isinstance(value, float) and math.isnan(value)) or value <= 0:
        return None
    return float(value)


def build_filter(profile: Mapping[str, Any]) -> str | None:
    clauses: list[str] = []

    location = []
    if profile.get("country"):
        location.append(f"'country' == {quote(profile['country'])}")
    if profile.get("accepts_remote"):
        location.append("'remote' == true")
    if location:
        clauses.append("(" + " or ".join(location) + ")")

    schedules = sorted(set(profile.get("schedule") or []))
    if schedules:
        clauses.append("(" + " or ".join(f"{quote(s)} in 'schedule'" for s in schedules) + ")")

    min_salary = _min_salary(profile)
    if min_salary is not None:
        clauses.append(f"('salary_year' == null or 'salary_year' >= {min_salary})")

    return " and ".join(clauses) or None


def build_booster(profile: Mapping[str, Any], boost: float = ROLE_BOOST) -> str | None:
    role = profile.get("target_role")
    if not role:
        return None
    return f"if 'title_short' == {quote(role)} then {boost} else 1"


def job_matches(profile: Mapping[str, Any], job: Mapping[str, Any]) -> bool:
    """Varianta Python a lui build_filter, pentru teste si pentru verificari locale."""
    location_ok = True
    if profile.get("country") or profile.get("accepts_remote"):
        in_country = bool(profile.get("country")) and job.get("country") == profile.get("country")
        remote_ok = bool(profile.get("accepts_remote")) and job.get("remote") is True
        location_ok = in_country or remote_ok

    schedules = set(profile.get("schedule") or [])
    schedule_ok = not schedules or bool(schedules & set(job.get("schedule") or []))

    min_salary = _min_salary(profile)
    salary = job.get("salary_year")
    salary_ok = min_salary is None or salary is None or float(salary) >= min_salary

    return location_ok and schedule_ok and salary_ok
