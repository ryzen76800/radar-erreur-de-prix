import argparse
import csv
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
CSV = ROOT / "candidats_ldlc_auto.csv"
STATE = ROOT / "data/imports_pricebuddy.json"
TOKEN_FILE = Path.home() / ".config/radar/pricebuddy_token"
API = "http://127.0.0.1:8080/api/products"

DAY_LIMIT = 25
TOTAL_LIMIT = 300
URL_PATTERN = re.compile(
    r"https://www\.ldlc\.com/fiche/PB\d+\.html"
)

def save(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.chmod(tmp, 0o600)
    tmp.replace(STATE)

def request(endpoint, token, method="GET", payload=None):
    headers = {
        "Accept": "application/json",
        "Authorization": "Bearer " + token
    }
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode("utf-8")

    req = Request(
        endpoint, data=body, headers=headers, method=method
    )
    with urlopen(req, timeout=45) as response:
        return response.status, json.load(response)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    if not CSV.exists():
        sys.exit("Aucun fichier de candidats.")

    if STATE.exists():
        state = json.loads(STATE.read_text())
    else:
        state = {"day": "", "count": 0, "created": []}

    today = datetime.now(
        ZoneInfo("Europe/Paris")
    ).date().isoformat()

    state.setdefault("created", [])
    state.setdefault("count", 0)

    if state.get("day") != today:
        state["day"] = today
        state["count"] = 0

    candidates = []
    urls_seen = set()

    with CSV.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            url = (row.get("url") or "").strip()
            title = (row.get("titre") or "").strip()

            if not URL_PATTERN.fullmatch(url):
                continue
            if not title or url in urls_seen:
                continue

            urls_seen.add(url)
            candidates.append((title, url))

    remaining = min(
        max(0, DAY_LIMIT - int(state["count"])),
        max(0, TOTAL_LIMIT - len(set(state["created"])))
    )

    print("Candidats :", len(candidates))
    print("Quota restant :", remaining)
    print("Imports historiques :", len(set(state["created"])))

    if not args.apply:
        print("SIMULATION : aucun ajout.")
        for title, url in candidates[:10]:
            print("-", title[:100])
        return

    if remaining == 0:
        print("Quota atteint. Aucun ajout.")
        return

    if not TOKEN_FILE.exists():
        sys.exit("Clé API absente.")

    if TOKEN_FILE.stat().st_mode & 0o077:
        sys.exit("Permissions de la clé trop ouvertes.")

    token = TOKEN_FILE.read_text().strip()
    if not token:
        sys.exit("Clé API vide.")

    added = skipped = errors = 0

    for title, url in candidates:
        if added >= remaining:
            break

        if url in state["created"]:
            skipped += 1
            continue

        try:
            query = urlencode({"filter[url]": url})
            _, existing = request(API + "?" + query, token)

            if existing.get("data"):
                print("DEJA SUIVI :", title[:75])
                skipped += 1
                continue

            payload = {
                "title": title,
                "url": url,
                "notify_percent": 60,
                "create_store": False
            }

            status, result = request(
                API, token, "POST", payload
            )

            if status != 201:
                print("REPONSE INATTENDUE :", status)
                errors += 1
                break

            state["created"].append(url)
            state["count"] += 1
            save(state)

            added += 1
            print("AJOUTE :", title[:75])
            time.sleep(2)

        except HTTPError as exc:
            print("ERREUR API HTTP :", exc.code)
            errors += 1
            if exc.code in (401, 403, 429) or exc.code >= 500:
                break
        except (URLError, TimeoutError, OSError, ValueError):
            print("ERREUR DE CONNEXION")
            errors += 1
            break

    print("\nBILAN IMPORT")
    print("Ajoutes :", added)
    print("Ignores :", skipped)
    print("Erreurs :", errors)
    print("Total aujourd'hui :", state["count"])

    if errors:
        sys.exit(1)

if __name__ == "__main__":
    main()
