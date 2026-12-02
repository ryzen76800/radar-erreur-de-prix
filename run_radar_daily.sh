#!/bin/bash
set -euo pipefail

cd /home/ubuntu/radar-erreur-de-prix

exec 9> /home/ubuntu/.config/radar/ldlc.lock
flock -n 9 || exit 0

echo "===== RADAR LDLC : $(date -Is) ====="
# Arreter les recherches si le quota quotidien est atteint.
if python3 - <<'CHECK'
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

state_file = Path("data/imports_pricebuddy.json")
today = datetime.now(ZoneInfo("Europe/Paris")).date().isoformat()

if state_file.exists():
    state = json.loads(state_file.read_text())
    count = int(state.get("count", 0)) if state.get("day") == today else 0
    if count >= 25:
        print(f"Quota atteint : {count}/25. Reprise demain.")
        raise SystemExit(0)

raise SystemExit(1)
CHECK
then
    exit 0
fi

python3 -u decouverte_auto_ldlc.py
python3 -u importer_auto_ldlc.py --apply
echo "===== TERMINE ====="
