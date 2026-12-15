"""Incarca catalogul de joburi in Recombee (Etapa 2).

Doua surse:
  --parquet data/subset_recombee.parquet   subsetul curatat de la Matei (varianta finala)
  --raw 2000                               pana atunci: subset BRUT din data_jobs.csv,
                                           stratificat pe rol + joburi din tarile demo

Contractul pentru parquet-ul lui Matei: coloana `item_id` + cate o coloana pentru fiecare
proprietate din setup_schema.ITEM_PROPERTIES (title, title_short, company, country, remote,
schedule [lista], salary_year [float/NaN], skills [lista], has_skills, posted_at
[datetime UTC sau unix]).

Rulare (din radacina proiectului):
    python3 -m recombee.load_catalog --raw 2000 --dry-run
    python3 -m recombee.load_catalog --raw 2000
    python3 -m recombee.load_catalog --parquet data/subset_recombee.parquet
"""
from __future__ import annotations

import argparse
import logging
import math
import numbers
import sys
from collections import Counter
from typing import Any

import pandas as pd
from recombee_api_client.api_requests import SetItemValues

from recombee.load_sample import HF_DATASET, row_to_item
from recombee.recombee_client import JobMatchRecombee
from recombee.setup_schema import ITEM_PROPERTIES

MAX_ITEMS = 20_000
DEMO_COUNTRIES = ["Romania", "Germany"]


# --------------------------------------------------------------------------- #
# Normalizare: orice vine din pandas/numpy -> tipuri pe care le accepta Recombee
# --------------------------------------------------------------------------- #
def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):  # liste / array-uri
        return False


def normalize_value(kind: str, value: Any) -> Any:
    if kind == "set":
        if value is None or (not hasattr(value, "__iter__") and _is_missing(value)):
            return []
        if isinstance(value, str):
            return [value]
        return sorted({str(v) for v in value if not _is_missing(v)})
    if _is_missing(value):
        return False if kind == "boolean" else None
    if kind == "string":
        return str(value)
    if kind == "boolean":
        return bool(value)
    if kind == "double":
        value = float(value)
        return None if math.isnan(value) else value
    if kind == "timestamp":
        if isinstance(value, numbers.Real) and not isinstance(value, bool):
            return float(value)  # deja unix (secunde); merge si pentru numpy int64/float64
        ts = pd.Timestamp(value)
        ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
        return ts.timestamp()
    raise ValueError(f"Tip necunoscut: {kind}")


def normalize_item(values: dict[str, Any]) -> dict[str, Any]:
    return {name: normalize_value(kind, values.get(name)) for name, kind in ITEM_PROPERTIES.items()}


# --------------------------------------------------------------------------- #
# Sursa 1: parquet-ul lui Matei
# --------------------------------------------------------------------------- #
def load_from_parquet(path: str) -> dict[str, dict[str, Any]]:
    df = pd.read_parquet(path)
    missing = [c for c in ["item_id", *ITEM_PROPERTIES] if c not in df.columns]
    if missing:
        raise SystemExit(f"Lipsesc coloane din {path}: {missing}")
    if df["item_id"].duplicated().any():
        raise SystemExit(f"{path} are item_id duplicate: {df['item_id'][df['item_id'].duplicated()].head().tolist()}")
    return {row["item_id"]: normalize_item(row) for row in df.to_dict("records")}


# --------------------------------------------------------------------------- #
# Sursa 2: subset brut (pana vin datele curatate)
# --------------------------------------------------------------------------- #
def read_raw_csv(csv_path: str | None) -> pd.DataFrame:
    if csv_path is None:
        from huggingface_hub import hf_hub_download

        # se descarca o singura data, apoi vine din cache (~/.cache/huggingface)
        csv_path = hf_hub_download(HF_DATASET, "data_jobs.csv", repo_type="dataset")
    return pd.read_csv(csv_path, low_memory=False)


