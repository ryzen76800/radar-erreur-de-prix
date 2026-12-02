import csv
import json
import re
import time
import html
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from html.parser import HTMLParser
from urllib.robotparser import RobotFileParser

SITEMAP = "https://www.ldlc.com/products_sitemap.xml"
ROBOTS = "https://www.ldlc.com/robots.txt"
USER_AGENT = "RadarPrix/1.0 (personal price monitoring)"
STATE = Path("data/decouverte_ldlc.json")
OUTPUT = Path("candidats_ldlc_auto.csv")
BATCH = 30

NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"

CATEGORIES = [
    "pc portable", "mobile & smartphone",
    "memoire pc", "carte graphique",
    "processeur", "disque ssd",
    "ssd interne", "carte mere",
    "ordinateur de bureau"
]

EXCLUSIONS = [
    "accessoire", "coque", "housse",
    "etui", "chargeur", "cable",
    "adaptateur", "protection",
    "reconditionne", "toner", "cartouche",
    "strap", "compatible avec",
    "station d'accueil", "station d accueil",
    "ventilateur", "refroidisseur", "watercooling",
    "dissipateur", "dock", "support pc",
    "piece detachee", "pate thermique"
]

def normaliser(s):
    return "".join(
        c for c in unicodedata.normalize("NFKD", s.lower())
        if not unicodedata.combining(c)
    )

class Metadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = ""
        self.og_title = ""
        self.inside = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "title":
            self.inside = True
        if tag == "meta" and attrs.get("property") == "og:title":
            self.og_title = attrs.get("content", "")

    def handle_endtag(self, tag):
        if tag == "title":
            self.inside = False

    def handle_data(self, data):
        if self.inside:
            self.title += data

def lire(url, limite):
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT}
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        data = r.read(limite + 1)
        if len(data) > limite:
            raise ValueError("Reponse trop volumineuse")
        return data

def sauvegarder(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(STATE)

robots = RobotFileParser()
robots.set_url(ROBOTS)
robots.read()

if not robots.can_fetch(USER_AGENT, SITEMAP):
    raise SystemExit("Sitemap non autorise.")

root = ET.fromstring(lire(SITEMAP, 20_000_000))

urls = [
    el.text.strip() for el in root.iter(NS + "loc")
    if el.text and re.fullmatch(
        r"https://www\.ldlc\.com/fiche/PB\d+\.html",
        el.text.strip()
    )
]

state = json.loads(STATE.read_text()) if STATE.exists() else {
    "examined": []
}

examined = set(state["examined"])

selection = [u for u in urls if u not in examined][:BATCH]

print("Catalogue :", len(urls))
print("Deja examinees :", len(examined))
print("Nouvelles fiches :", len(selection))

trouves = []

for n, url in enumerate(selection, 1):
    if not robots.can_fetch(USER_AGENT, url):
        print(f"[{n}] Ignore : robots.txt")
        state["examined"].append(url)
        sauvegarder(state)
        continue

    try:
        page = lire(url, 1_500_000).decode(
            "utf-8", errors="replace"
        )
        parser = Metadata()
        parser.feed(page)

        titre = html.unescape(
            parser.og_title or parser.title
        ).strip()

        txt = normaliser(titre)

        if (
            any(c in txt for c in CATEGORIES)
            and not any(e in txt for e in EXCLUSIONS)
        ):
            trouves.append((titre, url))
            print(f"[{n}] CIBLE : {titre[:95]}")
        else:
            print(f"[{n}] Ignore")

        state["examined"].append(url)
        sauvegarder(state)

    except Exception as exc:
        print(f"[{n}] Erreur : {type(exc).__name__}")
        if isinstance(exc, urllib.error.HTTPError) and exc.code in (403, 429):
            print("Acces limite : arret du lot.")
            break

    time.sleep(2)

ancien = {}
if OUTPUT.exists():
    with OUTPUT.open(encoding="utf-8", newline="") as f:
        ancien = {
            row["url"]: row["titre"]
            for row in csv.DictReader(f)
        }

for titre, url in trouves:
    ancien[url] = titre

with OUTPUT.open("w", encoding="utf-8", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["titre", "url"])
    writer.writerows((titre, url) for url, titre in ancien.items())

print("\nBILAN")
print("Nouvelles references ciblees :", len(trouves))
print("Total candidats conserves :", len(ancien))
print("Total fiches examinees :", len(state["examined"]))
print("Aucun ajout PriceBuddy.")
