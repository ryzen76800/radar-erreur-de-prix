#!/usr/bin/env python3
"""Veille du VPS, executee sur GitHub Actions (planification de secours).

Le VPS declenche le radar toutes les 10 minutes (declencher_radar.sh). Si GitHub
ne voit plus aucun declenchement depuis SEUIL_H heures, c'est que le VPS est
arrete, sans reseau, ou que son jeton GitHub a expire : une alerte Discord est
envoyee (rappel toutes les RAPPEL_H heures), puis un message quand tout repart.
En cas de doute (API GitHub indisponible), on n'alerte pas.
"""
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen

import radar

ROOT = Path(__file__).resolve().parent
STATE = ROOT / 'data' / 'veille_vps.json'
SEUIL_H = 1.0
RAPPEL_H = 12


def dernier_declenchement():
    repo = os.environ['GITHUB_REPOSITORY']
    url = (f'https://api.github.com/repos/{repo}/actions/workflows/radar.yml/runs'
           '?event=workflow_dispatch&per_page=1')
    req = Request(url, headers={'Authorization': 'Bearer ' + os.environ['GITHUB_TOKEN'],
                                'Accept': 'application/vnd.github+json',
                                'User-Agent': 'RadarPrix/1.0'})
    with urlopen(req, timeout=20) as r:
        runs = json.load(r).get('workflow_runs', [])
    if not runs:
        return None
    return datetime.fromisoformat(runs[0]['created_at'].replace('Z', '+00:00')).timestamp()


def decider(age_h, etat, maintenant):
    """Renvoie (message ou None, nouvel etat)."""
    alerte = etat.get('alerte')
    if age_h is None or age_h > SEUIL_H:
        if alerte is None or maintenant - alerte > RAPPEL_H * 3600:
            depuis = 'jamais' if age_h is None else f'depuis {age_h:.1f} h'
            return (f'🚨 **Le VPS ne donne plus signe de vie** (dernier declenchement du radar : {depuis}).\n'
                    'Causes possibles : VPS arrete ou redemarre sans ses minuteurs, reseau coupe, '
                    'ou jeton GitHub du VPS expire.\n'
                    'Le radar Dealabs continue en secours toutes les 30 min, mais PriceBuddy, '
                    'le scanner et le recap ne tournent peut-etre plus.',
                    {'alerte': maintenant})
        return None, etat
    if alerte is not None:
        return '✅ **Le VPS est de retour** : le radar est de nouveau declenche normalement.', {}
    return None, etat


def main():
    try:
        etat = json.loads(STATE.read_text())
    except (FileNotFoundError, ValueError):
        etat = {}
    try:
        dernier = dernier_declenchement()
    except Exception as e:
        print('API GitHub illisible, pas de verdict :', type(e).__name__)
        return 0
    maintenant = time.time()
    age_h = None if dernier is None else (maintenant - dernier) / 3600
    print('Dernier declenchement par le VPS :', 'aucun' if age_h is None else f'il y a {age_h:.2f} h')
    message, nouvel = decider(age_h, etat, maintenant)
    if message:
        radar.send_discord(message, os.environ.get('DISCORD_WEBHOOK_URL', '').strip())
        print('Message envoye.')
    if nouvel != etat:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(nouvel))
    return 0


if __name__ == '__main__':
    sys.exit(main())
