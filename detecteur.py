#!/usr/bin/env python3
"""Detecteur independant de baisses de prix pour PriceBuddy -> Discord.

Lecture seule de la base PriceBuddy (uniquement des SELECT, via docker exec).
- Reference = mediane des moyennes journalieres sur 30 jours, hors dernieres 24 h.
- Alerte "BAISSE" si prix actuel <= reference x (1 - SEUIL), avec historique suffisant.
- Alerte "CIBLE" si un produit de cibles.json passe sous son prix maximum.
- Ignore les prix <= 0 et les produits en rupture (out_of_stock).
- Pas de doublon : une URL n'est re-signalee que si le prix baisse encore de 3 %
  ou apres 7 jours.
- Surveillance : alerte si PriceBuddy ne releve plus de prix depuis 3 h,
  et petit bilan quotidien.

Usage :
  python3 detecteur.py --dry-run   # affiche sans rien envoyer ni enregistrer
  python3 detecteur.py             # envoie sur Discord
  python3 detecteur.py --test-discord  # envoie un message de test
"""
import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import journal
import revente
import verification

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "data" / "detecteur_state.json"
CIBLES = ROOT / "cibles.json"
WEBHOOK_FILE = ROOT / "discord"
DB_CONTAINER = os.environ.get("PB_DB_CONTAINER", "pricebuddy-database-1")

SEUIL = float(os.environ.get("SEUIL_BAISSE", "50")) / 100          # composants du PC
SEUIL_AUTRES = 0.80   # tout le reste
MIN_JOURS = 3            # jours distincts d'historique (hors 24 h)
MIN_RELEVES = 5          # releves dans la fenetre de reference
FRAICHEUR_H = 3          # prix actuel releve il y a moins de 3 h
REALERTE_BAISSE = 0.97   # re-alerter si encore -3 %
REALERTE_JOURS = 7
MAX_ALERTES = 10         # par execution
PARIS = ZoneInfo("Europe/Paris")


# ---------- Lecture base (SELECT uniquement) ----------

def sql(query):
    if not query.lstrip().upper().startswith("SELECT"):
        raise ValueError("Requete refusee : lecture seule")
    cmd = ["docker", "exec", "-i", DB_CONTAINER, "sh", "-c",
           'MYSQL_PWD="$MYSQL_PASSWORD" exec mysql -upricebuddy pricebuddy -B -N --default-character-set=utf8mb4']
    out = subprocess.run(cmd, input=query, capture_output=True, text=True, errors="replace", timeout=120)
    if out.returncode != 0:
        raise RuntimeError("Lecture MySQL impossible : " + out.stderr.strip()[:200])
    return [line.split("\t") for line in out.stdout.splitlines() if line]


Q_ACTUELS = """
SELECT u.id, u.product_id, REPLACE(p.title, '\\t', ' '), u.url, IFNULL(u.availability, ''),
       pr.price, DATE_FORMAT(pr.created_at, '%Y-%m-%d %H:%i:%s'),
       TIMESTAMPDIFF(MINUTE, pr.created_at, NOW())
FROM urls u
JOIN products p ON p.id = u.product_id AND p.paused = 0
JOIN (SELECT url_id, MAX(id) AS mid FROM prices GROUP BY url_id) l ON l.url_id = u.id
JOIN prices pr ON pr.id = l.mid;
"""

Q_JOURNALIER = """
SELECT url_id, DATE(created_at), AVG(price), COUNT(*)
FROM prices
WHERE created_at >= NOW() - INTERVAL 30 DAY
  AND created_at < NOW() - INTERVAL 24 HOUR
  AND price > 0
GROUP BY url_id, DATE(created_at);
"""

Q_SANTE = "SELECT TIMESTAMPDIFF(MINUTE, MAX(created_at), NOW()), COUNT(DISTINCT url_id) FROM prices WHERE created_at > NOW() - INTERVAL 2 HOUR;"


def charger_donnees():
    actuels = []
    for r in sql(Q_ACTUELS):
        actuels.append({
            "url_id": int(r[0]), "product_id": int(r[1]), "titre": r[2], "url": r[3],
            "dispo": r[4], "prix": float(r[5]), "date": r[6], "age_min": int(r[7]),
        })
    jours = {}
    for r in sql(Q_JOURNALIER):
        jours.setdefault(int(r[0]), []).append((float(r[2]), int(r[3])))
    sante = sql(Q_SANTE)
    return actuels, jours, sante[0] if sante else ["NULL", "0"]


# ---------- Analyse ----------

def reference(historique):
    """Mediane des moyennes journalieres, ou None si historique insuffisant."""
    if not historique or len(historique) < MIN_JOURS:
        return None
    if sum(n for _, n in historique) < MIN_RELEVES:
        return None
    return statistics.median(moy for moy, _ in historique)


