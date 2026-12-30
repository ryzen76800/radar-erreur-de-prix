#!/usr/bin/env python3
"""Scanner de pages categorie (RAM, cartes graphiques, processeurs, cartes meres) -> SQLite -> Discord.

Independant de PriceBuddy. Une page categorie = des dizaines de produits en 1 requete.
- Respecte robots.txt, pause entre les requetes.
- Alerte "BAISSE" si prix <= mediane 30 j (hors 24 h) x (1 - SEUIL), >= 3 jours d'historique.
- Alerte "CIBLE" par famille : RAM DDR5 >= 32 Go sous PRIX_GO_MAX EUR/Go,
  cartes graphiques et processeurs sous leur prix cible (CIBLES_PRIX).
- Ignore les ruptures. Pas de doublon (re-alerte si -3 % de plus ou apres 7 jours).
- Comparaison entre sites : une baisse n'est signalee que si le meme produit n'est pas
  moins cher sur un autre site ; les prix des autres sites sont indiques dans l'alerte.
- Alerte si un site ne renvoie plus aucun produit (lecteur casse ou blocage).

Usage :
  python3 scanner_categories.py --dry-run   # lit et affiche, n'enregistre et n'envoie rien
  python3 scanner_categories.py             # enregistre l'historique et envoie les alertes
"""
import argparse, html, json, os, re, sqlite3, statistics, sys, time, unicodedata
import urllib.error, urllib.request, urllib.robotparser
from pathlib import Path

import journal
import revente
import verification

ROOT = Path(__file__).resolve().parent
DB = ROOT / "data" / "scanner.db"
STATE = ROOT / "data" / "scanner_state.json"
WEBHOOK_FILE = ROOT / "discord"
UA = "Mozilla/5.0 (compatible; RadarPrix/1.0; personal price monitoring)"
PAUSE = 5                 # secondes entre deux requetes
SEUIL = float(os.environ.get("SEUIL_BAISSE", "50")) / 100   # composants du PC
SEUIL_AUTRES = 0.80   # grosses affaires (tout le reste)
PRIX_GO_MAX = 6.25        # 200 EUR pour 32 Go
PRIX_BARRETTE_16 = 100    # une barrette de 16 Go seule
MIN_JOURS = 3
MAX_ALERTES = 10

TA = "https://www.topachat.com/pages/produits_cat_est_micro_puis_rubrique_est_{}_puis_ordre_est_P_puis_sens_est_ASC_puis_mc_est_{}.html"
LD = "https://www.ldlc.com/informatique/pieces-informatique/"
SOURCES = [
    {"site": "Top Achat", "lecteur": "topachat", "base": "https://www.topachat.com", "famille": "ram",
     "url": TA.format("wme_ddr5", "ram%20ddr5")},
    {"site": "LDLC", "lecteur": "ldlc", "base": "https://www.ldlc.com", "famille": "ram",
     "url": LD + "memoire-pc/c4703/+fv133-20073.html"},
    {"site": "Materiel.net", "lecteur": "materiel", "base": "https://www.materiel.net", "famille": "ram",
     "url": "https://www.materiel.net/memoire/l442/+fv133-20073/?sort=1"},
    {"site": "Top Achat", "lecteur": "topachat", "base": "https://www.topachat.com", "famille": "gpu",
     "url": TA.format("wgfx_pcie", "rtx%205070%20ti")},
    {"site": "Top Achat", "lecteur": "topachat", "base": "https://www.topachat.com", "famille": "gpu",
     "url": TA.format("wgfx_pcie", "rx%209070%20xt")},
    {"site": "LDLC", "lecteur": "ldlc", "base": "https://www.ldlc.com", "famille": "gpu",
     "url": LD + "carte-graphique-interne/c4684/"},
    {"site": "LDLC", "lecteur": "ldlc", "base": "https://www.ldlc.com", "famille": "cpu",
     "url": LD + "processeur/c4300/"},
    {"site": "Top Achat", "lecteur": "topachat", "base": "https://www.topachat.com", "famille": "cpu",
     "url": TA.format("wpr", "ryzen%207")},
    {"site": "Top Achat", "lecteur": "topachat", "base": "https://www.topachat.com", "famille": "mb",
     "url": TA.format("w_cm_am5", "b850")},
    {"site": "LDLC", "lecteur": "ldlc", "base": "https://www.ldlc.com", "famille": "mb",
     "url": LD + "carte-mere/c4293/"},
]

