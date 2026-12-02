import os
import json
import urllib.parse
import urllib.request
import urllib.error

url = input("URL du produit deja suivi : ").strip()

if not url.startswith(("https://", "http://")):
    raise SystemExit("URL invalide.")

token = os.environ.get("PRICEBUDDY_TOKEN")
if not token:
    raise SystemExit("Cle API absente.")

params = urllib.parse.urlencode({"filter[url]": url})
endpoint = f"http://127.0.0.1:8080/api/products?{params}"

req = urllib.request.Request(endpoint, headers={
    "Accept": "application/json",
    "Authorization": f"Bearer {token}",
})

try:
    with urllib.request.urlopen(req, timeout=15) as response:
        result = json.load(response)
except urllib.error.HTTPError as exc:
    raise SystemExit(f"Erreur API : HTTP {exc.code}")
except Exception as exc:
    raise SystemExit(f"Erreur de connexion : {type(exc).__name__}")

items = result.get("data", [])

print(f"Produits correspondants : {len(items)}")

for product in items:
    print(f"- ID {product.get('id')} : {product.get('title')}")
