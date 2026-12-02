import json
import getpass
import urllib.parse
import urllib.request
import urllib.error

BASE = "http://127.0.0.1:8080/api/products"
URL = "https://www.ldlc.com/fiche/PB00689546.html"

token = getpass.getpass("Cle API PriceBuddy : ").strip()
if not token:
    raise SystemExit("Cle API absente.")

def api_request(url, method="GET", payload=None):
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
    }

    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(
        url, data=body, headers=headers, method=method
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"Erreur API : HTTP {exc.code}")
    except Exception as exc:
        raise SystemExit(f"Erreur reseau : {type(exc).__name__}")

print("\nVerification des doublons...")

query = urllib.parse.urlencode({"filter[url]": URL})
status, result = api_request(f"{BASE}?{query}")

existing = result.get("data", [])

if existing:
    print("Produit deja surveille :")
    for item in existing:
        print(f"ID {item.get('id')} : {item.get('title')}")
    print("Aucun doublon cree.")
    raise SystemExit(0)

print("Produit absent de PriceBuddy.")
print("URL :", URL)
print("Seuil de baisse : 60 %")

answer = input("Creer ce produit ? (oui/non) : ").strip().lower()
if answer not in ("oui", "o", "yes", "y"):
    raise SystemExit("Ajout annule.")

payload = {
    "title": "Produit LDLC PB00689546",
    "url": URL,
    "notify_percent": 60,
    "create_store": False
}

status, result = api_request(BASE, method="POST", payload=payload)

print("HTTP :", status)
print("Message :", result.get("message", "Aucun message"))
print("Produit ID :", result.get("data", {}).get("id"))
print("Verifiez maintenant la fiche dans PriceBuddy.")
