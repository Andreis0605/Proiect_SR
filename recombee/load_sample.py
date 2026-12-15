"""Incarca un esantion BRUT de joburi in Recombee si il citeste inapoi.

E doar pentru testarea schemei si a clientului (Etapa 1), inainte sa fie gata
datele curatate de Matei. Curatarea aici e minima, cat sa treaca de tipuri.

Rulare (din radacina proiectului):
    python3 -m recombee.load_sample --dry-run          # doar arata ce s-ar trimite
    python3 -m recombee.load_sample --n 300            # incarca 300 de joburi
    python3 -m recombee.load_sample --csv data/data_jobs.csv --n 300
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import logging
import math
import random
import re
import sys
from typing import Any

import pandas as pd
from recombee_api_client.api_requests import (
    GetItemValues,
    GetUserValues,
    SetItemValues,
    SetUserValues,
)

from recombee.recombee_client import JobMatchRecombee

HF_DATASET = "lukebarousse/data_jobs"
HOURS_PER_YEAR = 2080
TEST_USER_ID = "test-user-ana"


# --------------------------------------------------------------------------- #
# Citirea esantionului
# --------------------------------------------------------------------------- #
def load_raw_sample(n: int, seed: int, csv_path: str | None) -> pd.DataFrame:
    if csv_path:
        df = pd.read_csv(csv_path)
        return df.sample(n=min(n, len(df)), random_state=seed).reset_index(drop=True)

    # Streaming: nu descarca tot setul (~786k randuri), doar cat trebuie.
    from datasets import load_dataset

    ds = load_dataset(HF_DATASET, split="train", streaming=True)
    ds = ds.shuffle(seed=seed, buffer_size=10_000).take(n)
    return pd.DataFrame(list(ds))


# --------------------------------------------------------------------------- #
# Conversia unui rand in valorile unui item Recombee
# --------------------------------------------------------------------------- #
def _clean(value: Any) -> Any:
    """NaN / None / sir gol -> None."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return value


def make_job_id(title: str, company: str, location: str, posted: str) -> str:
    """ID stabil: job-<hash>. Aceeasi formula trebuie folosita si de Matei."""
    key = "|".join(str(x or "").strip().lower() for x in (title, company, location, posted))
    return "job-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def parse_skills(raw: Any) -> list[str]:
    raw = _clean(raw)
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        items = raw
    else:
        try:
            items = ast.literal_eval(raw)
        except (ValueError, SyntaxError):
            return []
    return sorted({str(s).strip().lower() for s in items if str(s).strip()})


def parse_schedule(raw: Any) -> list[str]:
    raw = _clean(raw)
    if raw is None:
        return []
    parts = re.split(r",|\band\b", str(raw))
    return sorted({p.strip() for p in parts if p.strip()})


def parse_salary(row: pd.Series) -> float | None:
    year = _clean(row.get("salary_year_avg"))
    if year is not None:
        return float(year)
    hour = _clean(row.get("salary_hour_avg"))
    if hour is not None:
        return float(hour) * HOURS_PER_YEAR
    return None


def parse_timestamp(raw: Any) -> float | None:
    raw = _clean(raw)
    if raw is None:
        return None
    ts = pd.to_datetime(raw, utc=True, errors="coerce")
    return None if pd.isna(ts) else ts.timestamp()


def row_to_item(row: pd.Series) -> tuple[str, dict[str, Any]] | None:
    title = _clean(row.get("job_title"))
    if title is None:
        return None
    company = _clean(row.get("company_name")) or "Necunoscut"
    skills = parse_skills(row.get("job_skills"))

    item_id = make_job_id(title, company, row.get("job_location"), row.get("job_posted_date"))
    values = {
        "title": str(title),
        "title_short": _clean(row.get("job_title_short")),
        "company": str(company),
        "country": _clean(row.get("job_country")),
        "remote": bool(_clean(row.get("job_work_from_home")) or False),
        "schedule": parse_schedule(row.get("job_schedule_type")),
        "salary_year": parse_salary(row),
        "skills": skills,
        "has_skills": len(skills) > 0,
        "posted_at": parse_timestamp(row.get("job_posted_date")),
    }
    return item_id, values


