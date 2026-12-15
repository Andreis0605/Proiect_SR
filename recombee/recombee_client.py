"""Wrapper mic peste SDK-ul Recombee pentru JobMatch.

Se ocupa de:
- conexiune (DB id + token din variabile de mediu, regiunea EU_WEST);
- trimiterea in loturi (Batch), impartite in bucati;
- reincercari cu backoff exponential la timeout / 429 / 5xx;
- contorizarea cererilor pe luna, ca sa ramanem sub limita de 100.000.

Variabile de mediu (pot sta intr-un fisier .env la radacina proiectului):
    RECOMBEE_DB_ID          ex: jobmatch-db
    RECOMBEE_PRIVATE_TOKEN  tokenul privat din Recombee Admin UI
    RECOMBEE_REGION         optional, implicit EU_WEST
"""
from __future__ import annotations

import json
import logging
import os
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

import requests
from recombee_api_client.api_client import RecombeeClient, Region
from recombee_api_client.api_requests import Batch
from recombee_api_client.exceptions import ApiTimeoutException, ResponseException

log = logging.getLogger("recombee")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / ".env"

try:  # daca python-dotenv lipseste, se folosesc doar variabilele din shell
    from dotenv import load_dotenv

    load_dotenv(ENV_FILE)
    _DOTENV_OK = True
except ImportError:
    _DOTENV_OK = False

MAX_BATCH_SIZE = 10_000          # limita Recombee pentru un Batch
DEFAULT_CHUNK_SIZE = 1_000
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MONTHLY_LIMIT = 100_000
WARN_RATIO = 0.8                 # avertizam la 80% din limita

DEFAULT_USAGE_FILE = PROJECT_ROOT / ".recombee_usage.json"


# --------------------------------------------------------------------------- #
# Contor de cereri
# --------------------------------------------------------------------------- #
class UsageCounter:
    """Tine evidenta cererilor pe luna curenta intr-un fisier JSON local.

    Numaram conservator: fiecare cerere din interiorul unui Batch conteaza
    separat, iar reincercarile conteaza si ele.
    """

    def __init__(self, path: Path = DEFAULT_USAGE_FILE, limit: int = MONTHLY_LIMIT):
        self.path = Path(path)
        self.limit = limit
        self._data: dict[str, dict[str, int]] = self._load()

    @staticmethod
    def _month() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m")

    def _load(self) -> dict[str, dict[str, int]]:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text())
            except json.JSONDecodeError:
                log.warning("Fisierul de consum %s e corupt; pornesc de la zero.", self.path)
        return {}

    def add(self, http_calls: int, inner_requests: int) -> None:
        month = self._month()
        entry = self._data.setdefault(month, {"http_calls": 0, "requests": 0})
        entry["http_calls"] += http_calls
        entry["requests"] += inner_requests
        self.path.write_text(json.dumps(self._data, indent=2))

        if entry["requests"] >= self.limit:
            log.error("Ati depasit %d cereri luna aceasta (%d)!", self.limit, entry["requests"])
        elif entry["requests"] >= self.limit * WARN_RATIO:
            log.warning("Consum Recombee: %d / %d cereri luna aceasta.", entry["requests"], self.limit)

    def current(self) -> dict[str, int]:
        return self._data.get(self._month(), {"http_calls": 0, "requests": 0})


# --------------------------------------------------------------------------- #
# Rezultatul unui lot
# --------------------------------------------------------------------------- #
@dataclass
class BatchResult:
    ok: int = 0
    ignored: int = 0                       # coduri acceptate explicit (ex. 409 = exista deja)
    errors: list[tuple[int, int, Any]] = field(default_factory=list)  # (index, cod, json)
    responses: list[dict] = field(default_factory=list)

    @property
    def failed(self) -> int:
        return len(self.errors)


