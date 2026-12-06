"""Radar de réductions annoncées dans les flux RSS publics, Python 3.11+."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
import hashlib
from html import unescape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, urlopen
from urllib.robotparser import RobotFileParser
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

import revente

# Nouveautes et informatique en premier : une erreur de prix y apparait avant d'etre populaire.
FEEDS = ['https://www.dealabs.com/rss/groupe/informatique', 'https://www.dealabs.com/rss/tous',
         'https://www.dealabs.com/rss/hot.xml', 'https://www.mydealz.de/rss/hot']
SITES = {'dealabs.com': ('Dealabs · France', '/bons-plans/'),
         'mydealz.de': ('Mydealz · Allemagne', '/deals/')}
DETAIL_LIMIT_PER_SOURCE = 8
MIN_DISCOUNT = Decimal('50')        # composants du PC
MIN_DISCOUNT_AUTRES = Decimal('80') # tout le reste
MIN_PRICE = Decimal('20')
MAX_AGE_HOURS = 6
MAX_ALERTS = 5
INCLUDE = ['smartphone', 'iphone', 'google pixel', 'samsung galaxy', 'oneplus',
           'redmi', 'poco', 'carte graphique', 'geforce', 'radeon', 'rtx',
           'processeur', 'ryzen', 'intel core', 'ssd', 'ram', 'ddr4', 'ddr5',
           'pc portable', 'pc gamer', 'pc gaming', 'mini pc', 'ordinateur',
           'macbook', 'ipad', 'tablette', 'ecran pc', 'moniteur', 'monitor',
           'clavier', 'souris', 'carte mere', 'boitier pc', 'alimentation pc',
           'laptop', 'notebook', 'grafikkarte', 'prozessor', 'arbeitsspeicher',
           'mainboard', 'tastatur', 'gaming maus', 'tablet', 'chromebook',
           'ps5', 'playstation', 'xbox', 'nintendo switch', 'switch 2', 'steam deck',
           'rog ally', 'legion go', 'console', 'manette', 'ecran gaming', 'carte graphique']
# Consoles et gaming : seulement les tres grosses offres (pas chaque jeu a -50 %).
GAMING = ['ps5', 'playstation', 'xbox', 'nintendo switch', 'switch 2', 'steam deck',
          'rog ally', 'legion go', 'console', 'manette']
MIN_PRICE_GAMING = Decimal('80')
EXCLUDE = ['reconditionne', 'occasion', 'abonnement', 'forfait', 'reprise',
           'odr', 'remboursement', "bon d'achat", "bons d'achat", 'fidelite',
           'sur la carte', 'nouveaux clients', 'nouveau client', "jusqu'a",
           'a partir de', 'expire', 'epuise', 'coque', 'verre trempe',
           'housse', 'compatible avec', 'support pour', 'coupon', 'dematerialise',
           'lego', 'dyson', 'jouet', 'rangement', 'figurine', 'star wars',
           'watch', 'montre', 'airpods', 'buds', 'casque', 'ecouteurs',
           'televiseur', 'tv', 'aspirateur', 'robot', 'gebraucht', 'refurbished',
           'b-ware', 'vertrag', 'abo', 'trade-in', 'cashback', 'neukunden',
           'lokal', 'abgelaufen', 'handyhulle', 'schutzfolie', 'ersatzdisplay',
           'chocolat', 'schokolade']
CIBLES = [
    ('RTX 5070 Ti', r'rtx\s?5070\s?ti', Decimal('850')),
    ('RX 9070 XT', r'9070\s?xt', Decimal('750')),
    ('Ryzen 7 7800X3D / 9800X3D', r'(7800|9800)\s?x3d', Decimal('330')),
    ('Carte mere B850', r'\bb850', Decimal('160')),
    ('RAM DDR5 32 Go', r'ddr5.*\b(32|2\s?x\s?16)\s?(go|gb)\b|\b(32|2\s?x\s?16)\s?(go|gb)\b.*ddr5', Decimal('200')),
]
# Un PC complet ou un portable contenant le composant n'est pas le composant seul.
CIBLES_EXCLURE = (r'pc portable|laptop|notebook|pc gamer|pc gaming|pc fixe|ordinateur|unite centrale|'
                  r'config|mini pc|barebone|so-?dimm|tour gaming|gaming pc')
PARIS = ZoneInfo('Europe/Paris')
NUMBER = r'\d+(?:[.\s\u00a0\u202f]\d{3})*(?:[.,]\d{1,2})?'
EURO = r'\s*(?:€|eur\b|euros?\b)'


def normalized(value):
    value = value.lower().replace('’', "'").replace('−', '-').replace('–', '-')
    return ''.join(c for c in unicodedata.normalize('NFKD', value)
                   if not unicodedata.combining(c))


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
    def handle_data(self, data):
        self.parts.append(data)


def plain(value):
    p = PlainText()
    p.feed(value)
    return re.sub(r'\s+', ' ', unescape(' '.join(p.parts))).strip()


def money(value):
    try:
        value = re.sub(r'\s', '', value)
        if ',' in value:
            value = value.replace('.', '').replace(',', '.')
        n = Decimal(value)
        return n if n.is_finite() and n > 0 else None
    except (InvalidOperation, TypeError):
        return None


def keyword(text, words):
    return any(re.search(r'(?<!\w)' + re.escape(w) + r'(?!\w)', text)
               for w in words)


def parse_prices(title, description):
    # Only the title and opening price block, never arbitrary prices deep in a review.
    text = normalized(title + ' ' + description[:500])
    pair = re.search('(' + NUMBER + ')' + EURO +
                     r'\s*(?:au lieu de|contre)\s*(' + NUMBER + ')' + EURO, text)
    if pair:
        price, reference = money(pair[1]), money(pair[2])
    else:
        current = re.search(r'\bprix\s*:\s*(' + NUMBER + ')' + EURO, text)
        if not current:
            current = re.search('(' + NUMBER + ')' + EURO, normalized(title))
        reference_match = re.search(
            r'\b(?:prix habituel|prix de reference|ancien prix)\s*:\s*(' +
            NUMBER + ')' + EURO, text)
        price = money(current[1]) if current else None
        reference = money(reference_match[1]) if reference_match else None
    if price is None:
        return None
    if reference is not None:
        if reference <= price:
            return None
        return price, reference, (1 - price / reference) * 100
    # No numeric price reference is invented from an advertised percentage.
    discount = re.search(r'(?:-\s*(\d{1,2}(?:[.,]\d+)?)\s*%|'
                         r'(\d{1,2}(?:[.,]\d+)?)\s*%\s*de\s*(?:reduction|remise)|'
                         r'(?:reduction|remise)\s*de\s*(\d{1,2}(?:[.,]\d+)?)\s*%)', text)
    if discount:
        amount = money(next(g for g in discount.groups() if g is not None))
        if amount and amount < 100:
            return price, None, amount
    return None


def feed_price(description):
    # Observed RSS format: <strong>549€ - E.Leclerc</strong>...
    match = re.match(r'^\s*(' + NUMBER + ')' + EURO + r'\s*-', normalized(plain(description)))
    return money(match[1]) if match else None


class PageData(HTMLParser):
    """Collect JSON without executing page scripts."""
    def __init__(self):
        super().__init__()
        self.values, self.script = [], None
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        for key, value in attrs.items():
            if key.startswith('data-') and value and value.lstrip().startswith(('{', '[')):
                self.values.append(value)
        if tag == 'script':
            self.script = []
    def handle_data(self, data):
        if self.script is not None:
            self.script.append(data)
    def handle_endtag(self, tag):
        if tag == 'script' and self.script is not None:
            self.values.append(''.join(self.script))
            self.script = None


def extract_reference(page, url, expected_price):
    """Require the exact deal ID and the same EUR price as the RSS item.

    Adapter for Pepper's embedded thread objects. An unrecognized page fails
    closed; related offers and generic numbers are never price references.
    """
    match = re.search(r'-(\d+)/?$', urlsplit(url).path)
    if not match or expected_price is None:
        return None, 'identite_ou_prix_absent'
    wanted = match[1]
    parser = PageData()
    parser.feed(page)
    decoder = json.JSONDecoder()
    roots = []
    for value in parser.values:
        try:
            roots.append(json.loads(value))
        except (ValueError, RecursionError):
            # Observed on the real Dealabs pages: one script contains several
            # assignments. Decode this JSON value without evaluating JavaScript.
            initial = re.search(r'window\.__INITIAL_STATE__\s*=\s*', value)
            if initial:
                try:
                    state_data = decoder.raw_decode(value[initial.end():])[0]
                    if isinstance(state_data, dict) and isinstance(state_data.get('threadDetail'), dict):
                        roots.append(state_data['threadDetail'])
                except (ValueError, RecursionError):
                    pass
            # JSON embedded in a JS assignment, decoded only as JSON.
            for hit in list(re.finditer(r'"thread"\s*:\s*(\{)', value))[:20]:
                try:
                    roots.append(decoder.raw_decode(value[hit.start(1):])[0])
                except (ValueError, RecursionError):
                    pass
    stack, pairs, keys, expired = roots, set(), set(), False
    inspected = 0
    while stack and inspected < 20000:
        obj = stack.pop()
        inspected += 1
        if isinstance(obj, dict):
            if str(obj.get('threadId', '')) == wanted:
                keys.update(obj.keys())
                if obj.get('isExpired') is True or str(obj.get('status', '')).lower() in ('expired', 'deleted', 'deactivated'):
                    expired = True
                currency = obj.get('currency', obj.get('priceCurrency', 'EUR'))
                current = money(str(obj.get('price', '')))
                reference = money(str(obj.get('nextBestPrice', '')))
                if currency in ('EUR', '€') and current == expected_price and reference and reference > current:
                    pairs.add((current, reference))
            stack.extend(obj.values())
        elif isinstance(obj, list):
            stack.extend(obj)
    if expired:
        return None, 'offre_expiree'
    if len(pairs) != 1:
        # Only key names in diagnostics, no page contents or personal data.
        reason = 'reference_absente_ou_ambigue; champs=' + ','.join(sorted(keys)[:35])
        return None, reason
    price, reference = next(iter(pairs))
    return (price, reference, (1 - price / reference) * 100), 'reference_fiche'


_robots = {}


def robots_ok(url):
    """Respecte robots.txt selon la RFC 9309 :
    - 2xx : on applique les regles du fichier ;
    - 4xx : fichier indisponible, l'acces est permis ;
    - 5xx ou reseau en panne : on s'abstient."""
    base = '{0.scheme}://{0.netloc}'.format(urlsplit(url))
    if base not in _robots:
        rp = RobotFileParser()
        req = Request(base + '/robots.txt', headers={'User-Agent': 'RadarPrix/1.0 (personal RSS reader)'})
        try:
            with urlopen(req, timeout=15) as r:
                code = r.status
                rp.parse(r.read(500_000).decode('utf-8', errors='replace').splitlines())
        except HTTPError as e:
            code = e.code
            if 400 <= e.code < 500:
                rp.allow_all = True
            else:
                rp = None
        except (URLError, TimeoutError, OSError, ValueError):
            code, rp = 'reseau', None
        print('ROBOTS ' + json.dumps({'site': base, 'code': code, 'lisible': rp is not None}))
        _robots[base] = rp
    rp = _robots[base]
    ok = rp is not None and rp.can_fetch('RadarPrix', url)
    if not ok:
        print('ROBOTS_REFUS ' + json.dumps({'url': url}))
    return ok