def build_items(df: pd.DataFrame) -> dict[str, dict[str, Any]]:
    items: dict[str, dict[str, Any]] = {}
    for _, row in df.iterrows():
        converted = row_to_item(row)
        if converted:
            item_id, values = converted
            items[item_id] = values  # duplicatele (acelasi id) se suprascriu
    return items


# --------------------------------------------------------------------------- #
# Utilizator de test (verifica schema utilizatorilor)
# --------------------------------------------------------------------------- #
TEST_USER = {
    "target_role": "Data Analyst",
    "skills": ["sql", "excel", "python", "tableau"],
    "country": "Romania",
    "accepts_remote": True,
    "schedule": ["Full-time"],
    "min_salary": 30000.0,
    "is_synthetic": True,   # e un profil de test, nu un utilizator real
}


# --------------------------------------------------------------------------- #
# Verificarea citirii inapoi
# --------------------------------------------------------------------------- #
def compare(sent: dict[str, Any], got: dict[str, Any]) -> list[str]:
    diffs = []
    for key, value in sent.items():
        back = got.get(key)
        if isinstance(value, list):
            same = set(value) == set(back or [])
        elif isinstance(value, float) and back is not None and not isinstance(back, str):
            same = math.isclose(value, float(back), rel_tol=1e-6)
        elif key == "posted_at":
            same = back is not None if value is not None else back is None
        else:
            same = value == back
        if not same:
            diffs.append(f"{key}: trimis={value!r}, primit={back!r}")
    return diffs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--n", type=int, default=300, help="cate joburi (implicit 300)")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--csv", help="cale locala catre data_jobs.csv (altfel streaming din Hugging Face)")
    parser.add_argument("--check", type=int, default=5, help="cate joburi citim inapoi")
    parser.add_argument("--dry-run", action="store_true", help="nu trimite nimic la Recombee")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    for noisy in ("httpx", "huggingface_hub", "datasets", "fsspec"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    df = load_raw_sample(args.n, args.seed, args.csv)
    items = build_items(df)
    print(f"Randuri citite: {len(df)}, joburi unice valide: {len(items)}")
    print(f"Cu competente: {sum(v['has_skills'] for v in items.values())}, "
          f"cu salariu: {sum(v['salary_year'] is not None for v in items.values())}")

    if args.dry_run:
        for item_id, values in list(items.items())[:2]:
            print(f"\n{item_id}: {values}")
        print("\n--dry-run: nu am trimis nimic.")
        return 0

    rc = JobMatchRecombee()

    # 1. Incarcare joburi
    reqs = [SetItemValues(i, v, cascade_create=True) for i, v in items.items()]
    res = rc.send_batch(reqs, chunk_size=500)
    print(f"\nJoburi incarcate: {res.ok}, erori: {res.failed}")

    # 2. Utilizator de test
    rc.send(SetUserValues(TEST_USER_ID, TEST_USER, cascade_create=True))

    # 3. Citire inapoi
    problems = 0
    random.seed(args.seed)
    for item_id in random.sample(list(items), k=min(args.check, len(items))):
        got = rc.send(GetItemValues(item_id))
        diffs = compare(items[item_id], got)
        problems += bool(diffs)
        print(f"\n{item_id}: {'OK' if not diffs else 'DIFERENTE'}")
        print(f"  {got.get('title')} @ {got.get('company')} ({got.get('country')}), "
              f"remote={got.get('remote')}, skills={got.get('skills')}")
        for d in diffs:
            print(f"  ! {d}")

    user_back = rc.send(GetUserValues(TEST_USER_ID))
    user_diffs = compare(TEST_USER, user_back)
    problems += bool(user_diffs)
    print(f"\n{TEST_USER_ID}: {'OK' if not user_diffs else 'DIFERENTE'} -> {user_back}")
    for d in user_diffs:
        print(f"  ! {d}")

    print(f"\nConsum luna aceasta: {rc.usage.current()}")
    if res.failed or problems:
        print("Etapa 1 NU e gata: vezi erorile de mai sus.")
        return 1
    print("Etapa 1 e gata: schema exista, joburile se incarca si se citesc inapoi.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
