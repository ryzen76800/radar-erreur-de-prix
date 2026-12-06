#!/bin/bash
# Sauvegarde quotidienne des bases (lance par radar-sauvegarde.timer, en root).
# - PriceBuddy (MySQL) : mysqldump en lecture seule (--single-transaction, aucun verrou)
# - Scanner de categories (SQLite) : copie coherente via l'API de sauvegarde SQLite
# Chaque copie est verifiee ; on garde les 7 derniers jours. Rien n'est supprime
# tant que la nouvelle sauvegarde n'est pas validee. Alerte Discord en cas d'echec.
set -euo pipefail
PROJET=/home/ubuntu/radar-erreur-de-prix
DEST=/home/ubuntu/sauvegardes
GARDER_JOURS=7
CONTENEUR=pricebuddy-database-1
JOUR=$(date '+%Y-%m-%d_%H%M')

alerte() {
    echo "ECHEC : $1"
    cd "$PROJET" && python3 -c 'import sys, detecteur as d; d.envoyer(sys.argv[1], d.webhook())' \
        "⚠️ **Sauvegarde des bases en echec** : $1" || true
    exit 1
}

umask 077
mkdir -p "$DEST"
chmod 700 "$DEST"

# 1) PriceBuddy
SQL="$DEST/pricebuddy_$JOUR.sql.gz"
docker exec "$CONTENEUR" sh -c 'MYSQL_PWD="$MYSQL_PASSWORD" exec mysqldump -upricebuddy \
    --single-transaction --quick --no-tablespaces --default-character-set=utf8mb4 pricebuddy' \
    | gzip -6 > "$SQL.tmp" || alerte "mysqldump a echoue."
gzip -t "$SQL.tmp" || alerte "archive PriceBuddy corrompue."
zcat "$SQL.tmp" | tail -n 1 | grep -q 'Dump completed' || alerte "export PriceBuddy incomplet."
# grep -c lit tout le flux (grep -q s'arreterait tot et casserait le tube avec pipefail)
NB=$(zcat "$SQL.tmp" | grep -c -e 'CREATE TABLE `prices`' -e 'INSERT INTO `prices`') || true
[ "${NB:-0}" -ge 2 ] || alerte "table des prix absente ou vide dans l'export."
mv "$SQL.tmp" "$SQL"

# 2) Bases SQLite : scanner de categories et journal des alertes
for NOM in scanner alertes; do
  if [ -f "$PROJET/data/$NOM.db" ]; then
    LITE="$DEST/${NOM}_$JOUR.db"
    python3 - "$PROJET/data/$NOM.db" "$LITE.tmp" <<'PY' || alerte "copie de $NOM.db impossible."
import sqlite3, sys
src = sqlite3.connect(sys.argv[1]); dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
src.close(); dst.close()
sys.exit(0 if ok == "ok" else 1)
PY
    gzip -6 "$LITE.tmp" && mv "$LITE.tmp.gz" "$LITE.gz"
  fi
done

# 3) Rotation : uniquement nos fichiers, uniquement apres une sauvegarde validee
find "$DEST" -maxdepth 1 -type f \( -name 'pricebuddy_*.sql.gz' -o -name 'scanner_*.db.gz' -o -name 'alertes_*.db.gz' \) \
    -mtime +"$GARDER_JOURS" -delete
find "$DEST" -maxdepth 1 -type f -name '*.tmp*' -mmin +120 -delete

# Lisible par ubuntu (pour telecharger une copie sur le PC avec scp)
chown -R ubuntu:ubuntu "$DEST"

echo "Sauvegarde OK : $(du -h "$SQL" | cut -f1) pour PriceBuddy"
ls -lh "$DEST" | tail -n +2