# Prix cibles (EUR) : (nom, motif dans le titre, prix maximum).
CIBLES_PRIX = {
    "gpu": [("RTX 5070 Ti", r"5070\s?Ti", 850), ("RX 9070 XT", r"9070\s?XT", 750)],
    "cpu": [("Ryzen 7 X3D", r"Ryzen 7 (7800X3D|9800X3D)", 330)],
    # Cartes meres : Wi-Fi 7 indique dans le titre d'abord, puis Wi-Fi sans precision.
    # Prix normaux constates (dec. 2026) : 140-180 EUR -> cibles = vraies promos.
    "mb": [("B850 Wi-Fi 7", r"B850(?!M-X).*WI-?FI\s?7|B850(?!M-X).*\bBE\d", 160),
           ("B850 Wi-Fi", r"B850(?!M-X).*WI-?FI", 120)],
}


# ---------- Lecteurs par site ----------

def lire_topachat(page, base):
    produits = []
    for bloc in page.split('class="product-list__product-wrapper')[1:]:
        ref = re.search(r'id="(in\d+)"', bloc)
        lien = re.search(r'href="(/pages/detail2_[^"]+\.html)"', bloc)
        titre = re.search(r'aria-label="([^"]+)"', bloc)
        prix = re.search(r'class="product__price[^"]*">\s*((?:[\d\s.,\u202f]|&nbsp;)+)\s*€', bloc)
        if not (ref and lien and titre and prix):
            continue
        sous = re.search(r'class="product__sublabel[^"]*">([^<]+)<', bloc)
        dispo = re.search(r'data-code="([^"]+)"', bloc)
        produits.append({
            "ref": ref.group(1), "url": base + lien.group(1),
            "titre": html.unescape(titre.group(1)).strip(),
            "detail": html.unescape(sous.group(1)).strip() if sous else "",
            "prix": float(prix.group(1).replace("&nbsp;", "").replace("\u202f", "").replace(" ", "").replace(",", ".")),
            "dispo": dispo.group(1) if dispo else "",
        })
    return produits


def lire_ldlc(page, base):
    """Liste structuree schema.org (ItemList) des pages categorie LDLC."""
    produits = []
    for bloc in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            d = json.loads(bloc.strip())
        except ValueError:
            continue
        for o in (d if isinstance(d, list) else [d]):
            if not (isinstance(o, dict) and o.get("@type") == "ItemList"):
                continue
            for el in o.get("itemListElement", []):
                it = el.get("item", {}) if isinstance(el, dict) else {}
                of = it.get("offers") or {}
                of = of[0] if isinstance(of, list) and of else of
                ref = re.search(r"(PB\d+)", str(it.get("url", "")))
                if not (ref and it.get("name") and of.get("price")):
                    continue
                dispo = str(of.get("availability", "")).rsplit("/", 1)[-1]
                produits.append({
                    "ref": ref.group(1), "url": it["url"], "titre": html.unescape(it["name"]).strip(),
                    "detail": "", "prix": float(str(of["price"]).replace(",", ".")),
                    "dispo": {"InStock": "in-stock", "OutOfStock": "out-of-stock"}.get(dispo, dispo),
                })
    return produits


def lire_materiel(page, base):
    produits = []
    morceaux = re.split(r'data-id="(AR\d+)"', page)
    for ref_id, bloc in zip(morceaux[1::2], morceaux[2::2]):
        ref = re.match(r"(AR\d+)", ref_id)
        lien = re.search(r'href="(https://www\.materiel\.net/produit/\d+\.html)"', bloc)
        titre = re.search(r'class="c-product__title[^"]*">([^<]+)<', bloc)
        prix = None
        for classe, euros, cents in re.findall(r'class="(o-product__price[^"]*)">\s*((?:[\d\s\u202f]|&nbsp;)+)€<sup>(\d{2})</sup>', bloc):
            if "old" not in classe and "strike" not in classe:
                prix = float(euros.replace("&nbsp;", "").replace("\u202f", "").replace(" ", "") + "." + cents)
                break
        if not (ref and lien and titre and prix):
            continue
        specs = re.search(r'class="product-specs">([^<]+)<', bloc)
        texte = re.sub(r"<[^>]+>", " ", bloc).lower()
        dispo = "out-of-stock" if re.search(r"rupture|indisponible|epuis|épuis", texte) else ""
        produits.append({
            "ref": ref.group(1), "url": lien.group(1), "titre": html.unescape(titre.group(1)).strip(),
            "detail": html.unescape(specs.group(1)).strip() if specs else "", "prix": prix, "dispo": dispo,
            "marketplace": 'data-is-marketplace="1"' in bloc[:400],
        })
    return produits


