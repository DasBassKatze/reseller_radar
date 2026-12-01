import unittest
from unittest.mock import patch

import parts_catalog
from filters import GENERATIONS, criteria, select_car


class PartsCatalogTest(unittest.TestCase):
    vin = "WF0KXXGCBKHM12345"

    def test_external_vin_requires_explicit_consent(self):
        with self.assertRaisesRegex(ValueError, "Подтвердите"):
            parts_catalog.fields({"q": "тормозные колодки", "vin": self.vin})
        with self.assertRaisesRegex(ValueError, "отдельное поле"):
            parts_catalog.fields({"q": f"колодки {self.vin}"})
        self.assertEqual(parts_catalog.fields({"q": "колодки", "vin": self.vin.lower(), "consent": "on"}),
                         ("колодки", self.vin))

    def test_vin_search_uses_indexed_vehicle_and_reads_crosses(self):
        vehicle = {"id": 55, "brand": "Ford", "name": "Focus", "state": "success", "identString": self.vin}
        part = {"oem": "B123", "brand": "Test", "detailNames": ["Колодки"],
                "replacements": [{"replacementFor": "C456"}, {"replacementFor": "C456"}]}
        credentials = ("login", "password")
        with patch.object(parts_catalog, "request", side_effect=[[vehicle], [part]]) as request:
            found = parts_catalog.search(credentials, "колодки", self.vin)
        self.assertEqual(found["vehicle"], "Ford Focus")
        self.assertTrue(found["vin_matched"])
        self.assertEqual(found["parts"][0]["crosses"], ["C456"])
        self.assertEqual(request.call_args_list[0].kwargs, {"identString": self.vin})
        self.assertEqual(request.call_args_list[1].kwargs,
                         {"query": "колодки", "page": 0, "size": 20, "autoInfoId": 55})
        self.assertNotIn(self.vin, str(found))

    def test_unmatched_vin_never_falls_back_to_unrestricted_parts(self):
        with patch.object(parts_catalog, "request", return_value=[]) as request:
            with self.assertRaisesRegex(parts_catalog.CatalogError, "нет однозначной"):
                parts_catalog.search(("login", "password"), "колодки", self.vin)
        self.assertEqual(request.call_count, 1)


class GenerationCatalogTest(unittest.TestCase):
    def test_regional_models_resolve_and_old_ids_remain(self):
        rules = criteria([["Россия", "LADA", "Vesta", "@2022-0"],
                          ["Китай", "Haval", "Jolion", "@2023-0"],
                          ["Чехия", "Skoda", "Octavia", "@2017-2023"]])
        self.assertEqual(select_car("Лада Веста NG, 2022", rules), ("LADA", "Vesta", "NG"))
        self.assertEqual(select_car("Хавейл Джолион I Рестайлинг 2024", rules),
                         ("Haval", "Jolion", "I Рестайлинг"))
        self.assertEqual(select_car("Skoda Octavia III (A7) Рестайлинг, 2017", rules),
                         ("Skoda", "Octavia", "A7 Рестайлинг"))
        self.assertIsNone(select_car("Лада Веста, 2022", rules))
        self.assertIn("@2005-2010", {row[0] for row in GENERATIONS["Ford"]["Explorer"]})

    def test_longer_model_does_not_match_shorter_models_generation(self):
        rules = criteria([["Китай", "Chery", "Tiggo 7 Pro", "@2020-2024"]])
        self.assertIsNone(select_car("Chery Tiggo 7 Pro Max I 2023", rules))
        self.assertEqual(select_car("Chery Tiggo 7 Pro I 2023", rules), ("Chery", "Tiggo 7 Pro", "I"))
