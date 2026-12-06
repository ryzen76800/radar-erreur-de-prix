"""Double verification d'un prix avant d'envoyer une alerte de baisse.

On ouvre la fiche du produit (une seule requete, robots.txt respecte) et on
cherche le prix annonce dans la page : texte visible, donnees structurees ou
format LDLC "949€<sup>99</sup>".
  True  -> prix retrouve sur la fiche (confirme)
  False -> fiche lue mais prix absent (erreur de lecture probable ou prix deja corrige)
  None  -> non verifiable (site exclu, robots.txt, erreur reseau)
"""
import html
import re
from urllib.parse import urlsplit


# Sites qu'on ne consulte jamais automatiquement (conditions d'utilisation).
EXCLUS = ("amazon.", "cdiscount.", "fnac.", "boulanger.", "rueducommerce.")
ESPACES = re.compile(r"[\s   ]+")


def normaliser(page):
    texte = html.unescape(re.sub(r"<[^>]+>", "", page))
    texte = html.unescape(texte)            # entites doublement echappees (&amp;nbsp;)
    return ESPACES.sub("", texte)


def motifs(prix):
    centimes = round(prix * 100)
    e, c = divmod(centimes, 100)
    variantes = [f"{e},{c:02d}", f"{e}.{c:02d}", f"{e}€{c:02d}"]
    if c % 10 == 0:
        variantes.append(f"{e}.{c // 10}")      # JSON : 949.9
    if c == 0:
        variantes += [f"{e}€", f"{e},-", f'"price":"{e}"', f'"price":{e}', f'"lowPrice":{e}']
    return [re.compile(r"(?<![\d.,])" + re.escape(v) + r"(?!\d)") for v in variantes]


def prix_present(page, prix):
    texte = normaliser(page)
    return any(m.search(texte) for m in motifs(prix))


def prix_sur_fiche(url, prix):
    hote = (urlsplit(url).hostname or "").lower()
    if not hote or any(x in hote for x in EXCLUS):
        return None
    import scanner_categories as s      # import tardif : le scanner importe ce module
    base = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    try:
        if not s.autorise(url, base):
            return None
        return prix_present(s.telecharger(url), prix)
    except Exception:
        return None


def mention(resultat):
    return {True: "✅ Prix confirme sur la fiche du marchand.",
            False: "⚠️ Prix non retrouve sur la fiche : erreur de lecture possible ou prix deja corrige.",
            None: "ℹ️ Prix non verifiable automatiquement sur la fiche."}[resultat]


if __name__ == "__main__":
    # Auto-test sur le VPS : 2 produits par site, le prix lu sur la liste doit se retrouver sur la fiche.
    import time
    import scanner_categories as s
    vus = set()
    for src in s.SOURCES:
        if src["lecteur"] in vus or not s.autorise(src["url"], src["base"]):
            continue
        vus.add(src["lecteur"])
        try:
            prods = [p for p in s.LECTEURS[src["lecteur"]](s.telecharger(src["url"]), src["base"]) if p["prix"] > 0]
        except Exception as e:
            print(f"{src['site']:13} liste illisible ({type(e).__name__})")
            continue
        for p in prods[:2]:
            time.sleep(s.PAUSE)
            r = prix_sur_fiche(p["url"], p["prix"])
            print(f"{src['site']:13} {p['prix']:>9.2f} EUR -> {dict([(True, 'CONFIRME'), (False, 'ABSENT'), (None, 'non verifiable')])[r]:14} {p['titre'][:45]}")
        time.sleep(s.PAUSE)