def enrich_item(item, capture=False):
    if not robots_ok(item['link']):
        return None, 'robots_txt'
    expected = feed_price(item['description'])
    if expected is None:
        return None, 'prix_flux_absent'
    if expected < MIN_PRICE:
        return None, 'prix_trop_faible'
    req = Request(item['link'], headers={'User-Agent': 'RadarPrix/1.1 (personal price alerts)'})
    try:
        with urlopen(req, timeout=10) as response:
            page = response.read(4_000_001)
        if len(page) > 4_000_000:
            return None, 'fiche_trop_volumineuse'
        result = extract_reference(page.decode('utf-8', errors='replace'), item['link'], expected)
        if capture and result[0] is None:
            folder = Path('/tmp/radar-diagnostic')
            folder.mkdir(parents=True, exist_ok=True)
            if len(list(folder.glob('*.html'))) < 2:
                deal_id = re.search(r'-(\d+)/?$', urlsplit(item['link']).path)
                if deal_id:
                    (folder / ((urlsplit(item['link']).hostname or '') + '-' + deal_id[1] + '.html')).write_bytes(page)
                    (folder / ((urlsplit(item['link']).hostname or '') + '-' + deal_id[1] + '.json')).write_text(json.dumps(item, ensure_ascii=False, indent=2))
        return result
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, RecursionError) as exc:
        reason = f'HTTP {exc.code}' if isinstance(exc, HTTPError) else type(exc).__name__
        return None, reason


