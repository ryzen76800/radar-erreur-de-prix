#!/bin/bash
# Sauvegarde automatique du projet sur GitHub (lance par radar-git.timer).
# Ne publie jamais de secret : verification avant chaque commit.
set -euo pipefail
cd /home/ubuntu/radar-erreur-de-prix

# Garder une copie a jour des unites systemd dans le depot.
mkdir -p systemd
cp /etc/systemd/system/radar-*.service /etc/systemd/system/radar-*.timer systemd/ 2>/dev/null || true

git add -A
if git diff --cached --quiet; then
    # Rien de nouveau localement : on recupere quand meme les mises a jour du depot.
    git pull -q --rebase origin main
    echo "Rien de nouveau a sauvegarder."
    exit 0
fi

# Garde-fou : aucun webhook, token, cle ou fichier sensible.
if git diff --cached | grep -qiE 'discord(app)?\.com/api/webhooks/[0-9]+/[A-Za-z0-9_-]{20,}|Bearer [A-Za-z0-9|]{20,}|APP_KEY=base64' \
   || git diff --cached --name-only | grep -qxE 'discord|\.env|.*\.db|.*token.*'; then
    git reset -q
    echo "ARRET : secret detecte dans les changements, rien n'a ete envoye."
    exit 1
fi

git commit -q -m "Sauvegarde automatique du $(date -u '+%Y-%m-%d %H:%M') UTC"
git pull -q --rebase origin main
git push -q origin HEAD:main
echo "Sauvegarde envoyee : $(git log --oneline -1)"
