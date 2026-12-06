#!/usr/bin/env python3
"""Recapitulatif hebdomadaire du PC -> Discord.

Pour chaque composant de la configuration, l'offre la moins chere EN STOCK,
tous marchands confondus (scanner de categories + PriceBuddy), le total de la
configuration compare au budget, et l'evolution depuis le recap precedent.

Lecture seule des deux bases. Lance en root (PriceBuddy est lu via docker).
Usage :
  python3 recap_pc.py --dry-run   # affiche le message sans l'envoyer
  python3 recap_pc.py             # envoie sur Discord et memorise les totaux
"""
import argparse
import json
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import detecteur as d
import journal
import scanner_categories as s

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "data" / "recap_state.json"
BUDGET = 1600
FRAIS_FIXES = 210          # alimentation (~110 EUR) + boitier/ventirad (~100 EUR), estimation
FRAICHEUR_H = 3

# (cle, libelle, famille du scanner, motif dans le titre, prix cible)
COMPOSANTS = [
    ("gpu_5070ti", "RTX 5070 Ti", "gpu", r"5070\s?Ti", 850),
    ("gpu_9070xt", "RX 9070 XT", "gpu", r"9070\s?XT", 750),
    ("cpu", "Ryzen 7 7800X3D / 9800X3D", "cpu", r"Ryzen 7 (7800X3D|9800X3D)", 330),
    ("mb", "Carte mere B850 Wi-Fi", "mb", r"B850(?!M-X).*WI-?FI", 160),
    ("ram", "RAM DDR5 32 Go (2 x 16)", "ram", None, 200),
    ("ram16", "RAM DDR5 16 Go (1 barrette, a doubler plus tard)", "ram16", None, 100),
]
PARIS = ZoneInfo("Europe/Paris")


def marchand(url):
    hote = (urlsplit(url).hostname or "").removeprefix("www.")
    return {"topachat.com": "Top Achat", "ldlc.com": "LDLC", "materiel.net": "Materiel.net",
            "alternate.fr": "Alternate", "grosbill.com": "Grosbill"}.get(hote, hote)


def offres_scanner():
    """Dernier prix (releve recent) de chaque produit du scanner de categories."""
    if not s.DB.exists():
        return []
    con = sqlite3.connect(s.DB)
    lignes = con.execute(f"""
        SELECT o.titre, o.detail, o.url, p.prix, p.dispo FROM prix p
        JOIN offres o ON o.site = p.site AND o.ref = p.ref
        WHERE p.ts = (SELECT MAX(ts) FROM prix WHERE site = p.site AND ref = p.ref)
          AND p.ts > strftime('%s','now') - {FRAICHEUR_H * 3600}""").fetchall()
    return [{"titre": t, "detail": det or "", "url": u, "prix": pr, "dispo": di, "source": "scanner"}
            for t, det, u, pr, di in lignes]


def offres_pricebuddy():
    """Dernier prix de chaque lien suivi par PriceBuddy (cartes graphiques multi-marchands...)."""
    try:
        lignes = d.sql(d.Q_ACTUELS)
    except Exception as e:
        print("PriceBuddy illisible :", type(e).__name__)
        return []
    offres = []
    for r in lignes:
        if int(r[7]) > FRAICHEUR_H * 60:
            continue
        dispo = "out-of-stock" if r[4] == "out_of_stock" else r[4]
        offres.append({"titre": r[2], "detail": "", "url": r[3], "prix": float(r[5]), "dispo": dispo,
                       "source": "pricebuddy"})
    return offres


def meilleure_offre(offres, famille, motif):
    candidates = []
    for o in offres:
        if o["prix"] <= 0 or not s.en_stock(o):
            continue
        if famille == "ram":
            if not (s.ram_bureau_32(o) and s.capacite_go(o["titre"]) == 32):
                continue
        elif famille == "ram16":
            if not s.barrette_16(o):
                continue
        elif not re.search(motif, o["titre"], re.I):
            continue
        candidates.append(o)
    return min(candidates, key=lambda o: o["prix"]) if candidates else None