def parse_feed(data):
    if len(data) > 2_000_000 or b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
        raise ValueError('XML trop volumineux ou non autorisé')
    root = ET.fromstring(data)
    if root.tag != 'rss':
        raise ValueError('La source ne renvoie pas un flux RSS')
    items = root.findall('./channel/item')
    if not items:
        raise ValueError('Flux vide : surveillance non vérifiée')
    return [{key: item.findtext(key, '') for key in
             ['title', 'description', 'link', 'pubDate']} for item in items]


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


def candidate(item, now, prices_override=None):
    title = plain(item['title'])
    description = plain(item['description'])
    text = normalized(title + ' ' + description)
    if not keyword(normalized(title), INCLUDE):
        return None, 'hors_cible'
    if keyword(text, EXCLUDE):
        return None, 'exclusion'
    u = urlsplit(item['link'])
    host = (u.hostname or '').removeprefix('www.')
    if u.scheme != 'https' or host not in SITES or not u.path.startswith(SITES[host][1]):
        return None, 'lien_non_reconnu'
    try:
        date = parsedate_to_datetime(item['pubDate'])
        if date.tzinfo is None:
            return None, 'date_absente'
        age = now - date.timestamp()
    except (ValueError, TypeError, OverflowError):
        return None, 'date_absente'
    if age < -300 or age > MAX_AGE_HOURS * 3600:
        return None, 'trop_ancien'
    prices = prices_override or parse_prices(title, description)
    if prices is None:
        return None, 'prix_ou_reference_absent'
    price, reference, discount = prices
    seuil = MIN_DISCOUNT if est_composant_pc(title) else MIN_DISCOUNT_AUTRES
    # Opportunite de revente : seulement avec un vrai prix de reference (jamais deduit d'un %).
    est = revente.estimer(title, price, reference) if reference is not None else None
    if price < MIN_PRICE or (discount < seuil and not est):
        return None, 'sous_le_seuil'
    if keyword(normalized(title), GAMING) and price < MIN_PRICE_GAMING:
        return None, 'prix_trop_faible'
    return {'title': title, 'url': 'https://www.' + host + u.path,
            'price': price, 'reference': reference, 'discount': discount, 'revente': est}, 'retenu'


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def send_discord(message, webhook):
    if not re.fullmatch(r'https://discord\.com/api(?:/v\d+)?/webhooks/\d+/[A-Za-z0-9_-]+', webhook):
        raise ValueError('Secret DISCORD_WEBHOOK_URL absent ou invalide')
    body = json.dumps({'content': message[:1950], 'allowed_mentions': {'parse': []}},
                      ensure_ascii=False).encode()
    request = Request(webhook + '?wait=true', data=body,
                      headers={'Content-Type': 'application/json', 'User-Agent': 'RadarPrix/1.0'})
    for attempt in range(3):
        try:
            with build_opener(NoRedirect()).open(request, timeout=20) as r:
                if r.status != 200:
                    raise RuntimeError('Discord ne confirme pas le message')
                response = json.load(r)
                if not response.get('id'):
                    raise RuntimeError('Discord ne confirme pas le message')
                return
        except HTTPError as e:
            if e.code == 429 and attempt < 2:
                try:
                    delay = float(json.loads(e.read()).get('retry_after', 1))
                except (ValueError, TypeError):
                    delay = 1
                time.sleep(max(1, min(delay, 30)))
                continue
            raise RuntimeError(f'Envoi Discord refusé (HTTP {e.code})') from None
        except (URLError, TimeoutError, OSError):
            raise RuntimeError('Envoi Discord non confirmé ; réseau indisponible') from None


