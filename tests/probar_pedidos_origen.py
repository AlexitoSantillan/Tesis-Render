r"""Pruebas de origen MANUAL/OCR para POST /api/pedidos.

Ejecutar únicamente contra albeyro_test:
    $env:DB_NAME = "albeyro_test"
    $env:ALLOW_PEDIDOS_ORIGEN_TEST = "1"
    $env:PYTHONPATH = "."
    .\venv\Scripts\python.exe tests/probar_pedidos_origen.py
"""

import os
import unittest

from app import app
from database import get_connection
from utils.auth_utils import generar_token


if os.getenv("ALLOW_PEDIDOS_ORIGEN_TEST") != "1":
    raise SystemExit("Define ALLOW_PEDIDOS_ORIGEN_TEST=1 para ejecutar esta prueba")


def _verificar_base():
    conexion = get_connection()
    try:
        with conexion.cursor() as cursor:
            cursor.execute("SELECT current_database()")
            base = cursor.fetchone()[0]
    finally:
        conexion.close()
    if base != "albeyro_test":
        raise RuntimeError(f"Prueba bloqueada: base conectada={base!r}")


_verificar_base()


class PedidosOrigenTest(unittest.TestCase):
    vendedor_id = 2
    cliente_id = 1
    item = {
        "producto_id": 1,
        "presentacion_id": 1,
        "cantidad": 1,
        "es_bonificacion": False,
    }

    @classmethod
    def setUpClass(cls):
        cls.cliente = app.test_client()
        cls.creados = []
        cls.conteos_antes = cls._conteos()

    @classmethod
    def tearDownClass(cls):
        cls._limpiar(cls.creados)
        conteos_despues = cls._conteos()
        if cls.conteos_antes != conteos_despues:
            raise AssertionError(
                f"Los conteos no volvieron al estado inicial: "
                f"antes={cls.conteos_antes}, despues={conteos_despues}"
            )

    @staticmethod
    def _conteos():
        conexion = get_connection()
        try:
            with conexion.cursor() as cursor:
                resultado = {}
                for tabla in ("pedidos", "detalle_pedidos", "visitas"):
                    cursor.execute(f"SELECT COUNT(*) FROM {tabla}")
                    resultado[tabla] = cursor.fetchone()[0]
                return resultado
        finally:
            conexion.close()

    @classmethod
    def _limpiar(cls, pedidos):
        if not pedidos:
            return
        conexion = get_connection()
        try:
            with conexion.cursor() as cursor:
                for pedido_id in pedidos:
                    cursor.execute("DELETE FROM visitas WHERE pedido_id = %s", (pedido_id,))
                    cursor.execute("DELETE FROM pedidos WHERE id = %s", (pedido_id,))
            conexion.commit()
        finally:
            conexion.close()

    def _post(self, payload, token=True, rol="VENDEDOR"):
        headers = {}
        if token:
            jwt = generar_token(self.vendedor_id if rol == "VENDEDOR" else 1, rol)
            headers["Authorization"] = f"Bearer {jwt}"
        return self.cliente.post("/api/pedidos", json=payload, headers=headers)

    def _payload(self, **extra):
        payload = {
            "cliente_id": self.cliente_id,
            "items": [dict(self.item)],
            "condicion_pago": "CONTADO",
        }
        payload.update(extra)
        return payload

    def test_vendedor_crea_origen_ocr(self):
        respuesta = self._post(self._payload(origen="OCR"))
        self.assertEqual(respuesta.status_code, 201, respuesta.get_json())
        pedido_id = respuesta.get_json()["id"]
        self.creados.append(pedido_id)

        conexion = get_connection()
        try:
            with conexion.cursor() as cursor:
                cursor.execute("SELECT origen, estado FROM pedidos WHERE id = %s", (pedido_id,))
                self.assertEqual(cursor.fetchone(), ("OCR", "PENDIENTE"))
        finally:
            conexion.close()

    def test_vendedor_sin_origen_conserva_manual(self):
        respuesta = self._post(self._payload())
        self.assertEqual(respuesta.status_code, 201, respuesta.get_json())
        pedido_id = respuesta.get_json()["id"]
        self.creados.append(pedido_id)

        conexion = get_connection()
        try:
            with conexion.cursor() as cursor:
                cursor.execute("SELECT origen FROM pedidos WHERE id = %s", (pedido_id,))
                self.assertEqual(cursor.fetchone()[0], "MANUAL")
        finally:
            conexion.close()

    def test_origen_invalido_rechazado(self):
        respuesta = self._post(self._payload(origen="IMPORTADO"))
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("origen debe ser MANUAL u OCR", respuesta.get_json()["mensaje"])

    def test_solo_vendedor_y_token(self):
        gerente = self._post(self._payload(origen="OCR"), rol="GERENTE")
        self.assertEqual(gerente.status_code, 403)

        sin_token = self._post(self._payload(origen="OCR"), token=False)
        self.assertEqual(sin_token.status_code, 401)


if __name__ == "__main__":
    unittest.main()
