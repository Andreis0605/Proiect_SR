"""Date pentru aplicatie: roluri, vocabular de competente, tari, joburi noi.

Vocabularul de competente vine, in ordinea asta, din:
  1. data/skills_vocab.csv (Matei), coloana `skill` / `competenta` / prima coloana;
  2. competentele din catalogul incarcat in Recombee, dupa frecventa;
  3. o lista scurta scrisa manual.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from recombee.recommender import RankedJob

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VOCAB_FILE = PROJECT_ROOT / "data" / "skills_vocab.csv"

# cele 10 categorii din data_jobs (job_title_short)
ROLES = [
    "Data Analyst", "Data Scientist", "Data Engineer",
    "Senior Data Analyst", "Senior Data Scientist", "Senior Data Engineer",
    "Business Analyst", "Software Engineer", "Machine Learning Engineer", "Cloud Engineer",
]
SCHEDULES = ["Full-time", "Part-time", "Contractor", "Internship"]

FALLBACK_SKILLS = [
    "sql", "python", "excel", "tableau", "power bi", "r", "aws", "azure", "gcp", "spark",
    "snowflake", "databricks", "airflow", "kafka", "docker", "kubernetes", "git", "java",
    "scala", "pandas", "numpy", "scikit-learn", "tensorflow", "pytorch", "looker", "sas",
    "oracle", "sql server", "postgresql", "mongodb", "hadoop", "linux", "go", "javascript",
]


def skills_vocab(catalog: list[dict[str, Any]]) -> list[str]:
    if VOCAB_FILE.exists():
        import pandas as pd

        df = pd.read_csv(VOCAB_FILE)
        column = next((c for c in ("skill", "competenta") if c in df.columns), df.columns[0])
        vocab = df[column].dropna().astype(str).str.strip().str.lower()
        return list(dict.fromkeys(v for v in vocab if v))

    counts = Counter(s for job in catalog for s in job.get("skills") or [])
    if counts:
        return [skill for skill, _ in counts.most_common()]
    return FALLBACK_SKILLS


def countries(catalog: list[dict[str, Any]]) -> list[str]:
    return sorted({job["country"] for job in catalog if job.get("country")})


def to_datetime(value: Any) -> datetime | None:
    """Recombee poate intoarce timestamp-ul ca numar (unix) sau ca text ISO."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def newest_jobs(catalog: list[dict[str, Any]], country: str | None, n: int = 10) -> list[RankedJob]:
    """Cele mai noi joburi dintr-o tara, din catalogul deja citit (fara cereri in plus)."""
    jobs = [job for job in catalog if not country or job.get("country") == country]
    min_date = datetime.min.replace(tzinfo=timezone.utc)
    jobs.sort(key=lambda job: to_datetime(job.get("posted_at")) or min_date, reverse=True)
    return [
        RankedJob(job["itemId"], {k: v for k, v in job.items() if k != "itemId"}, rank, None)
        for rank, job in enumerate(jobs[:n], 1)
    ]
