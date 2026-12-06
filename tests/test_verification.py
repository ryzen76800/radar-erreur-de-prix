import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import journal
import verification as v


class PrixSurFicheTests(unittest.TestCase):
    def test_format_ldlc(self):
        self.assertTrue(v.prix_present('<div class="price">949€<sup>99</sup></div>', 949.99))

    def test_espace_insecable_et_milliers(self):
        self.assertTrue(v.prix_present('<span>1&nbsp;049,99&nbsp;€</span>', 1049.99))
        self.assertTrue(v.prix_present('<span>1 049,99 €</span>', 1049.99))

    def test_donnees_structurees(self):
        self.assertTrue(v.prix_present('{"@type":"Offer","price":"949.90"}', 949.90))
        self.assertTrue(v.prix_present('{"price":949.9,"priceCurrency":"EUR"}', 949.90))
        self.assertTrue(v.prix_present('{"lowPrice":850}', 850.0))

    def test_pas_de_faux_positif(self):
        self.assertFalse(v.prix_present('<b>1949,99 €</b>', 949.99))
        self.assertFalse(v.prix_present('<b>949,995</b>', 949.99))
        self.assertFalse(v.prix_present('<b>89,99 €</b>', 9.99))
        self.assertFalse(v.prix_present('<b>Prix : 1 099,00 €</b>', 99.0))

    def test_sites_exclus(self):
        self.assertIsNone(v.prix_sur_fiche('https://www.amazon.fr/dp/B0TEST', 10.0))


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.ancien = journal.DB
        self.tmp = tempfile.TemporaryDirectory()
        journal.DB = Path(self.tmp.name) / 'alertes.db'

    def tearDown(self):
        journal.DB = self.ancien
        self.tmp.cleanup()

    def test_meme_lien_deux_sources(self):
        journal.noter('pricebuddy', 'BAISSE', 'https://www.ldlc.com/fiche/PB1.html?utm=x', 'RTX', 400.0, 900.0, True)
        self.assertTrue(journal.deja_envoye('https://ldlc.com/fiche/PB1.html', 400.0))
        self.assertTrue(journal.deja_envoye('https://ldlc.com/fiche/PB1.html', 395.0))   # -1 % : pas assez
        self.assertFalse(journal.deja_envoye('https://ldlc.com/fiche/PB1.html', 380.0))  # -5 % : on re-alerte
        self.assertFalse(journal.deja_envoye('https://ldlc.com/fiche/AUTRE.html', 400.0))

    def test_statistiques_semaine(self):
        self.assertIsNone(journal.semaine())
        journal.noter('scanner:LDLC', 'BAISSE', 'https://a.fr/1', 'x', 1.0, 3.0, True)
        journal.noter('scanner:LDLC', 'CIBLE', 'https://a.fr/2', 'y', 1.0, None, None)
        self.assertEqual(journal.semaine(), (2, 1, 1, 1))


if __name__ == '__main__':
    unittest.main()
