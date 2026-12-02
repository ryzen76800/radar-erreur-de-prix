#!/bin/bash
# Lance le radar Dealabs sur GitHub Actions (le VPS est bloque par Dealabs, GitHub non).
# Usage : declencher_radar.sh          -> passage normal (alertes seulement)
#         declencher_radar.sh true     -> passage avec bilan envoye sur Discord
set -euo pipefail
TOKEN_FILE=/home/ubuntu/.config/radar/github_token
API=https://api.github.com/repos/ryzen76800/radar-erreur-de-prix/actions/workflows/radar.yml/dispatches
STATUS=${1:-false}

HDR=$(mktemp); OUT=$(mktemp)
trap 'rm -f "$HDR" "$OUT"' EXIT
chmod 600 "$HDR"
# Le jeton passe par un fichier temporaire, jamais par la ligne de commande.
printf 'Authorization: Bearer %s\nAccept: application/vnd.github+json\n' "$(tr -d '\r\n' < "$TOKEN_FILE")" > "$HDR"

code=$(curl -s -m 30 -o "$OUT" -w '%{http_code}' -X POST -H @"$HDR" "$API" \
       -d "{\"ref\":\"main\",\"inputs\":{\"status\":\"$STATUS\"}}")
if [ "$code" = "204" ]; then
    echo "Radar declenche sur GitHub (bilan : $STATUS)."
else
    echo "ECHEC du declenchement : HTTP $code $(head -c 200 "$OUT")"
    exit 1
fi
