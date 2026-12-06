"""Estimation (prudente) de la marge a la revente d'occasion.

Valeur d'occasion estimee = prix habituel neuf x coefficient de la categorie,
puis on retire les frais de revente (commission de plateforme, envoi, emballage).
Une opportunite n'est retenue que si la marge nette est d'au moins MARGE_MIN euros
ET d'au moins MARGE_MIN_PCT du prix d'achat. Les coefficients sont volontairement
bas : mieux vaut rater une petite affaire qu'annoncer une marge imaginaire.
Bibliotheque standard uniquement (utilise sur GitHub Actions et sur le VPS).
"""
import re
import unicodedata

FRAIS = 0.12            # commission (eBay ~11 %, Back Market n/a, Leboncoin ~0-8 %) + envoi
MARGE_MIN = 150         # euros nets
MARGE_MIN_PCT = 0.25    # du prix d'achat
PRIX_MIN = 80           # en dessous, la marge ne vaut pas le temps passe

# (motif, categorie, coefficient d'occasion) : le premier qui correspond l'emporte.
CATEGORIES = [
    (r"\b(coque|housse|etui|protection|chargeur|cable|adaptateur|support|sacoche|skin|film)\b", None, 0),
    (r"\b(reconditionne|occasion|seconde main|grade [abc])\b", None, 0),
    (r"macbook", "MacBook", 0.65),
    (r"pc portable|ordinateur portable|laptop|notebook|chromebook|zenbook|vivobook|thinkpad|ideapad|"
     r"\brog (strix|zephyrus|flow)\b|legion|omen|predator|nitro", "PC portable", 0.55),
    (r"iphone", "iPhone", 0.65),
    (r"smartphone|galaxy (s|z)\s?\d|pixel \d|oneplus|xiaomi \d|honor magic", "Smartphone", 0.50),
    (r"\bps5\b|playstation 5|xbox series|switch 2|steam deck|rog ally|legion go", "Console", 0.70),
    (r"ipad", "iPad", 0.60),
    (r"tablette|galaxy tab", "Tablette", 0.50),
    (r"carte graphique|\brtx ?\d{4}|\brx ?\d{4}|geforce|radeon", "Carte graphique", 0.70),
    (r"processeur|ryzen [3579]|core (i[3579]|ultra)", "Processeur", 0.65),
    (r"apple watch|airpods|galaxy watch", "Apple/Samsung objets", 0.50),
    (r"ecran|moniteur|oled", "Ecran", 0.50),
    (r"pc gamer|pc fixe|unite centrale|ordinateur de bureau|mini pc", "PC de bureau", 0.50),
]


def _norm(texte):
    t = unicodedata.normalize("NFKD", texte.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def categorie(titre):
    t = _norm(titre)
    for motif, nom, coef in CATEGORIES:
        if re.search(motif, t):
            return (nom, coef) if nom else None
    return None


def estimer(titre, prix, ref):
    """Renvoie un dict (categorie, valeur, marge, pct) si l'affaire vaut une revente, sinon None."""
    try:
        prix, ref = float(prix), float(ref or 0)
    except (TypeError, ValueError):
        return None
    if prix < PRIX_MIN or ref <= prix:
        return None
    cat = categorie(titre)
    if not cat:
        return None
    valeur = ref * cat[1]
    marge = valeur * (1 - FRAIS) - prix
    if marge < MARGE_MIN or marge < prix * MARGE_MIN_PCT:
        return None
    return {"categorie": cat[0], "valeur": round(valeur), "marge": round(marge),
            "pct": round(marge / prix * 100)}


def texte(est):
    return (f"💰 **Revente estimee** ({est['categorie']}) : ~{est['valeur']} € d'occasion → "
            f"**marge nette ~{est['marge']} €** (+{est['pct']} %, frais de revente {FRAIS * 100:.0f} % deduits).\n"
            "_Estimation grossiere : verifie les prix d'occasion reels (Leboncoin, eBay vendus) "
            "avant d'acheter ; une commande a prix errone peut etre annulee._")
