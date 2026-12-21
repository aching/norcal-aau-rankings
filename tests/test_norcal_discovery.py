import unittest

from scripts.batch_scrape import is_norcal_event


class NorCalDiscoveryTests(unittest.TestCase):
    def test_recognizes_previously_missing_norcal_cities(self):
        for city in ("Pittsburg", "Rocklin", "Pinole", "El Cerrito",
                     "El Dorado Hills ", "Auburn", "Hollister", "East Bay"):
            with self.subTest(city=city):
                self.assertTrue(is_norcal_event({"City": city, "State": "California"}))

    def test_rejects_same_named_city_outside_california(self):
        self.assertFalse(is_norcal_event({
            "City": "Auburn",
            "State": "Washington",
            "Name": "Battle in Seattle",
        }))

    def test_circuit_events_keep_their_geographic_bypass(self):
        self.assertTrue(is_norcal_event({
            "City": "Auburn",
            "State": "Washington",
            "Name": "Jr. EYBL Session",
        }))


if __name__ == "__main__":
    unittest.main()