def fleche(actuel, precedent):
    if precedent is None:
        return ""
    ecart = actuel - precedent
    if abs(ecart) < 1:
        return " (=)"
    return f" ({'⬇️' if ecart < 0 else '⬆️'} {'+' if ecart > 0 else '−'}{d.eur(abs(ecart))})"


def construire(offres, precedent):
    maintenant = datetime.now(PARIS)
    lignes = [f"📊 **Recap hebdo de ton PC** — {maintenant:%d/%m/%Y}", ""]
    prix, memo = {}, {}
    for cle, libelle, famille, motif, cible in COMPOSANTS:
        o = meilleure_offre(offres, famille, motif)
        if not o:
            lignes.append(f"• **{libelle}** : aucune offre en stock relevee")
            continue
        prix[cle] = o["prix"]
        memo[cle] = o["prix"]
        etat = "✅" if o["prix"] <= cible else "❌"
        lignes.append(f"• **{libelle}** : **{d.eur(o['prix'])}**{fleche(o['prix'], precedent.get(cle))} "
                      f"— {marchand(o['url'])} {etat} cible {d.eur(cible)}\n  {o['titre'][:80]}\n  <{o['url']}>")
    lignes.append(f"• **Alimentation + boitier + ventirad** : ~{d.eur(FRAIS_FIXES)} (estimation)")

    gpus = [prix[k] for k in ("gpu_5070ti", "gpu_9070xt") if k in prix]
    autres = [prix[k] for k in ("cpu", "mb", "ram") if k in prix]
    if gpus and len(autres) == 3:
        total = min(gpus) + sum(autres) + FRAIS_FIXES
        total16 = total - prix["ram"] + prix["ram16"] if "ram16" in prix else None
        memo["total"] = total
        cible_totale = min(750, 850) + 330 + 160 + 200 + FRAIS_FIXES
        ecart = total - BUDGET
        if total <= BUDGET:
            verdict = "🟢 **Sous le budget : c'est un bon moment pour acheter !**"
        elif total <= BUDGET * 1.15:
            verdict = "🟡 **On s'approche du budget** (moins de 15 % au-dessus)."
        else:
            verdict = "🔴 **Encore trop cher** : on attend une baisse."
        lignes += ["", f"💰 **Total configuration** (carte graphique la moins chere) : **{d.eur(total)}**"
                       f"{fleche(total, precedent.get('total'))}",
                   f"Budget {d.eur(BUDGET)} → {'+' if ecart > 0 else '−'}{d.eur(abs(ecart))} · "
                   f"total aux prix cibles : {d.eur(cible_totale)}"]
        if total16 is not None:
            memo["total16"] = total16
            lignes.append(f"💡 Avec 16 Go (1 barrette) au lieu de 32 Go : **{d.eur(total16)}**"
                          f"{fleche(total16, precedent.get('total16'))} (−{d.eur(total - total16)})")
        lignes.append(verdict)
    else:
        lignes += ["", "Total non calculable : un composant n'a aucune offre en stock."]
    stats = journal.semaine()
    if stats and stats[0]:
        lignes.append(f"🔔 Alertes envoyees cette semaine : **{stats[0]}** ({stats[1]} baisse(s), "
                      f"{stats[2]} prix cible(s), dont {stats[3]} prix confirme(s) sur la fiche)")
    lignes.append("_Prix en stock, vendus par le marchand. SSD de 2 To deja possede._")
    return "\n".join(lignes), memo


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    try:
        precedent = json.loads(STATE.read_text())
    except (FileNotFoundError, ValueError):
        precedent = {}
    offres = offres_scanner() + offres_pricebuddy()
    print(f"Offres recentes : {len(offres)}")
    message, memo = construire(offres, precedent)
    if args.dry_run:
        print("\n=== SIMULATION : rien n'est envoye ni enregistre ===\n")
        print(message)
        return 0
    d.envoyer(message, d.webhook("pc"))
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(memo, indent=1))
    print("Recap envoye.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, ValueError, sqlite3.Error) as e:
        print("ECHEC :", type(e).__name__, str(e)[:200])
        sys.exit(1)
