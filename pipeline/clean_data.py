"""Curatarea datelor din data_jobs.csv.

Scrie in data/: jobs_clean.parquet, skills_vocab.csv si cleaning_report.md.

    python3 -m pipeline.clean_data --csv ~/data_jobs/data_jobs.csv
"""
from __future__ import annotations

import argparse
import ast
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from pipeline.skills import (
    CATEGORY_NAMES,
    CATEGORY_OVERRIDES,
    MIN_SKILL_FREQ,
    SYNONYMS,
    parse_skill_list,
    parse_skill_types,
)
from recombee.load_sample import make_job_id

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
HF_DATASET = "lukebarousse/data_jobs"
HOURS_PER_YEAR = 2080
UNKNOWN_COMPANY = "Necunoscut"

STANDARD_SCHEDULES = ["Full-time", "Part-time", "Contractor", "Internship"]
SCHEDULE_MAP: dict[str, str | None] = {
    "full-time": "Full-time",
    "pekerjaan tetap": "Full-time",  # "angajare permanenta" in indoneziana
    "part-time": "Part-time",
    "contractor": "Contractor",
    "temp work": "Contractor",
    "per diem": "Contractor",
    "internship": "Internship",
    "volunteer": None,
}


def read_csv(path: str | None) -> pd.DataFrame:
    if path is None:
        local = DATA_DIR / "data_jobs.csv"
        if local.exists():
            path = str(local)
        else:
            from huggingface_hub import hf_hub_download

            path = hf_hub_download(HF_DATASET, "data_jobs.csv", repo_type="dataset")
    print(f"Citesc {path} ...")
    return pd.read_csv(path, low_memory=False)


def parse_schedule(raw) -> list[str]:
    # "Full-time and Part-time" -> ["Full-time", "Part-time"]
    if not isinstance(raw, str) or not raw.strip():
        return []
    parts = raw.replace(", and ", ",").replace(" and ", ",").split(",")
    out = {SCHEDULE_MAP.get(p.strip().lower(), None) for p in parts}
    return sorted(s for s in out if s)


def clean_country(df: pd.DataFrame) -> pd.Series:
    country = df["job_country"].copy()
    # joburile cu tara "Sudan" sunt de fapt din SUA (au locatii ca "Dallas, TX")
    country = country.mask(country == "Sudan", "United States")
    # tara lipsa: luam tara din cautare, daca exista deja in set
    known = set(country.dropna())
    search = df["search_location"].where(df["search_location"].isin(known))
    country = country.fillna(search)
    return country.str.strip()


def annual_salary(df: pd.DataFrame) -> pd.Series:
    # salariul orar devine anual (40 h x 52 saptamani)
    return df["salary_year_avg"].fillna(df["salary_hour_avg"] * HOURS_PER_YEAR)


def build_vocab(skill_lists: pd.Series, skill_types: pd.Series) -> pd.DataFrame:
    freq = Counter(s for skills in skill_lists for s in skills)
    raw_cats: dict[str, Counter] = defaultdict(Counter)
    for mapping in skill_types:
        for skill, cat in mapping.items():
            raw_cats[skill][cat] += 1

    synonyms_of: dict[str, list[str]] = defaultdict(list)
    for syn, canon in SYNONYMS.items():
        synonyms_of[canon].append(syn)

    rows = []
    for skill, count in freq.items():
        raw_cat = raw_cats[skill].most_common(1)[0][0] if raw_cats[skill] else "other"
        category = CATEGORY_OVERRIDES.get(skill, CATEGORY_NAMES.get(raw_cat, raw_cat))
        rows.append({
            "skill": skill,
            "synonyms": ";".join(sorted(synonyms_of.get(skill, []))),
            "category": category,
            "frequency": count,
        })
    vocab = pd.DataFrame(rows).sort_values(["frequency", "skill"], ascending=[False, True])
    return vocab.reset_index(drop=True)


