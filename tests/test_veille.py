import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import veille_vps as v


class VeilleTests(unittest.TestCase):
    def test_vps_actif_rien(self):
        self.assertEqual(v.decider(0.2, {}, 1000), (None, {}))

    def test_vps_muet_alerte_une_fois(self):
        msg, etat = v.decider(3, {}, 1000)
        self.assertIn('signe de vie', msg)
        self.assertEqual(v.decider(4, etat, 1000 + 3600), (None, etat))

    def test_rappel_apres_12h(self):
        msg, _ = v.decider(20, {'alerte': 0}, 13 * 3600)
        self.assertIsNotNone(msg)

    def test_retour(self):
        msg, etat = v.decider(0.1, {'alerte': 5}, 1000)
        self.assertIn('de retour', msg)
        self.assertEqual(etat, {})

    def test_aucun_declenchement(self):
        msg, _ = v.decider(None, {}, 1000)
        self.assertIn('jamais', msg)


if __name__ == '__main__':
    unittest.main()