def cible_deal(item, now):
    """Composant du PC sous son prix cible, meme sans pourcentage de reduction affiche."""
    title = plain(item['title'])
    text = normalized(title + ' ' + plain(item['description']))
    t = normalized(title)
    if keyword(text, EXCLUDE) or re.search(CIBLES_EXCLURE, t):
        return None
    u = urlsplit(item['link'])
    host = (u.hostname or '').removeprefix('www.')
    if u.scheme != 'https' or host not in SITES or not u.path.startswith(SITES[host][1]):
        return None
    try:
        date = parsedate_to_datetime(item['pubDate'])
        if date.tzinfo is None or not -300 <= now - date.timestamp() <= MAX_AGE_HOURS * 3600:
            return None
    except (ValueError, TypeError, OverflowError):
        return None
    price = feed_price(item['description'])
    if price is None or price < MIN_PRICE:
        return None
    for nom, motif, maxi in CIBLES:
        if re.search(motif, t) and price <= maxi:
            return {'title': title, 'url': 'https://www.' + host + u.path, 'price': price,
                    'reference': None, 'discount': Decimal('0'), 'cible': nom, 'cible_max': maxi}
    return None


def alert_text(deal):
    if deal.get('cible'):
        host = (urlsplit(deal['url']).hostname or '').removeprefix('www.')
        foreign = '\nOffre étrangère : livraison en France et frais à vérifier.' if host != 'dealabs.com' else ''
        return (f"🎯 **Prix cible atteint : {deal['cible']}** (cible ≤ {deal['cible_max']:.0f} €)\n"
                f"{deal['title'].replace('@', '＠')[:220]}\nSource : {SITES[host][0]}{foreign}\n"
                f"**Prix annoncé : {deal['price']:.2f} €**\n{deal['url']}\n"
                'Vérifie le vendeur, le stock et le modèle exact sur la fiche avant d’acheter.')
    ref = (f"{deal['reference']:.2f} € (annoncé par la source)"
           if deal['reference'] else 'non fourni ; pourcentage annoncé uniquement')
    title = deal['title'].replace('@', '＠')[:220]
    host = (urlsplit(deal['url']).hostname or '').removeprefix('www.')
    origin = SITES[host][0]
    foreign = '\nOffre étrangère : livraison en France, frais et clavier AZERTY/QWERTZ à vérifier.' if host != 'dealabs.com' else ''
    entete = (f"💰 **Opportunité de revente : −{deal['discount']:.1f} %**"
              if deal.get('revente') and deal['discount'] < MIN_DISCOUNT_AUTRES and not est_composant_pc(deal['title'])
              else f"🔎 **Réduction annoncée : −{deal['discount']:.1f} % — à vérifier**")
    marge = ('\n' + revente.texte(deal['revente'])) if deal.get('revente') else ''
    return (f"{entete}\n"
            f"{title}\nSource : {origin}{foreign}\n**Prix annoncé : {deal['price']:.2f} €**\n"
            f"Référence : {ref}\n{deal['url']}\n"
            'Livraison, stock, état et vendeur à confirmer sur la fiche. '
            'Prix habituel non vérifié. Une erreur de prix n’est pas confirmée.' + marge)


