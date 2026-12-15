"""Teste pentru completarea profilului (cold start).

Rulare: python3 -m pytest
"""
from scoring.cold_start import complete_profile, load_categories


def test_few_skills_are_completed():
    p = complete_profile({"target_role": "Data Analyst", "skills": ["excel"]})
    assert len(p["skills"]) == 5
    assert p["skills"][0] == "excel"
    assert "sql" in p["added_skills"]


def test_enough_skills_unchanged():
    skills = ["python", "r", "sql", "pandas", "scikit-learn"]
    p = complete_profile({"target_role": "Data Scientist", "skills": skills})
    assert p["skills"] == skills
    assert p["added_skills"] == []


def test_no_duplicates_and_synonyms():
    p = complete_profile({"target_role": "Data Analyst", "skills": ["PowerBI", "power bi"]})
    assert p["skills"].count("power bi") == 1
    assert len(set(p["skills"])) == len(p["skills"])


def test_same_category_preferred():
    # ML Engineer cu pytorch: primeste si alte biblioteci de ML
    p = complete_profile({"target_role": "Machine Learning Engineer", "skills": ["pytorch"]})
    cats = load_categories()
    assert any(cats.get(s) == "libraries" for s in p["added_skills"])


def test_without_role_uses_global_frequency():
    p = complete_profile({"target_role": None, "skills": []})
    assert len(p["skills"]) == 5
    assert "sql" in p["skills"]


def test_other_fields_kept():
    p = complete_profile({"target_role": "Data Engineer", "skills": ["aws"], "country": "Romania"})
    assert p["country"] == "Romania"