def clean(df: pd.DataFrame, stats: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    stats["randuri_initial"] = len(df)

    # titlu si companie
    df =df[df["job_title"].notna() & df["job_title"].str.strip().ne("")].copy()
    stats["eliminate_fara_titlu"] = stats["randuri_initial"] - len(df)
    stats["companie_lipsa"] = int(df["company_name"].isna().sum())
    df["company"] = df["company_name"].fillna(UNKNOWN_COMPANY).str.strip()

    # tara
    stats["tara_sudan_corectata"] = int((df["job_country"] == "Sudan").sum())
    stats["tara_lipsa_completata"] = int(df["job_country"].isna().sum())
    df["country"] = clean_country(df)

    # "Anywhere" inseamna remote
    anywhere = df["job_location"].fillna("").str.strip().str.lower().eq("anywhere")
    df["remote"] = df["job_work_from_home"].astype(bool) | anywhere

    # program
    df["schedule"] = df["job_schedule_type"].map(parse_schedule)
    stats["program_combinat"] = int(df["job_schedule_type"].fillna("").str.contains(",| and ").sum())
    stats["program_lipsa"] = int((df["schedule"].str.len() == 0).sum())

    # competente: sinonime, apoi scoatem pe cele rare
    raw_lists = df["job_skills"].map(lambda r: ast.literal_eval(r) if isinstance(r, str) else [])
    stats["competente_distincte_brut"] = len({str(x).strip().lower() for lst in raw_lists for x in lst})
    skill_lists = raw_lists.map(parse_skill_list)
    skill_types = df["job_type_skills"].map(parse_skill_types)
    full_vocab = build_vocab(skill_lists, skill_types)
    keep = set(full_vocab.loc[full_vocab["frequency"] >= MIN_SKILL_FREQ, "skill"])
    stats["competente_rare_eliminate"] = sorted(set(full_vocab["skill"]) - keep)
    df["skills"] = skill_lists.map(lambda lst: [s for s in lst if s in keep])
    df["has_skills"] = df["skills"].str.len() > 0
    stats["fara_competente"] = int((~df["has_skills"]).sum())

    # salariu: valorile din afara percentilelor 1-99 nu se folosesc la filtrare
    salary = annual_salary(df)
    p1, p99 = salary.quantile([0.01, 0.99])
    outlier = salary.notna() & ((salary < p1) | (salary > p99))
    df["salary_year_raw"] = salary
    df["salary_outlier"] = outlier
    df["salary_year"] = salary.mask(outlier, np.nan)
    stats["salariu_prezent"] = int(salary.notna().sum())
    stats["salariu_orar_convertit"] = int((df["salary_year_avg"].isna() & df["salary_hour_avg"].notna()).sum())
    stats["salariu_p1_p99"] = (float(p1), float(p99))
    stats["salariu_aberant"] = int(outlier.sum())

    # data si booleene
    df["posted_at"] = pd.to_datetime(df["job_posted_date"], utc=True, errors="coerce")
    df["no_degree_mention"] = df["job_no_degree_mention"].astype(bool)
    df["health_insurance"] = df["job_health_insurance"].astype(bool)

    # acelasi ID ca in recombee/load_sample.py
    df["item_id"] = [
        make_job_id(t, c, loc, d)
        for t, c, loc, d in zip(df["job_title"], df["company"], df["job_location"], df["job_posted_date"])
    ]

    # duplicate dupa titlu, companie si locatie, pastram cel mai recent
    key = pd.DataFrame({
        c: df[src].astype(str).str.strip().str.lower()
        for c, src in [("t", "job_title"), ("c", "company"), ("l", "job_location")]
    })
    df = df.assign(_t=key["t"], _c=key["c"], _l=key["l"])
    df = df.sort_values("posted_at", ascending=False)
    before = len(df)
    df = df.drop_duplicates(["_t", "_c", "_l"], keep="first")
    stats["duplicate_eliminate"] = before - len(df)
    df = df.drop_duplicates("item_id")

    out = pd.DataFrame({
        "item_id": df["item_id"],
        "title": df["job_title"].str.strip(),
        "title_short": df["job_title_short"].str.strip(),
        "company": df["company"],
        "country": df["country"],
        "location": df["job_location"].fillna("").str.strip(),
        "remote": df["remote"].astype(bool),
        "schedule": df["schedule"],
        "salary_year": df["salary_year"].astype(float),
        "salary_year_raw": df["salary_year_raw"].astype(float),
        "salary_outlier": df["salary_outlier"].astype(bool),
        "skills": df["skills"],
        "has_skills": df["has_skills"].astype(bool),
        "posted_at": df["posted_at"],
        "no_degree_mention": df["no_degree_mention"],
        "health_insurance": df["health_insurance"],
    }).sort_values("posted_at", ascending=False).reset_index(drop=True)
    stats["randuri_final"] = len(out)

    vocab = build_vocab(out["skills"], df["job_type_skills"].map(parse_skill_types))
    return out, vocab


def write_report(raw: pd.DataFrame, clean_df: pd.DataFrame, vocab: pd.DataFrame, stats: dict, path: Path) -> None:
    p1, p99 = stats["salariu_p1_p99"]
    lines = [
        "# Raport curatare date (Etapa 1)",
        "",
        "Generat de `python3 -m pipeline.clean_data`. Set sursa: `lukebarousse/data_jobs` (anunturi din 2023).",
        "",
        "## Inainte / dupa",
        "",
        "| | Inainte | Dupa |",
        "|---|---:|---:|",
        f"| Anunturi | {stats['randuri_initial']:,} | {stats['randuri_final']:,} |",
        f"| Fara competente | {raw['job_skills'].isna().sum():,} | {(~clean_df['has_skills']).sum():,} |",
        f"| Cu salariu folosibil la filtrare | {raw['salary_year_avg'].notna().sum():,} (doar anual) "
        f"| {clean_df['salary_year'].notna().sum():,} |",
        f"| Remote | {raw['job_work_from_home'].sum():,} | {clean_df['remote'].sum():,} |",
        f"| Tari distincte | {raw['job_country'].nunique()} | {clean_df['country'].nunique()} |",
        f"| Valori distincte pentru program | {raw['job_schedule_type'].nunique()} | "
        f"{len({s for lst in clean_df['schedule'] for s in lst})} |",
        f"| Competente distincte | {stats['competente_distincte_brut']} | {len(vocab)} |",
        "",
        "## Ce s-a facut",
        "",
        f"- Eliminate fara titlu: **{stats['eliminate_fara_titlu']}**; companie lipsa -> \"{UNKNOWN_COMPANY}\": "
        f"**{stats['companie_lipsa']}**.",
        f"- Tara \"Sudan\" corectata in \"United States\": **{stats['tara_sudan_corectata']:,}** "
        "(toate aveau locatii din SUA sau \"Anywhere\"; eroare a setului). "
        f"Tara lipsa completata din `search_location`: **{stats['tara_lipsa_completata']}**.",
        f"- Program combinat impartit in valori standard ({', '.join(STANDARD_SCHEDULES)}): "
        f"**{stats['program_combinat']:,}**; fara program: **{stats['program_lipsa']:,}**.",
        f"- Sinonime unificate: **{len(SYNONYMS)}** (ex. `powerbi` -> `power bi`, `golang` -> `go`). "
        f"Competente rare (< {MIN_SKILL_FREQ} anunturi) eliminate: {', '.join(stats['competente_rare_eliminate']) or '-'}.",
        f"- Salariu orar convertit in anual (x {HOURS_PER_YEAR} h): **{stats['salariu_orar_convertit']:,}**. "
        f"Percentilele 1-99: {p1:,.0f} - {p99:,.0f} USD/an; **{stats['salariu_aberant']}** valori in afara lor "
        "sunt marcate (`salary_outlier`) si nu se folosesc la filtrare (`salary_year` = NaN).",
        f"- Duplicate (titlu, companie, locatie) eliminate, pastrand cel mai recent: **{stats['duplicate_eliminate']:,}**.",
        "- Data -> timestamp UTC; booleenele -> `bool`; ID: `job-` + sha1(titlu|companie|locatie|data)[:16].",
        "",
        "## Anunturi pe rol (dupa)",
        "",
        "| Rol | Anunturi | Cu competente |",
        "|---|---:|---:|",
    ]
    by_role = clean_df.groupby("title_short")["has_skills"].agg(["size", "sum"]).sort_values("size", ascending=False)
    lines += [f"| {r} | {int(n):,} | {int(s):,} |" for r, (n, s) in by_role.iterrows()]
    lines += ["", "## Top 10 tari (dupa)", "", "| Tara | Anunturi |", "|---|---:|"]
    lines += [f"| {c} | {n:,} |" for c, n in clean_df["country"].value_counts().head(10).items()]
    lines += ["", f"Romania: **{(clean_df['country'] == 'Romania').sum():,}** anunturi.", "",
              "## Top 20 competente", "", "| Competenta | Categorie | Anunturi |", "|---|---|---:|"]
    lines += [f"| {r.skill} | {r.category} | {r.frequency:,} |" for r in vocab.head(20).itertuples()]
    lines += ["", "## Competente pe categorie", "", "| Categorie | Competente |", "|---|---:|"]
    lines += [f"| {c} | {n} |" for c, n in vocab["category"].value_counts().items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--csv", help="calea catre data_jobs.csv")
    parser.add_argument("--out-dir", default=str(DATA_DIR))
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    raw = read_csv(args.csv)
    stats: dict = {}
    clean_df, vocab = clean(raw, stats)

    clean_df.to_parquet(out_dir / "jobs_clean.parquet", index=False)
    vocab.to_csv(out_dir / "skills_vocab.csv", index=False)
    write_report(raw, clean_df, vocab, stats, out_dir / "cleaning_report.md")

    print(f"Anunturi: {stats['randuri_initial']:,} -> {stats['randuri_final']:,}")
    no_skills = int((~clean_df["has_skills"]).sum())
    print(f"Duplicate eliminate: {stats['duplicate_eliminate']:,}; fara competente: {no_skills:,}")
    print(f"Competente in vocabular: {len(vocab)}")
    print(f"Scris: {out_dir / 'jobs_clean.parquet'}, {out_dir / 'skills_vocab.csv'}, {out_dir / 'cleaning_report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