def lire_ledenicheur(page, base):
    """Fiche produit LeDenicheur : prix le plus bas (JSON-LD) + historique des prix integre.

    L'historique sert de reference immediate (mediane des 90 derniers jours) :
    pas besoin d'attendre 3 jours d'historique local pour detecter une baisse."""
    produit = None
    for bloc in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            d = json.loads(bloc.strip())
        except ValueError:
            continue
        for o in (d if isinstance(d, list) else [d]):
            if isinstance(o, dict) and o.get("@type") == "Product" and isinstance(o.get("offers"), dict):
                produit = o
    if not produit or not produit["offers"].get("lowPrice"):
        return []
    of = produit["offers"]
    prix = float(of["lowPrice"])
    pid = re.search(r"p=(\d+)", str(of.get("url", ""))) or re.search(r"/p/(\d+)", str(of.get("url", "")))
    txt = page.replace('\\"', '"')
    historique = [(nom, date, actif == "true", int(centimes) / 100) for nom, date, actif, centimes in re.findall(
        r'"shopName":"([^"]+)","date":"([0-9T:.\-]+)Z?","name":"[^"]*","active":(true|false),"price":(\d+)', txt)]
    limite = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 90 * 86400))
    recents = sorted(px for _, date, _, px in historique if date[:10] >= limite and px > 0)
    marchand = next((nom for nom, _, actif, px in sorted(historique, key=lambda h: h[1], reverse=True)
                     if actif and abs(px - prix) < 0.01), "")
    return [{
        "ref": "LD" + (pid.group(1) if pid else str(abs(hash(produit.get("name", ""))))),
        "url": of.get("url") or produit.get("url", ""),
        "titre": html.unescape(produit.get("name", "")).strip(),
        "detail": f"{of.get('offerCount', '?')} offres" + (f", moins cher chez {marchand}" if marchand else ""),
        "prix": prix,
        "dispo": "in-stock" if of.get("offerCount") else "out-of-stock",
        "ref_hist": statistics.median(recents) if len(recents) >= 5 else None,
    }]


def lire_ledenicheur_liste(page, base):
    """Page categorie LeDenicheur : une carte par produit (lien, nom, caracteristiques, prix le plus bas)."""
    produits = []
    for bloc in page.split('<li data-test="ProductGridCard"')[1:]:
        pid = re.search(r'href="/product\.php\?p=(\d+)"', bloc)
        nom = re.search(r'data-test="ProductName">([^<]+)<', bloc)
        prix = re.search(r'>\s*(\d{1,3}(?:[\s\u202f\xa0]\d{3})*,\d{2})\s*(?:&nbsp;|\xa0)?€\s*<', bloc)
        if not (pid and nom and prix):
            continue
        props = re.search(r'class="Properties[^"]*"><span[^>]*>([^<]+)<', bloc)
        produits.append({
            "ref": "LD" + pid.group(1), "url": f"{base}/product.php?p={pid.group(1)}",
            "titre": html.unescape(nom.group(1)).strip(),
            "detail": html.unescape(props.group(1)).strip() if props else "",
            "prix": float(re.sub(r"[\s\u202f\xa0]", "", prix.group(1)).replace(",", ".")),
            "dispo": "in-stock",
        })
    return produits


HIST = ROOT / "data" / "ledenicheur_historique.json"
MAX_FICHES_PAR_PASSAGE = 3   # par categorie : chaque passage reste sous 10 minutes


def enrichir_historique(produits, dry_run=False):
    """Ajoute la mediane 90 j (fiche produit) aux produits d'une liste LeDenicheur.
    Chaque fiche est relue au plus une fois par jour, et 5 fiches au maximum par passage."""
    try:
        cache = json.loads(HIST.read_text())
    except (FileNotFoundError, ValueError):
        cache = {}
    lues = 0
    for p in sorted(produits, key=lambda x: cache.get(x["ref"], {}).get("ts", 0)):
        info = cache.get(p["ref"])
        if (not info or time.time() - info["ts"] > 86400) and lues < MAX_FICHES_PAR_PASSAGE:
            time.sleep(PAUSE)
            lues += 1
            try:
                fiche = lire_ledenicheur(telecharger(p["url"]), "https://ledenicheur.fr")
                info = {"ref_hist": fiche[0]["ref_hist"] if fiche else None,
                        "marchand": fiche[0]["detail"] if fiche else "", "ts": time.time()}
                cache[p["ref"]] = info
            except Exception as e:
                print(f"  fiche {p['ref']} illisible ({type(e).__name__})")
        if info:
            p["ref_hist"] = info.get("ref_hist")
            if info.get("marchand"):
                p["detail"] = info["marchand"]
    if not dry_run:
        HIST.parent.mkdir(parents=True, exist_ok=True)
        HIST.write_text(json.dumps(cache, indent=1))
    return lues


LECTEURS = {"topachat": lire_topachat, "ldlc": lire_ldlc, "materiel": lire_materiel,
            "ledenicheur": lire_ledenicheur, "ledenicheur_liste": lire_ledenicheur_liste}

