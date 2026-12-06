import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from datetime import datetime, timezone
from decimal import Decimal
from email.utils import format_datetime
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import radar

# Pas de reseau pendant les tests : robots.txt considere comme autorisant.
radar.robots_ok = lambda url: True

NOW = 1800000000


def item(title='SSD Samsung à 100€ au lieu de 250€', description='Produit neuf'):
    return dict(title=title, description=description,
                link='https://www.dealabs.com/bons-plans/ssd-test-123',
                pubDate=format_datetime(datetime.fromtimestamp(NOW, timezone.utc)))


class RadarTests(unittest.TestCase):
    def test_exact_threshold(self):
        deal, reason = radar.candidate(item('SSD Samsung à 125€ au lieu de 250€'), NOW)
        self.assertEqual(reason, 'retenu')
        self.assertEqual(deal['discount'], Decimal('50'))
        self.assertEqual(radar.candidate(item('SSD à 125,01€ au lieu de 250€'), NOW)[1], 'sous_le_seuil')

    def test_unknown_reference_is_not_invented(self):
        self.assertIsNone(radar.parse_prices('SSD 100€', 'Super promotion'))
        price, ref, discount = radar.parse_prices('SSD 100€ (-60%)', '')
        self.assertIsNone(ref)
        self.assertEqual(discount, Decimal('60'))

    def test_unrelated_percentage(self):
        self.assertIsNone(radar.parse_prices('SSD 100€', '100% satisfait et 60% recyclé'))

    def test_french_price(self):
        self.assertEqual(radar.parse_prices('PC portable 399,99€ au lieu de 1\u202f200€', '')[1], Decimal('1200'))

    def test_exclusions(self):
        for note in ['Avec reprise', 'Reconditionné', 'via ODR', "bon d’achat", 'Expiré', 'abonnement']:
            self.assertIsNone(radar.candidate(item(description=note), NOW)[0])

    def test_accessory_and_wrong_category(self):
        for title in ['Coque iPhone à 20€ au lieu de 100€', 'Livre à 20€ au lieu de 100€']:
            self.assertIsNone(radar.candidate(item(title), NOW)[0])

    def test_stale_or_unknown_date(self):
        self.assertEqual(radar.candidate(item(), NOW + 7 * 3600)[1], 'trop_ancien')
        example = item()
        example['pubDate'] = ''
        self.assertEqual(radar.candidate(example, NOW)[1], 'date_absente')

    def test_bad_link(self):
        example = item()
        example['link'] = 'https://www.dealabs.com.evil.test/bons-plans/123'
        self.assertIsNone(radar.candidate(example, NOW)[0])

    def test_no_discount_or_negative_reference(self):
        self.assertIsNone(radar.parse_prices('SSD 100€ au lieu de 50€', ''))

    def test_dedup_and_lower_price(self):
        deal, _ = radar.candidate(item(), NOW)
        seen = {deal['url']: {'price': '100', 'sent_at': NOW}}
        self.assertTrue(radar.already_sent(deal, seen))
        deal['price'] = Decimal('90')
        self.assertFalse(radar.already_sent(deal, seen))

    def test_feed_format_changes_fail_loudly(self):
        for data in [b'<html>blocked</html>', b'<rss><channel/></rss>', b'<!DOCTYPE rss><rss/>']:
            with self.assertRaises(ValueError):
                radar.parse_feed(data)

    def test_xml_and_html(self):
        data = b'<rss><channel><item><title>SSD</title><description><![CDATA[<b>Prix :</b> 100 EUR]]></description></item></channel></rss>'
        self.assertEqual(radar.plain(radar.parse_feed(data)[0]['description']), 'Prix : 100 EUR')

    def test_secret_rejected_without_network(self):
        with self.assertRaises(ValueError):
            radar.send_discord('test', 'https://example.com/secret')

    def test_failed_send_does_not_mark_sent(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / 'state.json'
            xml = ('<rss><channel><item><title>SSD 100€ au lieu de 250€</title>'
                   '<description><![CDATA[<strong>100€ - Marchand</strong> Neuf]]></description><link>https://www.dealabs.com/bons-plans/ssd-test-123</link>'
                   '<pubDate>' + item()['pubDate'] + '</pubDate></item></channel></rss>').encode()
            from unittest.mock import MagicMock
            response = MagicMock()
            response.__enter__.return_value.read.return_value = xml
            detail_response = MagicMock()
            detail_response.__enter__.return_value.read.return_value = (
                b'<script>window.__INITIAL_STATE__ = '
                b'{"threadDetail":{"threadId":"123","price":100,"nextBestPrice":250}};</script>')
            def fake_open(request, timeout=None):
                return detail_response if request.full_url.endswith('/ssd-test-123') else response
            with patch.object(radar, 'urlopen', side_effect=fake_open), patch.object(radar.time, 'time', return_value=NOW), patch.dict(radar.os.environ, {'DISCORD_WEBHOOK_URL': 'dummy'}), patch.object(radar, 'send_discord', side_effect=[None, RuntimeError('failed')]):
                with self.assertRaises(RuntimeError):
                    radar.run(status=True, state_path=target)
            self.assertEqual(radar.json.loads(target.read_text())['seen'], {})


if __name__ == '__main__':
    unittest.main()

class AlertVerificationTests(unittest.TestCase):
    def test_rotation_changes_first_deals(self):
        entries = [dict(link=f'https://www.dealabs.com/bons-plans/ssd-{i}') for i in range(40)]
        first = radar.ordered_items(entries, NOW)
        self.assertEqual(first, radar.ordered_items(entries, NOW + 60))
        self.assertNotEqual(first[:8], radar.ordered_items(entries, NOW + 300)[:8])

    def test_price_drop_reenables_check(self):
        offer = item(description='<strong>100€ - Marchand</strong>')
        seen = {offer['link']: {'price': '100', 'sent_at': NOW}}
        self.assertTrue(radar.unchanged_alert(offer, seen))
        offer['description'] = '<strong>90€ - Marchand</strong>'
        self.assertFalse(radar.unchanged_alert(offer, seen))

    def test_rss_discount_without_matching_page_does_not_alert(self):
        from unittest.mock import MagicMock
        with TemporaryDirectory() as folder:
            rss = ('<rss><channel><item><title>SSD 100€ au lieu de 250€</title>'
                   '<description><![CDATA[<strong>100€ - Marchand</strong>]]></description>'
                   '<link>https://www.dealabs.com/bons-plans/ssd-test-123</link>'
                   '<pubDate>' + item()['pubDate'] + '</pubDate></item></channel></rss>').encode()
            response = MagicMock()
            response.__enter__.return_value.read.return_value = rss
            with patch.object(radar, 'urlopen', return_value=response), patch.object(radar.time, 'time', return_value=NOW), patch.dict(radar.os.environ, {'DISCORD_WEBHOOK_URL': 'dummy'}), patch.object(radar, 'send_discord') as send:
                radar.run(state_path=Path(folder) / 'state.json')
            send.assert_not_called()


class DetailedPageTests(unittest.TestCase):
    def page(self, data):
        import json, html
        return '<div data-vue3="' + html.escape(json.dumps({'props': {'thread': data}}), quote=True) + '"></div>'

    def test_observed_rss_prefix(self):
        self.assertEqual(radar.feed_price('<strong>549€ - E.Leclerc</strong><br/>Promo'), Decimal('549'))
        self.assertEqual(radar.feed_price('<strong>2,99€ - Xbox Store</strong>'), Decimal('2.99'))

    def test_matching_thread_reference(self):
        html = self.page({'threadId': 123, 'price': 100, 'nextBestPrice': 250})
        values, _ = radar.extract_reference(html, item()['link'], Decimal('100'))
        self.assertEqual(values, (Decimal('100'), Decimal('250'), Decimal('60')))

    def test_unrelated_thread_rejected(self):
        html = self.page({'threadId': 456, 'price': 100, 'nextBestPrice': 250})
        self.assertIsNone(radar.extract_reference(html, item()['link'], Decimal('100'))[0])

    def test_changed_price_rejected(self):
        html = self.page({'threadId': 123, 'price': 120, 'nextBestPrice': 250})
        self.assertIsNone(radar.extract_reference(html, item()['link'], Decimal('100'))[0])

    def test_expired_and_wrong_currency(self):
        for extra in [{'isExpired': True}, {'currency': 'USD'}]:
            html = self.page(dict(threadId=123, price=100, nextBestPrice=250, **extra))
            self.assertIsNone(radar.extract_reference(html, item()['link'], Decimal('100'))[0])

    def test_popularity_does_not_become_discount(self):
        html = self.page({'threadId': 123, 'price': 100, 'temperature': 124})
        self.assertIsNone(radar.extract_reference(html, item()['link'], Decimal('100'))[0])

    def test_conflicting_references_fail_closed(self):
        html = self.page({'threadId': 123, 'price': 100, 'nextBestPrice': 250})
        html += self.page({'threadId': 123, 'price': 100, 'nextBestPrice': 350})
        self.assertIsNone(radar.extract_reference(html, item()['link'], Decimal('100'))[0])

    def test_digital_games_excluded(self):
        self.assertIsNone(radar.candidate(item('Xbox jeu à 20€ au lieu de 100€ (Dématérialisé)'), NOW)[0])

class QuietScheduleTests(unittest.TestCase):
    def test_scheduled_failure_sends_no_discord_report(self):
        from urllib.error import URLError
        with TemporaryDirectory() as directory:
            with patch.object(radar, 'urlopen', side_effect=URLError('offline')), patch.dict(radar.os.environ, {'DISCORD_WEBHOOK_URL': 'dummy'}), patch.object(radar, 'send_discord') as send:
                code = radar.run(state_path=Path(directory) / 'state.json')
            self.assertEqual(code, 2)
            send.assert_not_called()

class ObservedInitialStateTests(unittest.TestCase):
    def test_actual_assignment_shape_and_offer_identity(self):
        # Reduced fixture from the two HTML pages captured by GitHub Actions.
        import json
        for deal_id, price, reference in [(3437051, '549', '599.99'), (3437142, '74.99', '120.23')]:
            state = {'threadDetail': {'threadId': str(deal_id), 'price': float(price), 'nextBestPrice': float(reference), 'status': 'Activated', 'isExpired': False},
                     'recommendations': [{'threadId': '99', 'price': 1, 'nextBestPrice': 100}]}
            page = '<script>var modulesConfig = {}; window.__INITIAL_STATE__ = ' + json.dumps(state) + '; window.__RESPONSE_DATA__ = [];</script>'
            result, _ = radar.extract_reference(page, f'https://www.dealabs.com/bons-plans/test-{deal_id}', Decimal(price))
            self.assertEqual(result[1], Decimal(reference))
            self.assertLess(result[2], Decimal('60'))

    def test_qualifying_offer_in_same_actual_structure(self):
        page = '<script>window.__INITIAL_STATE__ = {"threadDetail":{"threadId":"123","price":100,"nextBestPrice":250}};</script>'
        result, _ = radar.extract_reference(page, item()['link'], Decimal('100'))
        self.assertEqual(radar.candidate(item('SSD', '<strong>100€ - Marchand</strong>'), NOW, result)[1], 'retenu')

    def test_missing_reference_in_real_structure_is_not_invented(self):
        page = '<script>window.__INITIAL_STATE__ = {"threadDetail":{"threadId":"123","price":100,"nextBestPrice":null},"other":{"threadId":"456","price":100,"nextBestPrice":250}};</script>'
        self.assertIsNone(radar.extract_reference(page, item()['link'], Decimal('100'))[0])

class ScopeAndSourceTests(unittest.TestCase):
    def test_lego_alert_is_now_rejected(self):
        offer = item('Lot de 2 briques de rangement empilables Lego', '<strong>21,99€ - Marchand</strong>')
        self.assertIsNone(radar.candidate(offer, NOW, (Decimal('21.99'), Decimal('59.99'), Decimal('63.3')))[0])

    def test_it_and_smartphone_only(self):
        for title in ['Smartphone Samsung Galaxy S25', 'SSD Samsung', 'PC portable Lenovo', 'Grafikkarte GeForce RTX', 'Clavier Logitech']:
            self.assertIsNotNone(radar.candidate(item(title), NOW, (Decimal('100'), Decimal('600'), Decimal('85')))[0])
        for title in ['Casque Star Wars', 'Dyson aspirateur', 'Galaxy Watch', 'Tablette de chocolat', 'Coque pour iPhone']:
            offer = item(title)
            self.assertIsNone(radar.candidate(offer, NOW, (Decimal('100'), Decimal('250'), Decimal('60')))[0])

    def test_german_link_keeps_its_domain_and_country(self):
        offer = item('Grafikkarte RTX à 100€ au lieu de 250€')
        offer['link'] = 'https://www.mydealz.de/deals/rtx-123'
        result, reason = radar.candidate(offer, NOW)
        self.assertEqual(reason, 'retenu')
        self.assertEqual(result['url'], offer['link'])
        self.assertIn('Allemagne', radar.alert_text(result))
        self.assertIn('livraison en France', radar.alert_text(result))

    def test_german_thousands_format(self):
        self.assertEqual(radar.feed_price('<strong>1.299,99€ - Amazon</strong>'), Decimal('1299.99'))


class CibleTests(unittest.TestCase):
    def deal(self, title, price):
        return radar.cible_deal(item(title, f'<strong>{price}€ - Amazon</strong>'), NOW)

    def test_composants_sous_la_cible(self):
        self.assertEqual(self.deal('Carte graphique MSI GeForce RTX 5070 Ti Ventus 3X OC', '829,99')['cible'], 'RTX 5070 Ti')
        self.assertEqual(self.deal('Sapphire Pulse Radeon RX 9070 XT 16 Go', '699')['cible'], 'RX 9070 XT')
        self.assertEqual(self.deal('Processeur AMD Ryzen 7 7800X3D', '299,99')['cible'], 'Ryzen 7 7800X3D / 9800X3D')
        self.assertEqual(self.deal('Kit RAM Corsair Vengeance DDR5 32 Go (2x16 Go) 6000 MHz', '179,99')['cible'], 'RAM DDR5 32 Go')
        self.assertEqual(self.deal('Carte mere ASUS TUF Gaming B850-Plus WiFi', '149,90')['cible'], 'Carte mere B850')

    def test_au_dessus_de_la_cible(self):
        self.assertIsNone(self.deal('MSI GeForce RTX 5070 Ti Ventus 3X OC', '1553'))
        self.assertIsNone(self.deal('Kit RAM DDR5 32 Go (2x16 Go)', '615,99'))

    def test_pc_complets_et_portables_exclus(self):
        self.assertIsNone(self.deal('PC portable Lenovo Legion RTX 5070 Ti', '799'))
        self.assertIsNone(self.deal('PC Gamer Ryzen 7 7800X3D RTX 5070 Ti', '320'))
        self.assertIsNone(self.deal('Kit RAM SO-DIMM DDR5 32 Go', '120'))

    def test_texte_alerte_cible(self):
        texte = radar.alert_text(self.deal('Sapphire Pulse Radeon RX 9070 XT', '699'))
        self.assertIn('Prix cible atteint : RX 9070 XT', texte)
        self.assertIn('699.00 €', texte)


class GamingTests(unittest.TestCase):
    def test_grosse_offre_console_retenue(self):
        deal, reason = radar.candidate(item('Console Sony PS5 Slim à 99€ au lieu de 499€'), NOW)
        self.assertEqual(reason, 'retenu')

    def test_petit_jeu_console_ignore(self):
        self.assertIsNone(radar.candidate(item('Jeu PS5 Astro Bot à 29€ au lieu de 79€'), NOW)[0])
        self.assertEqual(radar.candidate(item('Jeu PS5 Astro Bot à 25€ au lieu de 199€'), NOW)[1], 'prix_trop_faible')

    def test_manette_au_dessus_du_minimum(self):
        self.assertEqual(radar.candidate(item('Manette Xbox Elite Series 2 à 89€ au lieu de 449€'), NOW)[1], 'retenu')


class SeuilsTests(unittest.TestCase):
    def test_composant_pc_a_50(self):
        self.assertEqual(radar.candidate(item('Carte graphique RTX 5070 Ti à 499€ au lieu de 999€'), NOW)[1], 'retenu')

    def test_reste_a_80(self):
        self.assertEqual(radar.candidate(item('PC portable gamer RTX 5070 à 700€ au lieu de 1400€'), NOW)[1], 'sous_le_seuil')
        self.assertEqual(radar.candidate(item('Console PS5 Pro à 500€ au lieu de 799€'), NOW)[1], 'sous_le_seuil')
        self.assertEqual(radar.candidate(item('Console PS5 Pro à 150€ au lieu de 799€'), NOW)[1], 'retenu')


class ReventeTests(unittest.TestCase):
    def test_portable_1500_a_500_part_en_revente(self):
        deal, raison = radar.candidate(item('PC portable Asus Vivobook 16 à 500€ au lieu de 1500€'), NOW)
        self.assertEqual(raison, 'retenu')
        self.assertGreaterEqual(deal['revente']['marge'], 150)
        self.assertEqual(radar.salon(deal), 'revente')
        self.assertIn('marge nette', radar.alert_text(deal))

    def test_ps5_pro_a_300_revente(self):
        deal, raison = radar.candidate(item('Console PS5 Pro à 300€ au lieu de 799€'), NOW)
        self.assertEqual((raison, radar.salon(deal)), ('retenu', 'revente'))

    def test_marge_trop_faible(self):
        self.assertEqual(radar.candidate(item('PC portable gamer RTX 5070 à 700€ au lieu de 1400€'), NOW)[1], 'sous_le_seuil')

    def test_pourcentage_seul_ne_suffit_pas(self):
        self.assertEqual(radar.candidate(item('PC portable Asus Vivobook à 500€ -67%'), NOW)[1], 'sous_le_seuil')

    def test_composant_pc_va_dans_salon_pc(self):
        deal, _ = radar.candidate(item('Carte graphique RTX 5070 Ti à 499€ au lieu de 999€'), NOW)
        self.assertEqual(radar.salon(deal), 'pc')


class SanteTests(unittest.TestCase):
    """Le controle de sante ne doit signaler que les vraies pannes."""
    def lancer(self, resultat_fiche):
        import io
        rss = ('<rss><channel><item><title>Carte graphique RTX 5070 Ti</title>'
               '<description>&lt;strong&gt;499€ - Marchand&lt;/strong&gt;</description>'
               '<link>https://www.dealabs.com/bons-plans/rtx-123</link>'
               f'<pubDate>{format_datetime(datetime.fromtimestamp(NOW, timezone.utc))}</pubDate></item></channel></rss>').encode()
        class Reponse(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): pass
        with TemporaryDirectory() as d, \
             patch.object(radar, 'urlopen', side_effect=lambda *a, **k: Reponse(rss)), \
             patch.object(radar, 'enrich_item', return_value=(None, resultat_fiche)), \
             patch.object(radar.time, 'time', return_value=NOW), patch.object(radar.time, 'sleep'):
            return radar.run(dry_run=True, state_path=Path(d) / 'state.json')

    def test_offre_sans_prix_habituel_nest_pas_une_panne(self):
        self.assertEqual(self.lancer('reference_absente_ou_ambigue; champs=adEligibilityStatus,canonicalUrl'), 0)

    def test_fiche_bloquee_est_une_panne(self):
        self.assertEqual(self.lancer('HTTP 403'), 2)
