import csv
import html
import random
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

SITEMAP = "https://www.ldlc.com/products_sitemap.xml"
NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
MAX_TESTS = 30

KEYWORDS = [
    "rtx", "geforce", "radeon", "ryzen",
    "intel core", "core ultra", "ssd",
    "ddr4", "ddr5", "carte graphique",
    "processeur", "mémoire pc",
    "smartphone", "galaxy s", "iphone",
    "pixel", "oneplus", "redmi", "poco",
    "pc portable", "macbook"
]

EXCLUSIONS = [
    "coque", "étui", "housse", "chargeur",
    "câble", "protection écran",
    "toner", "cartouche", "reconditionné"
]

class Titres(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = ""
        self.inside_title = False
        self.og_title = ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "title":
            self.inside_title = True
        if tag == "meta" and attrs.get("property") == "og:title":
            self.og_title = attrs.get("content", "")

    def handle_endtag(self, tag):
        if tag == "title":
            self.inside_title = False

    def handle_data(self, data):
        if self.inside_title:
            self.title += data

def lire(url, limit):
    req = urllib.request.Request(url, headers={
        "User-Agent": "RadarPrix/1.0 (personal price monitoring)"
    })
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = resp.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Réponse trop volumineuse")
        return data

print("Lecture du catalogue LDLC...")
root = ET.fromstring(lire(SITEMAP, 20_000_000))

urls = [
    el.text.strip()
    for el in root.iter(NS + "loc")
    if el.text and re.fullmatch(
        r"https://www\.ldlc\.com/fiche/PB\d+\.html",
        el.text.strip()
    )
]

print("Références accessibles dans le sitemap :", len(urls))

selection = random.Random(20261023).sample(
    urls, min(MAX_TESTS, len(urls))
)

trouves = []

for n, url in enumerate(selection, 1):
    try:
        page = lire(url, 1_500_000).decode(
            "utf-8", errors="replace"
        )
        parser = Titres()
        parser.feed(page)
        titre = html.unescape(
            parser.og_title or parser.title
        ).strip()

        titre_min = titre.casefold()

        if (
            any(mot in titre_min for mot in KEYWORDS)
            and not any(mot in titre_min for mot in EXCLUSIONS)
        ):
            trouves.append((titre, url))
            print(f"[{n}/{len(selection)}] CIBLE : {titre[:100]}")
        else:
            print(f"[{n}/{len(selection)}] Ignore")

    except Exception as exc:
        print(f"[{n}/{len(selection)}] Erreur : {type(exc).__name__}")

    time.sleep(2)

with open("candidats_ldlc.csv", "w", newline="", encoding="utf-8") as f:
    writer = csv.writer(f)
    writer.writerow(["titre", "url"])
    writer.writerows(trouves)

print("\nBILAN")
print("Fiches testées :", len(selection))
print("Produits ciblés :", len(trouves))
print("Résultats : candidats_ldlc.csv")
print("Aucun ajout PriceBuddy ni alerte Discord.")
