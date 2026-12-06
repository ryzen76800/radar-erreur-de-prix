import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import detecteur as d
import scanner_categories as s

URL = 'https://discord.com/api/webhooks/{}/' + 'a' * 30


def produit(titre, prix):
    return {"titre": titre, "prix": prix, "url": "https://x.fr/1", "dispo": "in_stock", "age_min": 5,
            "url_id": 1}


class SalonsTests(unittest.TestCase):
    def test_portable_brade_en_revente(self):
        a = dict(produit('PC portable Asus Vivobook 16', 500.0))
        with patch.object(d, 'reference', return_value=1500.0):
            alertes = d.analyser([a], {}, [])
        self.assertEqual(len(alertes), 1)
        self.assertEqual(d.salon(alertes[0]), 'revente')
        self.assertIn('marge nette', d.texte_alerte(dict(alertes[0], date='2026-12-06 10:00:00')))

    def test_petite_baisse_portable_ignoree(self):
        with patch.object(d, 'reference', return_value=1500.0):
            self.assertEqual(d.analyser([produit('PC portable Asus Vivobook 16', 1100.0)], {}, []), [])

    def test_composant_va_dans_salon_pc(self):
        with patch.object(d, 'reference', return_value=1000.0):
            alertes = d.analyser([produit('Carte graphique RTX 5070 Ti', 450.0)], {}, [])
        self.assertEqual(d.salon(alertes[0]), 'pc')

    def test_scanner_salons(self):
        cible = {"type": "CIBLE", "produit": {"titre": "Kingston 32 Go DDR5"}}
        rev = {"type": "BAISSE", "produit": {"titre": "Console PS5 Pro"}, "src": {"mode": "baisse"},
               "revente": {"marge": 200}}
        autre = {"type": "BAISSE", "produit": {"titre": "Manette"}, "src": {"mode": "baisse"}, "revente": None}
        self.assertEqual([s.salon(cible), s.salon(rev), s.salon(autre)], ['pc', 'revente', 'general'])

    def test_lien_par_salon_avec_repli(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / 'discord'
            f.write_text(f'DISCORD_WEBHOOK_URL={URL.format(1)}\nDISCORD_WEBHOOK_PC="{URL.format(2)}"\n')
            with patch.object(d, 'WEBHOOK_FILE', f), patch.object(s, 'WEBHOOK_FILE', f):
                self.assertEqual(d.webhook('pc'), URL.format(2))
                self.assertEqual(d.webhook('revente'), URL.format(1))   # pas encore cree : salon principal
                self.assertEqual(s.webhook('general'), URL.format(1))


if __name__ == '__main__':
    unittest.main()