# Categories LDLC en mode "grosses affaires" (fichier categories_ldlc.json :
# [{"url": "https://www.ldlc.com/...", "nom": "Consoles"}, ...]) : tous les produits
# de la categorie sont suivis, et seule une chute d'au moins 80 % sous la mediane 30 j
# (ou une marge de revente estimee) declenche une alerte.
# LeDenicheur est protege par Cloudflare (HTTP 403) depuis le 18/12/2026 : sources retirees.
CATEGORIES_LD = ROOT / "categories_ldlc.json"
if CATEGORIES_LD.exists():
    for _c in json.loads(CATEGORIES_LD.read_text(encoding="utf-8")):
        SOURCES.append({"site": "LDLC", "lecteur": "ldlc", "base": "https://www.ldlc.com",
                        "famille": _c["nom"], "mode": "baisse", "url": _c["url"]})


# ---------- Analyse RAM ----------

def capacite_go(texte):
    """Capacite totale en Go : '2 x 16 Go' -> 32, '32 Go (2x16Go)' -> 32, '8 Go' -> 8."""
    t = texte.lower().replace("gb", "go")
    kit = re.search(r"(\d+)\s*x\s*(\d+)\s*go", t)
    if kit:
        return int(kit.group(1)) * int(kit.group(2))
    simple = re.search(r"(\d+)\s*go", t)
    return int(simple.group(1)) if simple else None


def nb_barrettes(texte):
    """'2 x 16 Go' -> 2 ; '16 Go' -> 1."""
    kit = re.search(r"(\d+)\s*x\s*\d+\s*g[ob]", texte.lower())
    return int(kit.group(1)) if kit else 1


def ram_bureau(p, mini):
    t = (p["titre"] + " " + p["detail"]).lower()
    if "ddr5" not in t or re.search(r"so-?dimm|portable|laptop|notebook", t):
        return False
    capa = capacite_go(p["titre"])
    return capa is not None and capa >= mini


def ram_bureau_32(p):
    return ram_bureau(p, 32)


def barrette_16(p):
    """Une seule barrette de 16 Go (strategie : en ajouter une identique plus tard)."""
    return ram_bureau(p, 16) and capacite_go(p["titre"]) == 16 and nb_barrettes(p["titre"]) == 1


# Composants du PC : seuil de baisse a 50 %. Tout le reste (consoles, ecrans, PC complets,
# portables, tablettes...) : 80 %, pour ne garder que les tres grosses offres.
COMPOSANT_PC = (r"carte graphique|\brtx\b|radeon|geforce|\brx ?\d{4}|processeur|ryzen|intel core|core ultra|"
                r"\bddr[45]\b|memoire pc|carte mere|\b[abx]\d{3}m?\b|\bssd\b|nvme|alimentation|boitier pc|"
                r"ventirad|watercooling|refroidissement")
PAS_COMPOSANT = r"pc portable|laptop|notebook|pc gamer|pc gaming|pc fixe|ordinateur|mini pc|unite centrale|barebone|tablette|console"


def est_composant_pc(titre):
    t = titre.lower()
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))
    return bool(re.search(COMPOSANT_PC, t)) and not re.search(PAS_COMPOSANT, t)


def correspond(famille, p):
    """Le produit fait-il partie de ce qu'on cherche dans cette famille ?"""
    if famille == "ram":
        return ram_bureau_32(p) or barrette_16(p)
    return any(re.search(m, p["titre"], re.I) for _, m, _ in CIBLES_PRIX.get(famille, []))


def cible_atteinte(famille, p):
    """Renvoie (libelle, detail) si le prix cible est atteint, sinon None."""
    if famille == "ram":
        if ram_bureau_32(p):
            prix_go = p["prix"] / capacite_go(p["titre"])
            if prix_go <= PRIX_GO_MAX:
                return "RAM DDR5", f"{eur(prix_go)}/Go, cible ≤ {eur(PRIX_GO_MAX)}/Go"
        elif barrette_16(p) and p["prix"] <= PRIX_BARRETTE_16:
            return "Barrette DDR5 16 Go", f"cible ≤ {eur(PRIX_BARRETTE_16)}"
        return None
    for nom, motif, maxi in CIBLES_PRIX.get(famille, []):
        if re.search(motif, p["titre"], re.I) and p["prix"] <= maxi:
            return nom, f"cible ≤ {eur(maxi)}"
    return None


def en_stock(p):
    """En stock et vendu par le marchand lui-meme (pas de vendeur tiers)."""
    return p["dispo"] not in ("out-of-stock", "outofstock", "unavailable", "OutOfStock", "SoldOut") \
        and not p.get("marketplace")


# ---------- Reseau ----------

_robots = {}


