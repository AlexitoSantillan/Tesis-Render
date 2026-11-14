import os
import unittest
from unittest.mock import patch

from routes.proveedores_routes import (
    ErrorValidacionProveedor,
    _normalizar_ruc,
    _validar_payload,
)


class ProveedoresValidacionTest(unittest.TestCase):
    def test_ruc_valido_y_textos_normalizados(self):
        datos = _validar_payload({
            "ruc": "20 131-312 955",
            "razon_social": "  proveedor   demo ",
            "plazo_credito_dias": 7,
        })
        self.assertEqual(datos["ruc"], "20131312955")
        self.assertEqual(datos["razon_social"], "PROVEEDOR DEMO")
        self.assertEqual(datos["plazo_credito_dias"], 7)

    def test_ruc_invalido(self):
        with self.assertRaises(ErrorValidacionProveedor):
            _normalizar_ruc("20131312956")

    def test_limites_de_plazo(self):
        base = {"ruc": "20131312955", "razon_social": "Demo"}
        self.assertEqual(_validar_payload({**base, "plazo_credito_dias": 365})["plazo_credito_dias"], 365)
        self.assertEqual(_validar_payload({**base, "dias_entrega": 90})["dias_entrega"], 90)
        with self.assertRaises(ErrorValidacionProveedor):
            _validar_payload({**base, "plazo_credito_dias": 366})
        with self.assertRaises(ErrorValidacionProveedor):
            _validar_payload({**base, "dias_entrega": 91})


class ProveedoresPermisosHttpTest(unittest.TestCase):
    """Pruebas HTTP que no acceden a PostgreSQL ni escriben datos."""

    @classmethod
    def setUpClass(cls):
        from app import app
        cls.app = app
        cls.cliente = app.test_client()

    def test_sin_token_devuelve_401(self):
        respuesta = self.cliente.get("/api/proveedores")
        self.assertEqual(respuesta.status_code, 401)

    def test_vendedor_devuelve_403(self):
        payload = {"usuario_id": 99, "rol": "VENDEDOR"}
        with patch("utils.decorators.verificar_token", return_value=payload), \
             patch("utils.decorators.usuario_activo", return_value=True):
            respuesta = self.cliente.get(
                "/api/proveedores",
                headers={"Authorization": "Bearer token-de-prueba"},
            )
        self.assertEqual(respuesta.status_code, 403)

    def test_secretaria_no_puede_cambiar_estado(self):
        payload = {"usuario_id": 99, "rol": "SECRETARIA"}
        with patch("utils.decorators.verificar_token", return_value=payload), \
             patch("utils.decorators.usuario_activo", return_value=True):
            respuesta = self.cliente.delete(
                "/api/proveedores/1",
                headers={"Authorization": "Bearer token-de-prueba"},
            )
        self.assertEqual(respuesta.status_code, 403)


@unittest.skipUnless(
    os.getenv("RUN_PROVEEDORES_HTTP") == "1"
    and os.getenv("ALLOW_PROVEEDORES_TEST_DB") == "1",
    "Pruebas CRUD requieren una BD de pruebas y ambas variables de autorización",
)
class ProveedoresCrudHttpTest(unittest.TestCase):
    """Flujo CRUD opt-in con credenciales y BD de pruebas proporcionadas por el usuario."""

    @classmethod
    def setUpClass(cls):
        from app import app
        from database import get_connection

        cls.app = app
        cls.cliente = app.test_client()
        cls.ruc = "20601030013"
        cls.usuario_gerente = os.getenv("PROVEEDORES_TEST_USUARIO")
        cls.password_gerente = os.getenv("PROVEEDORES_TEST_PASSWORD")
        cls.usuario_secretaria = os.getenv("PROVEEDORES_TEST_SECRETARIA_USUARIO")
        cls.password_secretaria = os.getenv("PROVEEDORES_TEST_SECRETARIA_PASSWORD")
        if not all((cls.usuario_gerente, cls.password_gerente,
                    cls.usuario_secretaria, cls.password_secretaria)):
            raise unittest.SkipTest(
                "Define credenciales de una BD de pruebas para RUN_PROVEEDORES_HTTP=1"
            )

        cls.conexion = get_connection()
        with cls.conexion.cursor() as cursor:
            cursor.execute("DELETE FROM proveedores WHERE ruc = %s", (cls.ruc,))
        cls.conexion.commit()
        cls.conexion.close()

        cls.token_gerente = cls._login(cls.usuario_gerente, cls.password_gerente)
        cls.token_secretaria = cls._login(cls.usuario_secretaria, cls.password_secretaria)

    @classmethod
    def _login(cls, usuario, password):
        respuesta = cls.cliente.post(
            "/api/auth/login",
            json={"usuario": usuario, "password": password},
        )
        if respuesta.status_code != 200:
            raise unittest.SkipTest("Las credenciales de la BD de pruebas no son válidas")
        return respuesta.get_json()["token"]

    @classmethod
    def tearDownClass(cls):
        from database import get_connection

        conexion = get_connection()
        try:
            with conexion.cursor() as cursor:
                cursor.execute("DELETE FROM proveedores WHERE ruc = %s", (cls.ruc,))
            conexion.commit()
        finally:
            conexion.close()

    def test_crud_con_datos_test_prov(self):
        encabezado_secretaria = {"Authorization": f"Bearer {self.token_secretaria}"}
        encabezado_gerente = {"Authorization": f"Bearer {self.token_gerente}"}
        cuerpo = {
            "ruc": self.ruc,
            "razon_social": "TEST-PROV-RAZON SOCIAL",
            "nombre_comercial": "TEST-PROV",
            "plazo_credito_dias": 30,
            "dias_entrega": 6,
        }

        alta = self.cliente.post("/api/proveedores", json=cuerpo, headers=encabezado_secretaria)
        self.assertEqual(alta.status_code, 201)
        proveedor_id = alta.get_json()["id"]

        duplicado = self.cliente.post("/api/proveedores", json=cuerpo, headers=encabezado_secretaria)
        self.assertEqual(duplicado.status_code, 409)
        self.assertEqual(duplicado.get_json()["codigo"], "RUC_DUPLICADO")

        edicion = self.cliente.put(
            f"/api/proveedores/{proveedor_id}",
            json={"nombre_comercial": "TEST-PROV EDITADO"},
            headers=encabezado_secretaria,
        )
        self.assertEqual(edicion.status_code, 200)

        busqueda = self.cliente.get(
            "/api/proveedores?q=TEST-PROV&estado=todos&pagina=1&limite=10",
            headers=encabezado_secretaria,
        )
        self.assertEqual(busqueda.status_code, 200)
        self.assertTrue(busqueda.get_json())

        prohibido = self.cliente.delete(
            f"/api/proveedores/{proveedor_id}",
            headers=encabezado_secretaria,
        )
        self.assertEqual(prohibido.status_code, 403)

        desactivar = self.cliente.delete(
            f"/api/proveedores/{proveedor_id}",
            headers=encabezado_gerente,
        )
        self.assertEqual(desactivar.status_code, 200)

        reactivar = self.cliente.post(
            f"/api/proveedores/{proveedor_id}/reactivar",
            headers=encabezado_gerente,
        )
        self.assertEqual(reactivar.status_code, 200)


if __name__ == "__main__":
    unittest.main()
