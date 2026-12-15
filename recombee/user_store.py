"""Evidenta locala a utilizatorilor aplicatiei (Etapa 5).

Pentru fiecare utilizator tinem doar:
  - profilul (rol, competente, tara, remote, program, salariu minim) - NU si CV-ul;
  - n = numarul de interactiuni, folosit pentru alfa = 1 / (1 + n / 10);
  - cand a fost creat / modificat.

Fisierul (.jobmatch_users.json la radacina proiectului) nu se pune in git.
La stergerea profilului (GDPR) se sterge intrarea de aici si utilizatorul din Recombee
(vezi recommender.delete_user_data).
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STORE_FILE = PROJECT_ROOT / ".jobmatch_users.json"
PROFILE_FIELDS = ("target_role", "skills", "country", "accepts_remote", "schedule", "min_salary")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class UserStore:
    def __init__(self, path: Path | str = DEFAULT_STORE_FILE):
        self.path = Path(path)
        self._users: dict[str, dict[str, Any]] = self._load()

    def _load(self) -> dict[str, dict[str, Any]]:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self) -> None:
        # scriere atomica: un fisier temporar, apoi inlocuire
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".users-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self._users, f, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path)

    # -- citire ------------------------------------------------------------- #
    def get(self, user_id: str) -> dict[str, Any] | None:
        return self._users.get(user_id)

    def profile(self, user_id: str) -> dict[str, Any] | None:
        entry = self.get(user_id)
        return dict(entry["profile"]) if entry and entry.get("profile") else None

    def n_interactions(self, user_id: str) -> int:
        entry = self.get(user_id)
        return int(entry.get("n_interactions", 0)) if entry else 0

    def user_ids(self) -> list[str]:
        return sorted(self._users)

    # -- scriere ------------------------------------------------------------ #
    def _entry(self, user_id: str) -> dict[str, Any]:
        return self._users.setdefault(user_id, {"profile": None, "n_interactions": 0, "created_at": _now()})

    def save_profile(self, user_id: str, profile: Mapping[str, Any]) -> None:
        entry = self._entry(user_id)
        entry["profile"] = {key: profile.get(key) for key in PROFILE_FIELDS}  # doar campurile stiute
        entry["updated_at"] = _now()
        self._write()

    def add_interaction(self, user_id: str, count: int = 1) -> int:
        entry = self._entry(user_id)
        entry["n_interactions"] = int(entry.get("n_interactions", 0)) + count
        entry["updated_at"] = _now()
        self._write()
        return entry["n_interactions"]

    def set_interactions(self, user_id: str, n: int) -> None:
        entry = self._entry(user_id)
        entry["n_interactions"] = int(n)
        entry["updated_at"] = _now()
        self._write()

    def delete(self, user_id: str) -> bool:
        existed = self._users.pop(user_id, None) is not None
        if existed:
            self._write()
        return existed
