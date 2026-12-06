"""Journal commun des alertes envoyees (scanner + detecteur PriceBuddy).

- Evite d'envoyer deux fois la meme offre quand deux sources la voient
  (meme lien, prix pas plus bas d'au moins 3 %, dans les 24 h).
- Sert au recap du dimanche (nombre d'alertes de la semaine).
Base SQLite data/alertes.db, accessible au detecteur (root) comme au scanner (ubuntu).
"""
import os
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlsplit

DB = Path(__file__).resolve().parent / "data" / "alertes.db"
FENETRE_H = 24


def cle(url):
    """Lien sans parametres de suivi ni www : la meme fiche vue par deux sources."""
    p = urlsplit(url)
    return (p.hostname or "").removeprefix("www.") + p.path.rstrip("/")


def _ouvrir():
    nouveau = not DB.exists()
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB, timeout=30)
    con.execute("""CREATE TABLE IF NOT EXISTS alertes (ts INTEGER, source TEXT, type TEXT,
                   cle TEXT, url TEXT, titre TEXT, prix REAL, ref REAL, verif TEXT)""")
    con.execute("CREATE INDEX IF NOT EXISTS idx_alertes ON alertes (cle, ts)")
    con.commit()
    if nouveau and os.geteuid() == 0:
        st = DB.parent.stat()          # le scanner (ubuntu) doit pouvoir ecrire aussi
        os.chown(DB, st.st_uid, st.st_gid)
    return con


def deja_envoye(url, prix):
    try:
        con = _ouvrir()
        row = con.execute("SELECT MIN(prix) FROM alertes WHERE cle=? AND ts > ?",
                          (cle(url), int(time.time()) - FENETRE_H * 3600)).fetchone()
        con.close()
    except sqlite3.Error:
        return False
    return row[0] is not None and prix > row[0] * 0.97


def noter(source, type_, url, titre, prix, ref=None, verif=None):
    try:
        con = _ouvrir()
        con.execute("INSERT INTO alertes VALUES (?,?,?,?,?,?,?,?,?)",
                    (int(time.time()), source, type_, cle(url), url, titre[:200], prix, ref,
                     {True: "confirme", False: "absent", None: "non_verifiable"}.get(verif, verif)))
        con.commit()
        con.close()
    except sqlite3.Error as e:
        print("Journal des alertes indisponible :", e)


def semaine():
    """(total, baisses, cibles, confirmees) sur 7 jours, ou None si pas de journal."""
    if not DB.exists():
        return None
    con = sqlite3.connect(DB, timeout=30)
    row = con.execute("""SELECT COUNT(*), SUM(type='BAISSE'), SUM(type='CIBLE'), SUM(verif='confirme')
                         FROM alertes WHERE ts > ?""", (int(time.time()) - 7 * 86400,)).fetchone()
    con.close()
    return tuple(int(x or 0) for x in row)