def salon(deal):
    """pc : composants de la config et prix cibles ; revente : marge estimee ; general : le reste."""
    if deal.get('cible') or est_composant_pc(deal['title']):
        return 'pc'
    return 'revente' if deal.get('revente') else 'general'


def already_sent(deal, seen):
    previous = seen.get(deal['url'])
    return previous is not None and deal['price'] >= Decimal(previous['price'])


def save_state(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + '\n')
    tmp.replace(path)


def ordered_items(items, now):
    """Changer l'ordre toutes les 5 min pour parcourir plus de promotions."""
    slot = int(now // 300)
    return sorted(items, key=lambda item: hashlib.sha256(
        (str(slot) + '|' + item['link']).encode('utf-8')).digest())


def unchanged_alert(item, seen):
    """Éviter les consultations inutiles d'offres déjà signalées au même prix."""
    u = urlsplit(item['link'])
    host = (u.hostname or '').removeprefix('www.')
    if u.scheme != 'https' or host not in SITES:
        return False
    previous = seen.get('https://www.' + host + u.path)
    current = feed_price(item['description'])
    if previous is None or current is None:
        return False
    try:
        return current >= Decimal(previous['price'])
    except (KeyError, InvalidOperation, TypeError):
        return False


def run(dry_run=False, status=False, state_path=Path('data/state.json')):
    now = time.time()
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    seen = state.setdefault('seen', {})
    webhook = os.environ.get('DISCORD_WEBHOOK_URL', '').strip()
    if not dry_run and not webhook:
        raise ValueError('Le secret DISCORD_WEBHOOK_URL est absent')
    # Salons facultatifs : sans secret dedie, tout part dans le salon principal.
    webhooks = {'general': webhook,
                'pc': os.environ.get('DISCORD_WEBHOOK_PC', '').strip() or webhook,
                'revente': os.environ.get('DISCORD_WEBHOOK_REVENTE', '').strip() or webhook}
    stats = Counter()
    errors, deals = [], {}
    diagnostic_count = 0
    detail_count = 0
    inspected_links = set()
    for source in FEEDS:
        source_details = 0
        source_stats = Counter()
        if not robots_ok(source):
            errors.append(f'{source} : interdit ou illisible (robots.txt)')
            continue
        try:
            req = Request(source, headers={'User-Agent': 'RadarPrix/1.0 (personal RSS reader)'})
            with urlopen(req, timeout=20) as r:
                items = parse_feed(r.read(2_000_001))
            stats['flux_lus'] += 1
            for item in ordered_items(items, now):
                if item['link'] in inspected_links:
                    continue
                inspected_links.add(item['link'])
                deal, reason = candidate(item, now)
                # Un pourcentage affiché en RSS ne suffit PAS à déclencher une alerte.
                if reason in ('retenu', 'prix_ou_reference_absent'):
                    if unchanged_alert(item, seen):
                        deal, reason = None, 'deja_signale'
                    elif source_details >= DETAIL_LIMIT_PER_SOURCE:
                        deal, reason = None, 'quota_fiches_atteint'
                    else:
                        current = feed_price(item['description'])
                        if current is None:
                            deal, reason = None, 'prix_flux_absent'
                        elif current < MIN_PRICE:
                            deal, reason = None, 'prix_trop_faible'
                        else:
                            detail_count += 1
                            source_details += 1
                            prices, detail_reason = enrich_item(item, capture=status)
                            print('FICHE ' + json.dumps({'url': item['link'], 'resultat': detail_reason}, ensure_ascii=False))
                            # Fiche "lisible" : structure Dealabs reconnue, avec ou sans prix de reference.
                            if (detail_reason in ('reference_fiche', 'offre_expiree')
                                    or detail_reason.startswith('reference_absente_ou_ambigue; champs=a')):
                                stats['fiches_lisibles'] += 1
                            if prices is not None:
                                stats['references_fiches'] += 1
                                deal, reason = candidate(item, now, prices)
                            elif detail_reason == 'offre_expiree':
                                deal, reason = None, 'exclusion'
                            else:
                                deal, reason = None, 'fiche_non_confirmee'
                                stats['fiches_sans_reference'] += 1
                            time.sleep(0.5)
                stats[reason] += 1
                source_stats[reason] += 1
                if status and reason == 'prix_ou_reference_absent' and diagnostic_count < 3:
                    # Public feed fields only; never include environment or webhook.
                    sample = {k: v[:4000] for k, v in item.items()}
                    print('DIAGNOSTIC_OFFRE ' + json.dumps(sample, ensure_ascii=False))
                    diagnostic_count += 1
                if not deal:
                    cible = cible_deal(item, now)
                    if cible:
                        deal, reason = cible, 'cible'
                        stats['cible'] += 1
                        source_stats['cible'] += 1
                if deal:
                    deals[deal['url']] = deal
            print('SOURCE ' + json.dumps({'source': source, 'offres': len(items), 'compteurs': dict(source_stats), 'fiches': source_details}, ensure_ascii=False))
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, ET.ParseError) as e:
            label = f'HTTP {e.code}' if isinstance(e, HTTPError) else type(e).__name__
            errors.append(f'{source} : {label}')
    print(json.dumps({'compteurs': dict(stats), 'erreurs': errors}, ensure_ascii=False))
    # Refuse a green success when no usable price data can be interpreted.
    analyzable = stats['retenu'] + stats['sous_le_seuil']
    # Panne reelle seulement : flux illisibles, ou fiches consultees dont aucune n'est lisible
    # (structure du site changee ou blocage). Une offre sans "prix habituel" n'est pas une panne.
    no_prices = detail_count > 0 and stats['fiches_lisibles'] == 0
    unhealthy = not stats['flux_lus'] or no_prices
    summary = ('⚠️ Surveillance non validée' if unhealthy else '📡 Contrôle du radar terminé')
    summary += (f"\nFlux lus : {stats['flux_lus']}/{len(FEEDS)}. "
                f"Offres avec prix et réduction interprétables : {analyzable}. "
                f"Offres au seuil : {len(deals)}.\n"
                f"Fiches consultées : {detail_count}/{DETAIL_LIMIT_PER_SOURCE * len(FEEDS)} maximum ; références trouvées : {stats['references_fiches']}.\n"
                'Sources : Dealabs (informatique, nouveautes, hot), Mydealz (hot).\n')
    if no_prices:
        summary += 'Aucune fiche Dealabs/Mydealz lisible : structure du site modifiée ou blocage.\n'
    if errors:
        summary += 'Sources en erreur :\n' + '\n'.join(errors) + '\n'
    summary += 'Consulte Actions sur GitHub si le contrôle échoue. Aucun bénéfice garanti.'
    health = hashlib.sha256((str(unhealthy) + str(bool(errors))).encode()).hexdigest()
    # Bilan sur demande (--status), ou une fois par jour apres 9 h (heure de Paris).
    daily = now - state.get('last_report', now) > 23 * 3600 and datetime.now(PARIS).hour >= 9
    due = status or daily
    if dry_run:
        print(summary)
        for deal in deals.values():
            print(f'[salon {salon(deal)}]')
            print(alert_text(deal))
        return 2 if unhealthy else 0
    if due:
        send_discord(summary, webhook)
        state.update(last_report=now, health=health)
        save_state(state_path, state)
    sent = 0
    for deal in sorted(deals.values(), key=lambda x: x['discount'], reverse=True):
        if already_sent(deal, seen) or sent >= MAX_ALERTS:
            continue
        send_discord(alert_text(deal), webhooks[salon(deal)])
        seen[deal['url']] = {'price': str(deal['price']), 'sent_at': now}
        save_state(state_path, state)
        sent += 1
        time.sleep(1)
    print(f'Alertes confirmées par Discord : {sent}')
    # Bound retained public state to 30 days.
    state['seen'] = {k: v for k, v in seen.items() if now - v['sent_at'] < 30 * 86400}
    save_state(state_path, state)
    return 2 if unhealthy else 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--status', action='store_true')
    args = parser.parse_args()
    try:
        raise SystemExit(run(args.dry_run, args.status))
    except (ValueError, RuntimeError, OSError, KeyError, InvalidOperation) as error:
        # Do not print raw network exceptions, which may contain the webhook token.
        print('Échec du radar :', type(error).__name__,
              str(error) if isinstance(error, (ValueError, RuntimeError)) else 'état local invalide')
        raise SystemExit(1)
