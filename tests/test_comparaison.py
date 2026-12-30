import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import scanner_categories as s


def produit(titre, prix, dispo="in-stock"):
    return {"titre": titre, "prix": prix, "url": "https://exemple.fr/1", "dispo": dispo,
            "ref": "R1", "detail": ""}


def baisse(site, titre, prix):
    return {"type": "BAISSE", "site": site, "produit": produit(titre, prix), "ref": prix * 2,
            "baisse": 50.0, "src": {"site": site, "mode": "baisse"}, "revente": None}


class SignatureTests(unittest.TestCase):
    def test_meme_produit_entre_boutiques(self):
        ta = "DDR5 G.Skill RipJaws M5 Neo Blanc RGB - 32 Go (2 x 16 Go) 6000 MHz - CAS 36"
        ldlc = "G.Skill Ripjaws M5 Neo RGB 32 Go (2 x 16 Go) DDR5 6000 MHz CL36 - Blanc"
        self.assertTrue(s.meme_produit(s.signature(ta), s.signature(ldlc)))

    def test_kits_et_latences(self):
        ta = "DDR5 Textorm - 16 Go (2 x 8 Go) 5600 MHz - CAS 46"
        net = "Textorm - 2 x 8 Go (16 Go) - DDR5 5600 MHz - CL46"
        self.assertTrue(s.meme_produit(s.signature(ta), s.signature(net)))
        self.assertEqual(s.signature("CL36-36-36-96"), frozenset({"cl36"}))
        self.assertEqual(s.signature("CAS 36"), frozenset({"cl36"}))

    def test_variantes_differentes(self):
        paires = [
            ("Sony PlayStation 5 Pro", "Sony PlayStation 5"),
            ("ASRock B850M-X R2.0", "ASRock B850M-X WiFi R2.0"),
            ("ASRock B850 Pro RS WiFi", "ASRock B850 Pro-A WiFi"),
            ("Corsair Vengeance RGB DDR5 16 Go 6000 MHz CL38",
             "DDR5 Corsair Vengeance - 16 Go 6000 MHz - CAS 38"),
            ("ASUS Dual GeForce RTX 5070 Ti 16 Go OC", "ASUS Dual GeForce RTX 5070 Ti 16 Go"),
            ("Samsung SSD 870 EVO 1 To", "Samsung SSD 870 EVO 500 Go"),
            ("Apple iPhone 16 128 Go Blanc", "Apple iPhone 16 128 Go Noir"),
            ("Xbox Series X 1 To", "Xbox Series S 1 To"),
            ("G.Skill Ripjaws M5 Neo RGB 32 Go (2 x 16 Go) DDR5 6000 MHz CL36 - Blanc",
             "DDR5 G.Skill RipJaws M5 Blanc RGB - 32 Go (2 x 16 Go) 6000 MHz - CAS 36"),
        ]
        for a, b in paires:
            self.assertFalse(s.meme_produit(s.signature(a), s.signature(b)), (a, b))

    def test_titre_trop_court_ignore(self):
        self.assertFalse(s.signature_utile(s.signature("Sony PlayStation")))


class CroiserSitesTests(unittest.TestCase):
    TITRE = "Corsair Vengeance DDR5 32 Go (2 x 16 Go) 5200 MHz CL40"

    def test_baisse_ignoree_si_moins_cher_ailleurs(self):
        alertes = [baisse("LDLC", self.TITRE, 599.95)]
        offres = [("Top Achat", produit("DDR5 Corsair Vengeance - 32 Go (2 x 16 Go) 5200 MHz - CAS 40", 563.99)),
                  ("LDLC", produit(self.TITRE, 599.95))]
        self.assertEqual(s.croiser_sites(alertes, offres), [])

    def test_baisse_gardee_avec_prix_ailleurs(self):
        alertes = [baisse("Top Achat", "DDR5 Corsair Vengeance - 32 Go (2 x 16 Go) 5200 MHz - CAS 40", 563.99)]
        offres = [("Top Achat", produit("DDR5 Corsair Vengeance - 32 Go (2 x 16 Go) 5200 MHz - CAS 40", 563.99)),
                  ("LDLC", produit(self.TITRE, 599.95)),
                  ("Materiel.net", produit(self.TITRE, 610.0, dispo="out-of-stock"))]
        gardees = s.croiser_sites(alertes, offres)
        self.assertEqual(len(gardees), 1)
        self.assertEqual([(q["site"], q["prix"]) for q in gardees[0]["ailleurs"]], [("LDLC", 599.95)])
        self.assertIn("Ailleurs : LDLC 599,95 €", s.texte_alerte(gardees[0]))

    def test_doublon_entre_sites_garde_le_moins_cher(self):
        alertes = [baisse("LDLC", self.TITRE, 599.95), baisse("Top Achat", "DDR5 Corsair Vengeance - 32 Go (2 x 16 Go) 5200 MHz - CAS 40", 563.99)]
        offres = [("LDLC", produit(self.TITRE, 599.95)),
                  ("Top Achat", produit("DDR5 Corsair Vengeance - 32 Go (2 x 16 Go) 5200 MHz - CAS 40", 563.99))]
        gardees = s.croiser_sites(alertes, offres)
        self.assertEqual(len(gardees), 1)
        self.assertEqual(gardees[0]["site"], "Top Achat")

    def test_cible_non_modifiee(self):
        cible = {"type": "CIBLE", "site": "LDLC", "produit": produit(self.TITRE, 320.0), "libelle": "RAM"}
        offres = [("Top Achat", produit("DDR5 Corsair Vengeance - 32 Go (2 x 16 Go) 5200 MHz - CAS 40", 300.0))]
        self.assertEqual(s.croiser_sites([cible], offres), [cible])


if __name__ == '__main__':
    unittest.main()