def raw_subset(df: pd.DataFrame, n: int, seed: int, countries: list[str], country_cap: int) -> pd.DataFrame:
    """Aceleasi reguli ca subsetul lui Matei, in mic: doar joburi cu competente,
    toate rolurile reprezentate, plus joburi din tarile folosite in demo."""
    df = df[df["job_title"].notna() & df["job_skills"].notna()]
    shuffled = df.sample(frac=1, random_state=seed)

    focus = shuffled[shuffled["job_country"].isin(countries)].groupby("job_country").head(country_cap)
    rest = shuffled.drop(index=focus.index)
    remaining = max(0, n - len(focus))
    per_role = math.ceil(remaining / max(1, rest["job_title_short"].nunique()))
    strat = rest.groupby("job_title_short").head(per_role)

    return pd.concat([focus, strat]).head(max(n, len(focus)))


def load_from_raw(n: int, seed: int, csv_path: str | None, countries: list[str], country_cap: int):
    df = read_raw_csv(csv_path)
    print(f"Set brut: {len(df)} randuri.")
    subset = raw_subset(df, n, seed, countries, country_cap)
    items: dict[str, dict[str, Any]] = {}
    for _, row in subset.iterrows():
        converted = row_to_item(row)
        if converted:
            item_id, values = converted
            items[item_id] = normalize_item(values)
    return items


# --------------------------------------------------------------------------- #
# Rezumat
# --------------------------------------------------------------------------- #
def summarize(items: dict[str, dict[str, Any]]) -> None:
    values = list(items.values())
    print(f"\nJoburi: {len(values)}")
    print(f"  cu competente: {sum(v['has_skills'] for v in values)}")
    print(f"  cu salariu:    {sum(v['salary_year'] is not None for v in values)}")
    print(f"  remote:        {sum(v['remote'] for v in values)}")
    print("  pe rol:")
    for role, count in Counter(v["title_short"] for v in values).most_common():
        print(f"    {count:>6}  {role}")
    print("  tari (top 10):")
    for country, count in Counter(v["country"] for v in values).most_common(10):
        print(f"    {count:>6}  {country}")
    print("  program:", dict(Counter(s for v in values for s in v["schedule"]).most_common()))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--parquet", help="subsetul curatat (subset_recombee.parquet)")
    source.add_argument("--raw", type=int, metavar="N", help="subset brut de ~N joburi")
    parser.add_argument("--csv", help="cale locala catre data_jobs.csv (doar cu --raw)")
    parser.add_argument("--countries", nargs="*", default=DEMO_COUNTRIES, help="tari incluse sigur (doar cu --raw)")
    parser.add_argument("--country-cap", type=int, default=300, help="maxim joburi per tara demo (doar cu --raw)")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--chunk", type=int, default=1000, help="cereri per Batch")
    parser.add_argument("--dry-run", action="store_true", help="nu trimite nimic la Recombee")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    for noisy in ("httpx", "huggingface_hub", "filelock"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    if args.parquet:
        items = load_from_parquet(args.parquet)
    else:
        items = load_from_raw(args.raw, args.seed, args.csv, args.countries, args.country_cap)

    summarize(items)
    if len(items) > MAX_ITEMS:
        print(f"\nPrea multe joburi ({len(items)} > {MAX_ITEMS}). Nu incarc nimic.")
        return 1
    print(f"\nCost estimat: ~{len(items)} cereri.")

    if args.dry_run:
        first_id = next(iter(items), None)
        if first_id:
            print(f"\nExemplu: {first_id}: {items[first_id]}")
        print("\n--dry-run: nu am trimis nimic.")
        return 0

    rc = JobMatchRecombee()
    reqs = [SetItemValues(item_id, values, cascade_create=True) for item_id, values in items.items()]
    res = rc.send_batch(reqs, chunk_size=args.chunk)
    print(f"\nIncarcate: {res.ok}, erori: {res.failed}")
    print(f"Consum luna aceasta: {rc.usage.current()}")
    return 1 if res.failed else 0


if __name__ == "__main__":
    sys.exit(main())
