import argparse
import csv
import getpass
import json
import re
import time
from datetime import date
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

CSV = Path("candidats_ldlc_valides.csv")
STATE = Path("data/imports_pricebuddy.json")
BASE = "http://127.0.0.1:8080/api/products"
LIMIT = 10
TODAY = date.today().isoformat()

parser = argparse.ArgumentParser()
parser.add_argument("--apply", action="store_true")
args = parser.parse_args()

if not CSV.exists():
    raise SystemExit("Fichier candidats absent.")

with CSV.open(encoding="utf-8", newline="") as f:
    candidates = list(csv.DictReader(f))

valid = []
seen_urls = set()

for item in candidates:
    url = (item.get("url") or "").strip()
    title = (item.get("titre") or "").strip()

    if not re.fullmatch(
        r"https://www\.ldlc\.com/fiche/PB\d+\.html", url
    ):
        continue

    if not title or url in seen_urls:
        continue

    seen_urls.add(url)
    valid.append({"url": url, "title": title})

print(f"Produits valides : {len(valid)}")
print(f"Limite quotidienne : {LIMIT}")

if not args.apply:
    print("\nMODE SIMULATION : aucun ajout.")
    for item in valid:
        print("-", item["title"])
    raise SystemExit(0)

if STATE.exists():
    state = json.loads(STATE.read_text())
else:
    state = {"day": TODAY, "count": 0, "created": []}

if state.get("day") != TODAY:
    state["day"] = TODAY
    state["count"] = 0

remaining = max(0, LIMIT - state["count"])
print(f"Places restantes aujourd'hui : {remaining}")

if remaining == 0:
    raise SystemExit("Quota atteint.")

answer = input("Importer les nouveaux produits ? (oui/non) : ")
if answer.strip().lower() != "oui":
    raise SystemExit("Annule.")

token = getpass.getpass("Cle API PriceBuddy : ").strip()
if not token:
    raise SystemExit("Cle absente.")

def call(url, method="GET", payload=None):
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
    }
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()

    request = Request(
        url, headers=headers, data=data, method=method
    )
    with urlopen(request, timeout=45) as response:
        return response.status, json.load(response)

def save_state():
    STATE.parent.mkdir(parents=True, exist_ok=True)
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(state, indent=2))
    temp.replace(STATE)

created = 0
skipped = 0

for item in valid:
    if state["count"] >= LIMIT:
        break

    url = item["url"]

    if url in state["created"]:
        skipped += 1
        continue

    try:
        query = urlencode({"filter[url]": url})
        _, result = call(BASE + "?" + query)

        if result.get("data"):
            print("DEJA PRESENT :", item["title"][:75])
            skipped += 1
            continue

        payload = {
            "title": item["title"],
            "url": url,
            "notify_percent": 60,
            "create_store": False
        }

        status, result = call(BASE, "POST", payload)

        if status == 201:
            state["created"].append(url)
            state["count"] += 1
            save_state()
            created += 1
            print("AJOUTE :", item["title"][:75])
        else:
            print("REPONSE INATTENDUE :", status)

    except HTTPError as exc:
        print("ERREUR HTTP :", exc.code, url)
        if exc.code in (401, 403, 429):
            print("Arret de securite.")
            break
    except (URLError, TimeoutError, OSError, ValueError):
        print("ERREUR RESEAU :", url)
        break

    time.sleep(2)

print("\nBILAN")
print("Produits ajoutes :", created)
print("Produits ignores :", skipped)
print("Total ajoute aujourd'hui :", state["count"])