def autorise(url, base):
    """robots.txt selon la RFC 9309, lu avec la signature du radar (et non Python-urllib) :
    2xx -> regles appliquees ; 4xx -> acces permis ; 5xx ou reseau -> abstention."""
    if base not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        req = urllib.request.Request(base + "/robots.txt", headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                rp.parse(r.read(500_000).decode("utf-8", "replace").splitlines())
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                rp.allow_all = True
            else:
                rp = None
        except Exception:
            rp = None
        _robots[base] = rp
    rp = _robots[base]
    return rp is not None and rp.can_fetch("RadarPrix", url)


def telecharger(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "fr-FR,fr;q=0.9"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read(8_000_000).decode("utf-8", "replace")


# ---------- Base SQLite ----------

def ouvrir_db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS offres (site TEXT, ref TEXT, url TEXT, titre TEXT, detail TEXT,
                                           PRIMARY KEY (site, ref));
        CREATE TABLE IF NOT EXISTS prix (site TEXT, ref TEXT, prix REAL, dispo TEXT,
                                         ts INTEGER DEFAULT (strftime('%s','now')));
        CREATE INDEX IF NOT EXISTS idx_prix ON prix (site, ref, ts);
    """)
    return con


def purger_historique(con):
    """Ne garde que 90 jours de prix (la reference n'utilise que 30 jours)."""
    con.execute("DELETE FROM prix WHERE ts < strftime('%s','now') - 90*86400")


def reference(con, site, ref):
    lignes = con.execute("""
        SELECT date(ts, 'unixepoch'), AVG(prix) FROM prix
        WHERE site=? AND ref=? AND prix > 0
          AND ts >= strftime('%s','now') - 30*86400 AND ts < strftime('%s','now') - 86400
        GROUP BY date(ts, 'unixepoch')""", (site, ref)).fetchall()
    if len(lignes) < MIN_JOURS:
        return None
    return statistics.median(moy for _, moy in lignes)


# ---------- Discord ----------

SALONS = {"general": "DISCORD_WEBHOOK_URL", "pc": "DISCORD_WEBHOOK_PC", "revente": "DISCORD_WEBHOOK_REVENTE"}


def webhook(salon="general"):
    """Lien du salon demande ; sans lien dedie, le salon principal (DISCORD_WEBHOOK_URL)."""
    liens = {}
    for ligne in WEBHOOK_FILE.read_text().splitlines():
        if "=" in ligne:
            nom, url = ligne.split("=", 1)
            url = url.strip().strip('"')
            if re.fullmatch(r"https://discord(app)?\.com/api(/v\d+)?/webhooks/\d+/[A-Za-z0-9_-]+", url):
                liens[nom.strip()] = url
    url = liens.get(SALONS.get(salon, ""), liens.get("DISCORD_WEBHOOK_URL"))
    if not url:
        raise SystemExit("Webhook Discord invalide.")
    return url


def salon(a):
    """pc : composants de la config et prix cibles ; revente : marge estimee ; general : le reste."""
    if a["type"] == "CIBLE" or (a.get("src", {}).get("mode") != "baisse" and est_composant_pc(a["produit"]["titre"])):
        return "pc"
    return "revente" if a.get("revente") else "general"


def envoyer(message, url):
    corps = json.dumps({"content": message[:1950], "allowed_mentions": {"parse": []}}).encode()
    req = urllib.request.Request(url + "?wait=true", data=corps, method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "RadarPrix/2.0"})
    for essai in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20):
                return
        except urllib.error.HTTPError as e:
            if e.code == 429 and essai < 2:
                time.sleep(5)
                continue
            raise RuntimeError(f"Discord a refuse le message (HTTP {e.code})") from None


def eur(x):
    return f"{x:,.2f} €".replace(",", " ").replace(".", ",")


def texte_alerte(a):
    p = a["produit"]
    if a["type"] == "BAISSE" and salon(a) == "revente" and a["baisse"] < SEUIL_AUTRES * 100:
        entete = f"💰 **OPPORTUNITE DE REVENTE — BAISSE DE {a['baisse']:.0f} %** — {a['site']}"
    elif a["type"] == "BAISSE":
        entete = f"🚨 **BAISSE DE {a['baisse']:.0f} %** — {a['site']} — erreur de prix possible"
    else:
        entete = f"🎯 **PRIX CIBLE ATTEINT : {a['libelle']}** — {a['site']} ({a['detail']})"
    lignes = [entete, f"**{p['titre'][:200]}**", f"Prix : **{eur(p['prix'])}**"]
    if a.get("ref"):
        lignes.append(f"Reference (prix median recent) : {eur(a['ref'])} (−{(1 - p['prix'] / a['ref']) * 100:.0f} %)")
    if a.get("ailleurs"):
        lignes.append("Ailleurs : " + " · ".join(f"{q['site']} {eur(q['prix'])}" for q in a["ailleurs"]))
    if a.get("revente"):
        lignes.append(revente.texte(a["revente"]))
    if "verif" in a:
        lignes.append(verification.mention(a["verif"]))
    lignes += [p["url"], "_Verifie le prix, le vendeur et le stock sur la fiche avant d'acheter._"]
    return "\n".join(lignes)


def texte_groupe(libelle, groupe):
    """Un message pour toutes les offres d'un meme type de cible (3 moins cheres affichees)."""
    detail = groupe[0]["detail"]
    lignes = [f"🎯 **PRIX CIBLE ATTEINT : {libelle}** — {len(groupe)} offre(s) ({detail})"]
    for a in groupe[:3]:
        p = a["produit"]
        lignes.append(f"• **{eur(p['prix'])}** — {a['site']} — {p['titre'][:90]}\n  {p['url']}")
    if len(groupe) > 3:
        lignes.append(f"… et {len(groupe) - 3} autre(s) offre(s).")
    lignes.append("_Verifie le prix, le vendeur et le stock sur la fiche avant d'acheter._")
    return "\n".join(lignes)


# ---------- Comparaison entre sites ----------

# Mots sans valeur pour reconnaitre un produit (articles, "garantie 2 ans"...).
MOTS_VIDES = {"de", "du", "des", "la", "le", "les", "un", "une", "et", "en", "avec", "pour",
              "sur", "par", "au", "aux", "a", "d", "l", "garantie", "ans", "an"}
# Variantes qui changent le produit : elles doivent etre identiques sur les deux sites.
VARIANTES = {"ti", "super", "xt", "xtx", "gre", "x3d", "pro", "max", "plus", "ultra", "lite",
             "se", "slim", "mini", "air", "digital", "edition", "oled", "lcd", "oc", "bulk",
             "pack", "reconditionne", "occasion", "reconditionnee", "rgb", "argb", "neo", "wifi",
             "noir", "noire", "blanc", "blanche", "gris", "grise", "rouge", "bleu", "bleue",
             "vert", "verte", "jaune", "rose", "argent", "or", "dore", "doree", "violet",
             "violette", "orange", "minuit", "titane", "naturel", "transparent", "multicolore"}


def signature(titre):
    """Empreinte d'un titre produit : les memes mots, quelle que soit la boutique.

    'G.Skill Ripjaws 32 Go (2 x 16 Go) DDR5 6000 MHz CL36 - Blanc' et
    'DDR5 G.Skill Ripjaws - 32 Go (2 x 16 Go) 6000 MHz - CAS 36 - Blanc'
    donnent le meme ensemble de mots."""
    t = unicodedata.normalize("NFKD", titre.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"\bgarantie\s+\d+\s*ans?\b", "", t)
    t = re.sub(r"\b(\d+)\s*x\s*(\d+)\s*(go|gb|to|tb)\b", lambda m: f"{m.group(1)}x{m.group(2)}{m.group(3)[0]}o", t)
    t = re.sub(r"\b(\d+)\s*(go|gb|to|tb)\b", lambda m: f"{m.group(1)}{m.group(2)[0]}o", t)
    t = re.sub(r"\b(\d+)\s*(mhz|ghz)\b", lambda m: f"{m.group(1)}{m.group(2)}", t)
    t = re.sub(r"\b(?:cl|cas)\s*-?\s*(\d+)(?:[-/]\d+){0,3}\b", r"cl\1", t)
    t = re.sub(r"\bwi[-\s]?fi\s*(7|6e|6|5)\b", r"wifi\1", t)
    t = re.sub(r"\bwi[-\s]?fi\b", "wifi", t)
    t = re.sub(r"[^a-z0-9.\-]+", " ", t)
    mots = set()
    for mot in t.split():
        mot = mot.strip(".-")
        if not mot or mot in MOTS_VIDES or (len(mot) == 1 and mot in "adl"):
            continue
        mots.add(mot)
    return frozenset(mots)


def signature_utile(sig):
    return len(sig) >= 3 and any(c.isdigit() for mot in sig for c in mot)


def meme_produit(sa, sb):
    """Deux signatures designent-elles le meme produit ? Prudent : les chiffres (capacite,
    modele, frequence, latence) et les variantes (couleur, Wi-Fi, Ti, Pro...) doivent etre
    identiques, et les mots communs doivent etre tres majoritaires."""
    if len(sa) < 3 or len(sb) < 3:
        return False
    chiffres_a = {m for m in sa if any(c.isdigit() for c in m)}
    chiffres_b = {m for m in sb if any(c.isdigit() for c in m)}
    if not chiffres_a or chiffres_a != chiffres_b:
        return False
    if (sa & VARIANTES) != (sb & VARIANTES):
        return False
    return len(sa & sb) / len(sa | sb) >= 0.75


def croiser_sites(alertes, offres):
    """Compare les baisses detectees aux offres du meme produit vues sur les autres sites.

    - Une baisse est ignoree si un autre site vend le meme produit moins cher.
    - Deux baisses pour le meme produit sur deux sites : seule la moins chere est gardee.
    - Sinon, les prix des autres sites sont ajoutes dans a["ailleurs"].
    offres : liste de couples (site, produit) lus pendant ce passage."""
    vues = []
    for site, q in offres:
        if q["prix"] > 0 and en_stock(q):
            s = signature(q["titre"])
            if signature_utile(s):
                vues.append((site, q, s))

    gardees = [a for a in alertes if a["type"] != "BAISSE"]
    for a in sorted((a for a in alertes if a["type"] == "BAISSE"), key=lambda a: a["produit"]["prix"]):
        p = a["produit"]
        s = signature(p["titre"])
        if not signature_utile(s):
            gardees.append(a)
            continue
        ailleurs = {}
        for site, q, sq in vues:
            if site != a["site"] and meme_produit(s, sq) and (
                    site not in ailleurs or q["prix"] < ailleurs[site]["prix"]):
                ailleurs[site] = dict(q, site=site)
        moins_cher = min(ailleurs.values(), key=lambda q: q["prix"], default=None)
        if moins_cher and moins_cher["prix"] < p["prix"] - 0.01:
            print(f"Baisse ignoree, moins cher ailleurs : {p['titre'][:60]} "
                  f"({eur(p['prix'])} {a['site']}, {eur(moins_cher['prix'])} {moins_cher['site']})")
            continue
        if next((b for b in gardees if b["type"] == "BAISSE" and b["site"] != a["site"]
                 and meme_produit(signature(b["produit"]["titre"]), s)), None):
            print(f"Baisse deja signalee sur un autre site : {p['titre'][:60]} ({a['site']})")
            continue
        if ailleurs:
            a["ailleurs"] = [{"site": q["site"], "prix": q["prix"], "url": q["url"]}
                             for q in sorted(ailleurs.values(), key=lambda q: q["prix"])[:3]]
        gardees.append(a)
    return gardees


# ---------- Programme ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    try:
        etat = json.loads(STATE.read_text())
    except (FileNotFoundError, ValueError):
        etat = {}
    con = ouvrir_db()
    maintenant = time.time()
    alertes, messages = [], []
    offres_vues = []          # (site, produit) de ce passage, pour comparer les sites

    for i, src in enumerate(SOURCES):
        if i:
            time.sleep(PAUSE)
        if not autorise(src["url"], src["base"]):
            print(f"{src['site']} : page interdite par robots.txt, ignoree.")
            continue
        try:
            produits = LECTEURS[src["lecteur"]](telecharger(src["url"]), src["base"])
        except Exception as e:
            produits = []
            print(f"{src['site']} : echec de lecture ({type(e).__name__})")
        produits = list({p["ref"]: p for p in produits}.values())
        offres_vues.extend((src["site"], p) for p in produits)
        fam = src["famille"]
        nb_lus = len(produits)
        ram = [p for p in produits if correspond(fam, p)]
        if src["lecteur"] == "ledenicheur_liste":
            # Mode cible : seuls les modeles de la config PC. Mode baisse : tous les produits populaires.
            if src.get("mode") == "baisse":
                ram = produits
            produits = ram
            n = enrichir_historique(produits, args.dry_run)
            print(f"  LeDenicheur : {len(produits)} modeles cibles decouverts, {n} fiche(s) d'historique relue(s)")
        print(f"{src['site']} [{fam}] : {nb_lus} produits lus, dont {len(ram)} correspondant a la recherche")

        if not nb_lus:
            cle = "panne_" + src["lecteur"] + "_" + fam
            if maintenant - etat.get(cle, 0) > 12 * 3600:
                messages.append(f"⚠️ **Scanner** : aucun produit lu sur {src['site']} [{fam}] (page modifiee ou blocage).")
                etat[cle] = maintenant
            continue

        for p in produits:
            if not args.dry_run:
                con.execute("INSERT OR REPLACE INTO offres VALUES (?,?,?,?,?)",
                            (src["site"], p["ref"], p["url"], p["titre"], p["detail"]))
                con.execute("INSERT INTO prix (site, ref, prix, dispo) VALUES (?,?,?,?)",
                            (src["site"], p["ref"], p["prix"], p["dispo"]))
            if p["prix"] <= 0 or not en_stock(p):
                continue
            ref = reference(con, src["site"], p["ref"]) or p.get("ref_hist")
            seuil = SEUIL if (src.get("mode") != "baisse" and est_composant_pc(p["titre"])) else SEUIL_AUTRES
            est = revente.estimer(p["titre"], p["prix"], ref) if ref else None
            pc = src.get("mode") != "baisse" and est_composant_pc(p["titre"])
            if ref and (p["prix"] <= ref * (1 - seuil) or (est and not pc)):
                alertes.append({"type": "BAISSE", "site": src["site"], "produit": p, "ref": ref,
                                "baisse": (1 - p["prix"] / ref) * 100, "src": src, "revente": est})
            else:
                c = cible_atteinte(fam, p)
                if c:
                    alertes.append({"type": "CIBLE", "site": src["site"], "produit": p, "ref": ref,
                                    "libelle": c[0], "detail": c[1]})
        if args.dry_run:
            print("  Les 3 moins chers correspondants (en stock) :")
            for p in sorted((p for p in ram if en_stock(p)), key=lambda p: p["prix"])[:3]:
                hist = f" | mediane 90 j : {p['ref_hist']:.0f} EUR" if p.get("ref_hist") else ""
                print(f"   {p['prix']:>8.2f} EUR  {p['titre'][:70]}  ({p['detail']}{hist})" if p.get("ref_hist") or src["lecteur"] == "ledenicheur"
                      else f"   {p['prix']:>8.2f} EUR  {p['titre'][:80]}")
    alertes = croiser_sites(alertes, offres_vues)
    if not args.dry_run:
        purger_historique(con)
    con.commit()

    vus = etat.setdefault("alertes", {})
    a_envoyer = []
    for a in alertes:
        cle = a["site"] + "|" + a["produit"]["ref"]
        prec = vus.get(cle)
        if prec and maintenant - prec["ts"] < 7 * 86400 and a["produit"]["prix"] > prec["prix"] * 0.97:
            continue
        if journal.deja_envoye(a["produit"]["url"], a["produit"]["prix"]):
            print(f"Deja signale par une autre source : {a['produit']['titre'][:60]}")
            continue
        a_envoyer.append(a)

    # Double verification des baisses (les erreurs de prix sont rares, les erreurs de lecture non).
    relus = {}
    for a in [a for a in a_envoyer if a["type"] == "BAISSE"][:MAX_ALERTES]:
        p = a["produit"]
        a["verif"] = verification.prix_sur_fiche(p["url"], p["prix"])
        if a["verif"] is True:
            continue
        # Fiche muette ou illisible : on relit la page d'origine pour ecarter un affichage passager.
        src = a["src"]
        if src["url"] not in relus:
            time.sleep(PAUSE)
            try:
                relus[src["url"]] = {q["ref"]: q for q in LECTEURS[src["lecteur"]](telecharger(src["url"]), src["base"])}
            except Exception:
                relus[src["url"]] = None
        page2 = relus[src["url"]]
        q = page2.get(p["ref"]) if page2 is not None else None
        if page2 is not None and (q is None or not en_stock(q) or abs(q["prix"] - p["prix"]) > p["prix"] * 0.02):
            print(f"Baisse non confirmee a la relecture, ignoree : {p['titre'][:60]} ({p['prix']} EUR)")
            a_envoyer.remove(a)

    # Baisses : un message par produit (rares). Cibles : un seul message par type,
    # avec les 3 offres les moins cheres, pour ne pas inonder Discord.
    envois = [([a], texte_alerte(a)) for a in a_envoyer if a["type"] == "BAISSE"][:MAX_ALERTES]
    groupes = {}
    for a in a_envoyer:
        if a["type"] == "CIBLE":
            groupes.setdefault(a["libelle"], []).append(a)
    for libelle, groupe in groupes.items():
        groupe.sort(key=lambda a: a["produit"]["prix"])
        envois.append((groupe, texte_groupe(libelle, groupe)))
    messages = [m for _, m in envois] + messages

    if args.dry_run:
        print("\n=== SIMULATION : rien n'est enregistre ni envoye ===")
        for i, m in enumerate(messages):
            print(f"\n[salon {salon(envois[i][0][0]) if i < len(envois) else 'general'}]\n" + m)
        if not messages:
            print("Aucune alerte.")
        return 0

    url = webhook() if messages else None
    for groupe, m in envois:
        envoyer(m, webhook(salon(groupe[0])))
        for a in groupe:
            vus[a["site"] + "|" + a["produit"]["ref"]] = {"prix": a["produit"]["prix"], "ts": maintenant}
            journal.noter("scanner:" + a["site"], a["type"], a["produit"]["url"], a["produit"]["titre"],
                          a["produit"]["prix"], a.get("ref"), a.get("verif"))
        time.sleep(1)
    for m in messages[len(envois):]:
        envoyer(m, url)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(etat, indent=1))
    tmp.replace(STATE)
    print(f"Messages envoyes : {len(messages)}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, sqlite3.Error) as e:
        print("ECHEC :", type(e).__name__, str(e)[:200])
        sys.exit(1)
