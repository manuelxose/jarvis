"""Figures written the way the cloned voice has to say them."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvis.adapters.tts.spoken import number_words, spoken


class SpokenTextTests(unittest.TestCase):
    def test_numbers(self):
        for n, words in [(0, "cero"), (16, "dieciséis"), (21, "veintiuno"), (30, "treinta"), (71, "setenta y uno"),
                         (100, "cien"), (101, "ciento uno"), (500, "quinientos"), (1000, "mil"), (2026, "dos mil veintiséis"),
                         (21000, "veintiún mil"), (31415, "treinta y un mil cuatrocientos quince"),
                         (999999, "novecientos noventa y nueve mil novecientos noventa y nueve")]:
            self.assertEqual(words, number_words(n))

    def test_the_sentences_that_were_misread(self):
        self.assertEqual("He encontrado tres archivos de dos coma cinco gigas en la carpeta de descargas.",
                         spoken("He encontrado 3 archivos de 2,5 GB en la carpeta de descargas."))
        self.assertEqual("Son las diez y cuarto. Tiene una reunión a las once con el equipo de diseño.",
                         spoken("Son las 10:15. Tiene una reunión a las 11 con el equipo de diseño."))
        self.assertEqual("CPU al treinta y cinco por ciento, memoria al sesenta y dos por ciento, GPU a setenta y un grados.",
                         spoken("CPU al 35 por ciento, memoria al 62 por ciento, GPU a 71 grados."))

    def test_units_decimals_and_clock(self):
        self.assertEqual("al treinta y uno por ciento", spoken("al 31%"))
        self.assertEqual("uno coma cero cinco gigas de ocho", spoken("1.05 GB de 8"))
        self.assertEqual("mil doscientos megas", spoken("1.200 MB"))
        self.assertEqual("setenta y un grados", spoken("71 °C"))
        self.assertEqual("a la una y media", spoken("a la 1:30"))
        self.assertEqual("a las nueve en punto", spoken("a las 9:00"))
        self.assertEqual("veintiún archivos", spoken("21 archivos"))

    def test_what_is_not_a_quantity_stays(self):
        for text in ["Listo, señor.", "Llame al 600123456.", "versión v2", "el commit a1b2c3", "en 192.168.1.10", "la 2.4.1"]:
            self.assertEqual(text, spoken(text))


if __name__ == "__main__":
    unittest.main()
