"""Competente: sinonime, categorii si citirea din CSV."""
from __future__ import annotations

import ast
from typing import Any

# verificate manual pe toata lista de competente
SYNONYMS: dict[str, str] = {
    "powerbi": "power bi",
    "msaccess": "ms access",
    "visualbasic": "visual basic",
    "rubyon rails": "ruby on rails",
    "asp.netcore": "asp.net core",
    "huggingface": "hugging face",
    "sqlserver": "sql server",
    "golang": "go",
    "no-sql": "nosql",
    "mongo": "mongodb",
    "node": "node.js",
    "angular.js": "angular",
    "react.js": "react",
    "vue.js": "vue",
}

# categoriile vin din coloana job_type_skills
CATEGORY_NAMES: dict[str, str] = {
    "programming": "programming",
    "analyst_tools": "bi_analyst_tools",
    "cloud": "cloud",
    "libraries": "libraries",
    "databases": "databases",
    "webframeworks": "web_frameworks",
    "os": "os",
    "async": "collaboration",
    "sync": "collaboration",
    "other": "devops_other",
}

# unde categoria din set nu era buna
CATEGORY_OVERRIDES: dict[str, str] = {
    "oracle": "databases",
    "mongodb": "databases",
    "nosql": "databases",
    "sql": "programming",
    "sas": "bi_analyst_tools",
}

MIN_SKILL_FREQ = 5


def canonical(skill: Any) -> str:
    s = str(skill).strip().lower()
    return SYNONYMS.get(s, s)


def parse_skill_list(raw: Any) -> list[str]:
    # "['python', 'sql']" -> ["python", "sql"]
    if raw is None or (isinstance(raw, float) and raw != raw):
        return []
    if isinstance(raw, str):
        try:
            raw = ast.literal_eval(raw)
        except (ValueError, SyntaxError):
            return []
    out = {canonical(s) for s in raw if str(s).strip()}
    return sorted(out)


def parse_skill_types(raw: Any) -> dict[str, str]:
    # "{'cloud': ['aws']}" -> {"aws": "cloud"}
    if raw is None or (isinstance(raw, float) and raw != raw):
        return {}
    try:
        data = ast.literal_eval(raw) if isinstance(raw, str) else raw
    except (ValueError, SyntaxError):
        return {}
    return {canonical(s): cat for cat, skills in data.items() for s in skills}
