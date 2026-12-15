"""Profilurile din scenariile demo (slide-ul cu cazuri concrete).

ATENTIE: valorile sunt provizorii. Actualizeaza-le dupa slide-ul cu Ana si Mihai.
Ana e aleasa ca sa testeze ramura "remote" si joburile fara salariu,
Mihai ca sa testeze filtrul strict pe tara (fara remote) si salariul minim.
"""
from __future__ import annotations

DEMO_PROFILES: dict[str, dict] = {
    "demo-ana": {
        "target_role": "Data Analyst",
        "skills": ["sql", "excel", "python", "tableau", "power bi"],
        "country": "Romania",
        "accepts_remote": True,
        "schedule": ["Full-time"],
        "min_salary": 30000.0,
    },
    "demo-mihai": {
        "target_role": "Data Engineer",
        "skills": ["python", "sql", "spark", "aws", "airflow", "kafka"],
        "country": "Germany",
        "accepts_remote": False,
        "schedule": ["Full-time", "Contractor"],
        "min_salary": 60000.0,
    },
}
