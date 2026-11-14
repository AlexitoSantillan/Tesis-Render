import os
import unittest
from datetime import timedelta

from utils.tiempo import ahora_lima


@unittest.skipUnless(
    os.getenv("RUN_INGRESOS_HTTP") == "1"
    and os.getenv("ALLOW_INGRESOS_TEST_DB") == "1",
    "Pruebas HTTP requieren RUN_INGRESOS_HTTP=1 y ALLOW_INGRESOS_TEST_DB=1",
)
class IngresosProveedorHttpTest(unittest.TestCase):
    """Pruebas opt-in del vínculo opcional ingreso -> proveedor."""

    DB_NAME = "albeyro_test"
    USERNAME = "TEST-INGRESO-USUARIO"
    PASSWORD = "Temp#Ingresos2026!"
    PROVEEDOR_ACTIVO_RUC = "20999999001"
    PROVEEDOR_INACTIVO_RUC = "20999999019"

    @classmethod
    def setUpClass(cls):
        if os.getenv("DB_NAME") != cls.DB_NAME:
            raise unittest.SkipTest("La prueba HTTP solo puede usar DB_NAME=albeyro_test")
        from app import app
        from database import get_connection
        from utils.auth_utils import hash_password

        cls.app = app
        cls.client = app.test_client()
        cls.get_connection = get_connection
        cls._cleanup_fixture()
        conexion = get_connection()
        try:
            with conexion.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO usuarios
                        (nombre, usuario, password_hash, rol, activo, primer_login)
                    VALUES (%s, %s, %s, 'GERENTE', TRUE, FALSE)
                    """,
                    (cls.USERNAME, cls.USERNAME, hash_password(cls.PASSWORD)),
                )
                cursor.execute(
                    """
                    INSERT INTO proveedores (ruc, razon_social, creado_por)
                    VALUES (%s, 'TEST-INGRESO-PROVEEDOR',
                            (SELECT id FROM usuarios WHERE usuario = %s))
                    RETURNING id
                    """,
                    (cls.PROVEEDOR_ACTIVO_RUC, cls.USERNAME),
                )
                cls.proveedor_id = cursor.fetchone()[0]
                cursor.execute(
                    """
                    INSERT INTO proveedores (ruc, razon_social, activo, creado_por)
                    VALUES (%s, 'TEST-INGRESO-INACTIVO', FALSE,
                            (SELECT id FROM usuarios WHERE usuario = %s))
                    RETURNING id
                    """,
                    (cls.PROVEEDOR_INACTIVO_RUC, cls.USERNAME),
                )
                cls.proveedor_inactivo_id = cursor.fetchone()[0]
                cursor.execute(
                    """
                    SELECT p.id, pp.presentacion_id
                      FROM productos p
                      JOIN producto_presentaciones pp ON pp.producto_id = p.id
                     WHERE p.activo AND pp.activo
                     ORDER BY p.id, pp.presentacion_id
                     LIMIT 1
                    """
                )
                producto = cursor.fetchone()
                if producto is None:
                    raise unittest.SkipTest("La copia no tiene producto/presentación activa")
                cls.producto_id, cls.presentacion_id = producto
            conexion.commit()
        finally:
            conexion.close()
        respuesta = cls.client.post(
            "/api/auth/login",
            json={"usuario": cls.USERNAME, "password": cls.PASSWORD},
        )
        if respuesta.status_code != 200:
            raise unittest.SkipTest("No se pudo iniciar sesión con el usuario de prueba")
        cls.headers = {"Authorization": f"Bearer {respuesta.get_json()['token']}"}

    @classmethod
    def tearDownClass(cls):
        cls._cleanup_fixture()

    @classmethod
    def _cleanup_fixture(cls):
        try:
            conexion = cls.get_connection()
        except AttributeError:
            from database import get_connection
            conexion = get_connection()
        try:
            with conexion.cursor() as cursor:
                cursor.execute(
                    """
                    DELETE FROM movimientos_stock
                     WHERE lote_id IN (
                         SELECT l.id
                           FROM lotes l
                           JOIN ingreso_detalles d ON d.id = l.ingreso_detalle_id
                           JOIN ingresos_mercaderia i ON i.id = d.ingreso_id
                          WHERE i.documento_ref LIKE 'TEST-INGRESO-%'
                     )
                    """
                )
                cursor.execute(
                    """
                    DELETE FROM lotes
                     WHERE ingreso_detalle_id IN (
                         SELECT d.id
                           FROM ingreso_detalles d
                           JOIN ingresos_mercaderia i ON i.id = d.ingreso_id
                          WHERE i.documento_ref LIKE 'TEST-INGRESO-%'
                     )
                    """
                )
                cursor.execute(
                    "DELETE FROM ingresos_mercaderia WHERE documento_ref LIKE 'TEST-INGRESO-%'"
                )
                cursor.execute(
                    "DELETE FROM proveedores WHERE ruc IN (%s, %s)",
                    (cls.PROVEEDOR_ACTIVO_RUC, cls.PROVEEDOR_INACTIVO_RUC),
                )
                cursor.execute("DELETE FROM usuarios WHERE usuario = %s", (cls.USERNAME,))
            conexion.commit()
        finally:
            conexion.close()

    def _body(self, documento, proveedor_id=None, proveedor=None):
        return {
            "proveedor_id": proveedor_id,
            "proveedor": proveedor,
            "documento_ref": documento,
            "lineas": [{
                "producto_id": self.producto_id,
                "presentacion_id": self.presentacion_id,
                "cantidad": 1,
                "fecha_vencimiento": (ahora_lima().date() + timedelta(days=30)).isoformat(),
                "codigo_lote": f"{documento}-LOTE",
            }],
        }

    def test_con_proveedor_usa_razon_social_y_lista(self):
        respuesta = self.client.post(
            "/api/ingresos", json=self._body("TEST-INGRESO-CON", self.proveedor_id), headers=self.headers
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.get_json())
        datos = respuesta.get_json()
        self.assertEqual(datos["proveedor_id"], self.proveedor_id)
        self.assertEqual(datos["proveedor"], "TEST-INGRESO-PROVEEDOR")
        lista = self.client.get("/api/ingresos", headers=self.headers)
        self.assertEqual(lista.status_code, 200)
        fila = next(item for item in lista.get_json() if item["id"] == datos["id"])
        self.assertEqual(fila["proveedor_id"], self.proveedor_id)
        self.assertEqual(fila["proveedor"], "TEST-INGRESO-PROVEEDOR")

    def test_sin_proveedor_conserva_comportamiento(self):
        respuesta = self.client.post(
            "/api/ingresos", json=self._body("TEST-INGRESO-SIN"), headers=self.headers
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.get_json())
        self.assertIsNone(respuesta.get_json()["proveedor_id"])

    def test_proveedor_inactivo_y_inexistente_rechazados(self):
        inactivo = self.client.post(
            "/api/ingresos", json=self._body("TEST-INGRESO-INACTIVO", self.proveedor_inactivo_id), headers=self.headers
        )
        self.assertEqual(inactivo.status_code, 400)
        inexistente = self.client.post(
            "/api/ingresos", json=self._body("TEST-INGRESO-INEXISTENTE", 999999999), headers=self.headers
        )
        self.assertEqual(inexistente.status_code, 400)


if __name__ == "__main__":
    unittest.main()
