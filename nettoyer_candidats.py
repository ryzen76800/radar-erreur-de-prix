import csv
import re
import unicodedata

def normaliser(texte):
    texte = texte.lower()
    return "".join(
        c for c in unicodedata.normalize("NFKD", texte)
        if not unicodedata.combining(c)
    )

EXCLUSIONS = [
    "accessoires", "accessoire", "strap",
    "coque", "housse", "etui", "chargeur",
    "cable", "adaptateur", "protection",
    "reconditionne", "toner", "cartouche"
]

CATEGORIES = [
    "pc portable", "mobile & smartphone",
    "memoire pc", "carte graphique",
    "processeur", "disque ssd",
    "ssd interne", "ordinateur de bureau",
    "carte mere"
]

retenus = []

with open("candidats_ldlc.csv", encoding="utf-8") as f:
    for produit in csv.DictReader(f):
        titre = normaliser(produit["titre"])

        if any(mot in titre for mot in EXCLUSIONS):
            continue

        if not any(cat in titre for cat in CATEGORIES):
            continue

        retenus.append(produit)

with open(
    "candidats_ldlc_valides.csv",
    "w",
    newline="",
    encoding="utf-8"
) as f:
    writer = csv.DictWriter(f, fieldnames=["titre", "url"])
    writer.writeheader()
    writer.writerows(retenus)

print("Produits retenus :", len(retenus))

for produit in retenus:
    print("-", produit["titre"])

print("Fichier : candidats_ldlc_valides.csv")
print("Aucun ajout dans PriceBuddy.")
