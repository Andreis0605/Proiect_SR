# JobMatch - recomandare de joburi din domeniul datelor

Proiect pentru cursul Sisteme de Recomandare.
Echipa: Andrei Stan, Matei Dragusin.

Sistemul recomanda joburi din setul `lukebarousse/data_jobs` (Hugging Face), combinand
recomandarile Recombee cu un scor local pe competente.

## Structura

```
recombee/            # partea Andrei: Recombee (schema, client, incarcare)
  recombee_client.py # conexiune, loturi (Batch), reincercari, contor de cereri
  setup_schema.py    # creeaza proprietatile itemilor si utilizatorilor
  load_sample.py     # incarca un esantion brut de joburi si il citeste inapoi
  clear_data.py      # sterge itemii si utilizatorii, pastreaza schema
requirements.txt
.env.example         # model pentru .env (DB id, token, regiune)
```

Urmeaza, conform planului: `data/`, `scoring/`, `app/`, `eval/`.

## Instalare

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # apoi pune tokenul privat Recombee in .env
```

`.env` contine tokenul si NU se pune in git (e in `.gitignore`).
Tokenul se trimite intre noi pe un canal privat, nu prin repository.

Toate comenzile se ruleaza din radacina proiectului, cu mediul `.venv` activat.

## Ce am facut pana acum

### Etapa 1 (Andrei) - Pregatirea Recombee: gata

- Baza de date Recombee: `andrei-stan-test-org-dev`, regiunea `EU_WEST`.
  (In plan apare `jobmatch-db`; codul citeste ID-ul din `.env`, deci nu conteaza.)
- Schema creata si verificata cu `python3 -m recombee.setup_schema`:

  | Itemi (joburi) | Tip | | Utilizatori | Tip |
  |---|---|---|---|---|
  | `title` | string | | `target_role` | string |
  | `title_short` | string | | `skills` | set |
  | `company` | string | | `country` | string |
  | `country` | string | | `accepts_remote` | boolean |
  | `remote` | boolean | | `schedule` | set |
  | `schedule` | set | | `min_salary` | double |
  | `salary_year` | double (poate lipsi) | | `is_synthetic` | boolean |
  | `skills` | set | | | |
  | `has_skills` | boolean | | | |
  | `posted_at` | timestamp | | | |

- Clientul `recombee_client.py`:
  - citeste `RECOMBEE_DB_ID`, `RECOMBEE_PRIVATE_TOKEN`, `RECOMBEE_REGION` din `.env`;
  - trimite cererile in loturi (`send_batch`, implicit cate 1.000, maxim 10.000);
  - reincearca cu backoff exponential la timeout, 429 si 5xx;
  - numara cererile pe luna in `.recombee_usage.json` (local, nu e in git) si avertizeaza
    la 80% din limita de 100.000. Numaratoarea e prudenta: fiecare cerere dintr-un lot si
    fiecare reincercare conteaza separat.
- Test pe un esantion brut de 300 de joburi (`python3 -m recombee.load_sample --n 300`):
  - 300 de joburi valide, 265 cu competente, doar 13 cu salariu;
  - incarcate cu `SetItemValues(cascade_create=True)`, citite inapoi si comparate: OK;
  - un utilizator de test, `test-user-ana` (`is_synthetic = true`), scris si citit inapoi: OK.
- Datele de test se sterg cu `python3 -m recombee.clear_data` (cere confirmare, pastreaza schema).

### Ce trebuie stiut pentru etapele urmatoare

- **ID-ul joburilor** (important pentru Matei): `make_job_id` din `recombee/load_sample.py`
  face `job-` + primele 16 caractere din `sha1("titlu|companie|locatie|data")`, cu fiecare
  camp `strip().lower()`. Curatarea datelor trebuie sa foloseasca exact aceeasi formula,
  altfel ID-urile nu se potrivesc.
- **Salariul lipseste la majoritatea joburilor** (13 din 300 in esantion), deci filtrul din
  Etapa 2 trebuie sa pastreze joburile fara salariu.
- **`clear_data.py` sterge TOT** (toate joburile si toti utilizatorii), nu doar datele de test.
  Dupa ce se incarca subsetul curatat si persona sintetice, se foloseste cu grija.

## Comenzi utile

```bash
python3 -m recombee.setup_schema                   # creeaza / verifica schema
python3 -m recombee.load_sample --dry-run --n 300  # arata ce s-ar trimite, fara Recombee
python3 -m recombee.load_sample --n 300            # incarca esantionul si il verifica
python3 -m recombee.clear_data                     # goleste baza, pastreaza schema
```