# --------------------------------------------------------------------------- #
# Clientul
# --------------------------------------------------------------------------- #
class JobMatchRecombee:
    def __init__(
        self,
        db_id: str | None = None,
        token: str | None = None,
        region: str | None = None,
        max_retries: int = 5,
        base_delay: float = 1.0,
        usage: UsageCounter | None = None,
    ):
        db_id = db_id or os.environ.get("RECOMBEE_DB_ID")
        token = token or os.environ.get("RECOMBEE_PRIVATE_TOKEN")
        region_name = (region or os.environ.get("RECOMBEE_REGION") or "EU_WEST").upper()

        if not db_id or not token:
            hint = "Pune-le in .env sau exporta-le in shell."
            if not _DOTENV_OK and ENV_FILE.exists():
                hint = ("Fisierul .env exista, dar python-dotenv nu e instalat, deci nu e citit. "
                        "Ruleaza: pip install -r requirements.txt")
            raise RuntimeError(f"Lipsesc RECOMBEE_DB_ID sau RECOMBEE_PRIVATE_TOKEN. {hint}")

        self.db_id = db_id
        self.client = RecombeeClient(db_id, token, region=Region[region_name])
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.usage = usage or UsageCounter()

    # -- trimitere cu reincercari ------------------------------------------ #
    def send(self, request, n_inner: int = 1):
        """Trimite o cerere (sau un Batch) cu reincercari la erori temporare."""
        for attempt in range(1, self.max_retries + 1):
            self.usage.add(http_calls=1, inner_requests=n_inner)
            try:
                return self.client.send(request)
            except ResponseException as exc:
                status = getattr(exc, "status_code", None)
                if status not in RETRYABLE_STATUS or attempt == self.max_retries:
                    raise
                reason = f"HTTP {status}"
            except (ApiTimeoutException, requests.exceptions.RequestException) as exc:
                if attempt == self.max_retries:
                    raise
                reason = type(exc).__name__

            delay = self.base_delay * 2 ** (attempt - 1) + random.uniform(0, 0.5)
            log.warning("Cerere esuata (%s), incercarea %d/%d. Reincerc in %.1fs.",
                        reason, attempt, self.max_retries, delay)
            time.sleep(delay)

    def send_batch(
        self,
        reqs: Sequence | Iterable,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        ignore_codes: Iterable[int] = (),
    ) -> BatchResult:
        """Trimite multe cereri in loturi de `chunk_size` (max 10.000).

        `ignore_codes` = coduri tratate ca reusite (ex. 409 la AddItemProperty
        cand proprietatea exista deja).
        """
        if not 1 <= chunk_size <= MAX_BATCH_SIZE:
            raise ValueError(f"chunk_size trebuie sa fie intre 1 si {MAX_BATCH_SIZE}")

        reqs = list(reqs)
        ignore = set(ignore_codes)
        result = BatchResult()

        for start in range(0, len(reqs), chunk_size):
            chunk = reqs[start:start + chunk_size]
            responses = self.send(Batch(chunk), n_inner=len(chunk))
            for offset, resp in enumerate(responses):
                code = resp.get("code")
                result.responses.append(resp)
                if 200 <= code < 300:
                    result.ok += 1
                elif code in ignore:
                    result.ignored += 1
                else:
                    result.errors.append((start + offset, code, resp.get("json")))
            log.info("Lot %d-%d trimis: %d ok, %d erori pana acum.",
                     start, start + len(chunk) - 1, result.ok, result.failed)

        for idx, code, body in result.errors[:10]:
            log.error("Cererea #%d a esuat cu %s: %s", idx, code, body)
        if result.failed > 10:
            log.error("... si inca %d erori.", result.failed - 10)
        return result

    def list_all(self, request_cls, page_size: int = 1_000, **kwargs) -> list:
        """ListItems / ListUsers pe toate paginile (o cerere per pagina)."""
        out: list = []
        offset = 0
        while True:
            page = self.send(request_cls(count=page_size, offset=offset, **kwargs))
            out.extend(page)
            if len(page) < page_size:
                return out
            offset += page_size


if __name__ == "__main__":
    # python3 -m recombee.recombee_client  -> arata consumul local pe luna curenta
    counter = UsageCounter()
    used = counter.current()
    print(f"Luna {counter._month()}: {used['requests']} cereri in {used['http_calls']} apeluri HTTP "
          f"({used['requests'] / counter.limit:.1%} din {counter.limit}).")
    print("Numaratoarea e locala si prudenta; cifra oficiala e in Recombee Admin UI.")