def charger_cibles():
    if not CIBLES.exists():
        return []
    cibles = json.loads(CIBLES.read_text(encoding="utf-8"))
    for c in cibles:
        c["_re"] = re.compile(c["motif"], re.IGNORECASE)
    return cibles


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


def analyser(actuels, jours, cibles):
    alertes = []
    for a in actuels:
        if a["prix"] <= 0 or a["dispo"] == "out_of_stock" or a["age_min"] > FRAICHEUR_H * 60:
            continue
        ref = reference(jours.get(a["url_id"]))
        seuil = SEUIL if est_composant_pc(a["titre"]) else SEUIL_AUTRES
        est = revente.estimer(a["titre"], a["prix"], ref) if ref else None
        if ref and (a["prix"] <= ref * (1 - seuil) or (est and not est_composant_pc(a["titre"]))):
            alertes.append(dict(a, type="BAISSE", ref=ref, baisse=(1 - a["prix"] / ref) * 100, revente=est))
            continue
        for c in cibles:
            if c["_re"].search(a["titre"]) and a["prix"] <= c["prix_max"]:
                alertes.append(dict(a, type="CIBLE", ref=ref, cible=c["nom"], prix_max=c["prix_max"],
                                    baisse=((1 - a["prix"] / ref) * 100) if ref else None))
                break
    alertes.sort(key=lambda x: (x["type"] != "BAISSE", -(x["baisse"] or 0)))
    return alertes


def deja_signale(alerte, etat, maintenant):
    prec = etat.get("alertes", {}).get(str(alerte["url_id"]))
    if not prec:
        return False
    if maintenant - prec["ts"] > REALERTE_JOURS * 86400:
        return False
    return alerte["prix"] > prec["prix"] * REALERTE_BAISSE


# ---------- Discord ----------

SALONS = {"general": "DISCORD_WEBHOOK_URL", "pc": "DISCORD_WEBHOOK_PC", "revente": "DISCORD_WEBHOOK_REVENTE"}


def webhook(salon="general"):
    """Lien du salon demande ; sans lien dedie, le salon principal (DISCORD_WEBHOOK_URL)."""
    if not WEBHOOK_FILE.exists():
        raise SystemExit("Fichier webhook absent : " + str(WEBHOOK_FILE))
    liens = {}
    for ligne in WEBHOOK_FILE.read_text().splitlines():
        if "=" in ligne:
            nom, url = ligne.split("=", 1)
            url = url.strip().strip('"')
            if re.fullmatch(r"https://discord(app)?\.com/api(/v\d+)?/webhooks/\d+/[A-Za-z0-9_-]+", url):
                liens[nom.strip()] = url
    url = liens.get(SALONS.get(salon, ""), liens.get("DISCORD_WEBHOOK_URL"))
    if not url:
        raise SystemExit("Webhook Discord invalide dans le fichier 'discord'.")
    return url


def envoyer(message, url):
    corps = json.dumps({"content": message[:1950], "allowed_mentions": {"parse": []}}).encode()
    req = urllib.request.Request(url + "?wait=true", data=corps, method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "RadarPrix/2.0"})
    for essai in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                if r.status in (200, 204):
                    return
        except urllib.error.HTTPError as e:
            if e.code == 429 and essai < 2:
                time.sleep(5)
                continue
            raise RuntimeError(f"Discord a refuse le message (HTTP {e.code})") from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise RuntimeError("Discord injoignable") from None


def eur(x):
    return f"{x:,.2f} €".replace(",", " ").replace(".", ",")


