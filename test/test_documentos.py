import unittest

from utils.documentos import normalizar_documento, validar_dni, validar_ruc


class DocumentosTest(unittest.TestCase):
    def test_normalizar_documento(self):
        self.assertEqual(normalizar_documento("20 131-312 955"), "20131312955")

    def test_dni(self):
        self.assertTrue(validar_dni("1234-5678"))
        self.assertFalse(validar_dni("1234567"))
        self.assertFalse(validar_dni("1234567A"))

    def test_ruc_validos(self):
        self.assertTrue(validar_ruc("20131312955"))
        self.assertTrue(validar_ruc("20601030013"))

    def test_ruc_invalidos(self):
        self.assertFalse(validar_ruc("20131312956"))
        self.assertFalse(validar_ruc("2013131295"))
        self.assertFalse(validar_ruc("2060103001A"))


if __name__ == "__main__":
    unittest.main()