def texte_alerte(a):
    dispo = {"in_stock": "en stock", "back_order": "sur commande (delai)"}.get(a["dispo"], a["dispo"] or "inconnue")
    heure = datetime.strptime(a["date"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(PARIS)
    lignes = []
    if a["type"] == "BAISSE" and salon(a) == "revente" and a["baisse"] < SEUIL_AUTRES * 100:
        lignes.append(f"💰 **OPPORTUNITE DE REVENTE — BAISSE DE {a['baisse']:.0f} %**")
    elif a["type"] == "BAISSE":
        lignes.append(f"🚨 **BAISSE DE {a['baisse']:.0f} %** — erreur de prix possible")
    else:
        lignes.append(f"🎯 **PRIX CIBLE ATTEINT** — {a['cible']} (cible ≤ {eur(a['prix_max'])})")
    lignes.append(f"**{a['titre'][:200]}**")
    lignes.append(f"Prix actuel : **{eur(a['prix'])}**")
    if a.get("ref"):
        txt = f"Reference (mediane 30 j) : {eur(a['ref'])}"
        if a.get("baisse") is not None:
            txt += f" (−{a['baisse']:.0f} %)" if a["baisse"] >= 0 else f" (+{-a['baisse']:.0f} %)"
        lignes.append(txt)
    if a["type"] == "BAISSE" and a["prix"] < a["ref"] * 0.05:
        lignes.append("⚠️ Prix tres bas : verifie qu'il ne s'agit pas d'une erreur de lecture.")
    if "verif" in a:
        lignes.append(verification.mention(a["verif"]))
    if a.get("revente"):
        lignes.append(revente.texte(a["revente"]))
    lignes.append(f"Disponibilite : {dispo} · releve a {heure:%H:%M}")
    lignes.append(a["url"])
    lignes.append("_Verifie le prix, le vendeur et le stock sur la fiche avant d'acheter._")
    return "\n".join(lignes)


def salon(a):
    """pc : composants de la config et prix cibles ; revente : marge estimee ; general : le reste."""
    if a["type"] == "CIBLE" or est_composant_pc(a["titre"]):
        return "pc"
    return "revente" if a.get("revente") else "general"


# ---------- Etat ----------

def charger_etat():
    try:
        return json.loads(STATE.read_text())
    except (FileNotFoundError, ValueError):
        return {}


def sauver_etat(etat):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(etat, indent=1))
    os.chmod(tmp, 0o600)
    tmp.replace(STATE)


# ---------- Programme ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--test-discord", action="store_true")
    args = ap.parse_args()

    if args.test_discord:
        envoyer("✅ Test du detecteur de prix : le canal Discord fonctionne.", webhook())
        print("Message de test envoye.")
        return 0

    maintenant = time.time()
    etat = charger_etat()
    actuels, jours, sante = charger_donnees()
    cibles = charger_cibles()
    alertes = analyser(actuels, jours, cibles)

    avec_ref = sum(1 for a in actuels if reference(jours.get(a["url_id"])))
    frais = sum(1 for a in actuels if a["age_min"] <= FRAICHEUR_H * 60)
    retard = None if sante[0] in ("NULL", "") else int(sante[0])
    print(f"Produits : {len(actuels)} | releves < {FRAICHEUR_H} h : {frais} | avec reference : {avec_ref} | "
          f"cibles : {len(cibles)} | alertes candidates : {len(alertes)}")

    a_envoyer = [a for a in alertes if not deja_signale(a, etat, maintenant)
                 and not journal.deja_envoye(a["url"], a["prix"])][:MAX_ALERTES]
    for a in a_envoyer:
        if a["type"] == "BAISSE":
            a["verif"] = verification.prix_sur_fiche(a["url"], a["prix"])
    messages = [texte_alerte(a) for a in a_envoyer]

    # Surveillance : PriceBuddy ne releve plus rien.
    if retard is None or retard > FRAICHEUR_H * 60:
        if maintenant - etat.get("panne_ts", 0) > 6 * 3600:
            messages.append(f"⚠️ **Radar** : aucun prix releve par PriceBuddy depuis "
                            f"{'plus de 2 h' if retard is None else str(retard // 60) + ' h'}. Verifie le serveur.")
            etat["panne_ts"] = maintenant

    # Bilan quotidien apres 9 h (heure de Paris).
    now_paris = datetime.now(PARIS)
    if now_paris.hour >= 9 and etat.get("bilan_jour") != now_paris.date().isoformat():
        messages.append(f"📡 **Bilan radar** : {len(actuels)} produits suivis, {frais} releves dans les "
                        f"{FRAICHEUR_H} dernieres heures, {avec_ref} avec historique suffisant, "
                        f"{len(cibles)} cibles PC. Seuils : −{SEUIL * 100:.0f} % (composants PC), −{SEUIL_AUTRES * 100:.0f} % (reste).")
        etat["bilan_jour"] = now_paris.date().isoformat()

    if args.dry_run:
        print("\n=== SIMULATION : rien n'est envoye ni enregistre ===")
        for i, m in enumerate(messages):
            print(f"\n[salon {salon(a_envoyer[i]) if i < len(a_envoyer) else 'general'}]\n" + m)
        if not messages:
            print("Aucun message a envoyer.")
        return 0

    url = webhook() if messages else None
    for a, m in zip(a_envoyer, messages):
        envoyer(m, webhook(salon(a)))
        etat.setdefault("alertes", {})[str(a["url_id"])] = {"prix": a["prix"], "ts": maintenant}
        journal.noter("pricebuddy", a["type"], a["url"], a["titre"], a["prix"], a.get("ref"), a.get("verif"))
        sauver_etat(etat)
        time.sleep(1)
    for m in messages[len(a_envoyer):]:
        envoyer(m, url)
    sauver_etat(etat)
    print(f"Messages envoyes : {len(messages)}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, ValueError, subprocess.TimeoutExpired) as e:
        print("ECHEC :", type(e).__name__, str(e)[:200])
        sys.exit(1)
