import os
import unittest
from datetime import timedelta
from decimal import Decimal

from routes.compras_routes import (
    ErrorValidacionCompra,
    _decimal,
    _validar_lineas,
)
from utils.tiempo import ahora_lima


class ComprasValidacionTest(unittest.TestCase):
    def test_linea_y_totales(self):
        lineas = _validar_lineas([
            {
                "producto_id": 1,
                "presentacion_id": 1,
                "cantidad": 3,
                "costo_unitario": "1.2345",
            }
        ])
        self.assertEqual(lineas[0]["subtotal_linea"], Decimal("3.70"))
        self.assertEqual(_decimal("10.25", "igv_monto", 2), Decimal("10.25"))

    def test_rechaza_decimales_excesivos_y_lineas_repetidas(self):
        with self.assertRaises(ErrorValidacionCompra):
            _decimal("1.23456", "costo_unitario", 4)
        with self.assertRaises(ErrorValidacionCompra):
            _validar_lineas([
                {"producto_id": 1, "presentacion_id": 1, "cantidad": 1, "costo_unitario": 1},
                {"producto_id": 1, "presentacion_id": 1, "cantidad": 1, "costo_unitario": 1},
            ])


@unittest.skipUnless(
    os.getenv("RUN_COMPRAS_HTTP") == "1"
    and os.getenv("ALLOW_COMPRAS_TEST_DB") == "1",
    "Pruebas HTTP requieren RUN_COMPRAS_HTTP=1 y ALLOW_COMPRAS_TEST_DB=1",
)
class ComprasCrudHttpTest(unittest.TestCase):
    DB_NAME = "albeyro_test"
    USER_PASSWORD = "Temp#Compras2026!"
    MANAGER_USER = "TEST-COMPRA-GERENTE"
    SECRETARY_USER = "TEST-COMPRA-SECRETARIA"
    VENDOR_USER = "TEST-COMPRA-VENDEDOR"
    PROVIDER_RUC = "20601030013"

    @classmethod
    def setUpClass(cls):
        if os.getenv("DB_NAME") != cls.DB_NAME:
            raise unittest.SkipTest("La prueba HTTP solo puede usar DB_NAME=albeyro_test")
        from app import app
        from config import Config
        from database import get_connection
        from utils.auth_utils import hash_password

        cls.app = app
        cls.client = app.test_client()
        cls.get_connection = get_connection
        cls._cleanup_fixture()
        conexion = get_connection()
        try:
            with conexion.cursor() as cursor:
                for username, role in (
                    (cls.MANAGER_USER, "GERENTE"),
                    (cls.SECRETARY_USER, "SECRETARIA"),
                    (cls.VENDOR_USER, "VENDEDOR"),
                ):
                    cursor.execute(
                        """
                        INSERT INTO usuarios
                            (nombre, usuario, password_hash, rol, activo, primer_login)
                        VALUES (%s, %s, %s, %s, TRUE, FALSE)
                        """,
                        (username, username, hash_password(cls.USER_PASSWORD), role),
                    )
                cursor.execute(
                    """
                    INSERT INTO proveedores
                        (ruc, razon_social, plazo_credito_dias, dias_entrega, creado_por)
                    VALUES (%s, %s, 15, 6,
                            (SELECT id FROM usuarios WHERE usuario = %s))
                    RETURNING id
                    """,
                    (cls.PROVIDER_RUC, "TEST-COMPRA-PROVEEDOR", cls.MANAGER_USER),
                )
                cls.provider_id = cursor.fetchone()[0]
                cursor.execute(
                    """
                    SELECT p.id, pp.presentacion_id, pp.equivalencia
                      FROM productos AS p
                      INNER JOIN producto_presentaciones AS pp ON pp.producto_id = p.id
                     WHERE p.activo AND pp.activo
                     ORDER BY p.id, pp.presentacion_id
                     LIMIT 1
                    """
                )
                fila_producto = cursor.fetchone()
                if fila_producto is None:
                    raise unittest.SkipTest("La copia no tiene producto/presentación activa")
                cls.producto_id, cls.presentacion_id, cls.equivalencia = fila_producto
            conexion.commit()
        finally:
            conexion.close()

        cls.manager_token = cls._login(cls.MANAGER_USER)
        cls.secretary_token = cls._login(cls.SECRETARY_USER)
        cls.vendor_token = cls._login(cls.VENDOR_USER)

    @classmethod
    def _login(cls, username):
        respuesta = cls.client.post(
            "/api/auth/login",
            json={"usuario": username, "password": cls.USER_PASSWORD},
        )
        if respuesta.status_code != 200:
            raise unittest.SkipTest(f"No se pudo iniciar sesión con {username}")
        return respuesta.get_json()["token"]

    @classmethod
    def _headers(cls, token):
        return {"Authorization": f"Bearer {token}"}

    @classmethod
    def _cleanup_fixture(cls):
        from database import get_connection
        conexion = get_connection()
        try:
            with conexion.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM pagos_proveedores WHERE cuenta_id IN ("
                    "SELECT id FROM cuentas_por_pagar WHERE compra_id IN ("
                    "SELECT id FROM compras WHERE proveedor_id IN ("
                    "SELECT id FROM proveedores WHERE ruc = %s)))",
                    (cls.PROVIDER_RUC,),
                )
                cursor.execute(
                    "DELETE FROM cuentas_por_pagar WHERE compra_id IN ("
                    "SELECT id FROM compras WHERE proveedor_id IN ("
                    "SELECT id FROM proveedores WHERE ruc = %s))",
                    (cls.PROVIDER_RUC,),
                )
                cursor.execute(
                    "DELETE FROM pagos_proveedores WHERE cuenta_id IN ("
                    "SELECT id FROM cuentas_por_pagar WHERE compra_id IN ("
                    "SELECT id FROM compras WHERE proveedor_id IN ("
                    "SELECT id FROM proveedores WHERE ruc = %s)))",
                    (cls.PROVIDER_RUC,),
                )
                cursor.execute(
                    "DELETE FROM cuentas_por_pagar WHERE compra_id IN ("
                    "SELECT id FROM compras WHERE proveedor_id IN ("
                    "SELECT id FROM proveedores WHERE ruc = %s))",
                    (cls.PROVIDER_RUC,),
                )
                cursor.execute(
                    """
                    DELETE FROM movimientos_stock
                     WHERE lote_id IN (
                         SELECT l.id
                           FROM lotes AS l
                           INNER JOIN ingreso_detalles AS d ON d.id = l.ingreso_detalle_id
                           INNER JOIN ingresos_mercaderia AS i ON i.id = d.ingreso_id
                          WHERE i.documento_ref LIKE 'TEST-COMPRA-%'
                     )
                    """
                )
                cursor.execute(
                    """
                    DELETE FROM lotes
                     WHERE ingreso_detalle_id IN (
                         SELECT d.id
                           FROM ingreso_detalles AS d
                           INNER JOIN ingresos_mercaderia AS i ON i.id = d.ingreso_id
                          WHERE i.documento_ref LIKE 'TEST-COMPRA-%'
                     )
                    """
                )
                cursor.execute(
                    "DELETE FROM compras WHERE proveedor_id IN (SELECT id FROM proveedores WHERE ruc = %s)",
                    (cls.PROVIDER_RUC,),
                )
                cursor.execute(
                    "DELETE FROM ingresos_mercaderia WHERE documento_ref LIKE 'TEST-COMPRA-%'"
                )
                cursor.execute("DELETE FROM proveedores WHERE ruc = %s", (cls.PROVIDER_RUC,))
                cursor.execute(
                    "DELETE FROM usuarios WHERE usuario IN (%s,%s,%s)",
                    (cls.MANAGER_USER, cls.SECRETARY_USER, cls.VENDOR_USER),
                )
            conexion.commit()
        finally:
            conexion.close()

    @classmethod
    def tearDownClass(cls):
        cls._cleanup_fixture()

    def _body(self, numero, condicion="CONTADO", plazo=0, cantidad=2, costo="3.50"):
        return {
            "proveedor_id": self.provider_id,
            "tipo_documento": "FACTURA",
            "serie": "TEST-COMPRA",
            "numero": numero,
            "fecha_documento": "2026-11-12",
            "condicion_pago": condicion,
            "plazo_credito_dias": plazo,
            "igv_monto": "1.26",
            "observaciones": "TEST-COMPRA",
            "detalles": [{
                "producto_id": self.producto_id,
                "presentacion_id": self.presentacion_id,
                "cantidad": cantidad,
                "costo_unitario": costo,
            }],
        }

    def test_crud_recepcion_cancelacion_y_permisos(self):
        manager = self._headers(self.manager_token)
        secretary = self._headers(self.secretary_token)
        vendor = self._headers(self.vendor_token)

        self.assertEqual(self.client.get("/api/compras").status_code, 401)
        self.assertEqual(self.client.post("/api/compras", json=self._body("000001"), headers=vendor).status_code, 403)

        contado = self.client.post("/api/compras", json=self._body("000001"), headers=secretary)
        self.assertEqual(contado.status_code, 201)
        contado_id = contado.get_json()["id"]

        duplicado = self.client.post("/api/compras", json=self._body("000001"), headers=secretary)
        self.assertEqual(duplicado.status_code, 409)

        credito = self.client.post(
            "/api/compras", json=self._body("000002", "CREDITO", 15), headers=secretary
        )
        self.assertEqual(credito.status_code, 201)
        credito_id = credito.get_json()["id"]

        editado = self.client.put(
            f"/api/compras/{credito_id}",
            json={"observaciones": "TEST-COMPRA EDITADA"},
            headers=secretary,
        )
        self.assertEqual(editado.status_code, 200, editado.get_json())

        detalle = self.client.get(f"/api/compras/{credito_id}", headers=secretary)
        self.assertEqual(detalle.status_code, 200)
        detalle_json = detalle.get_json()
        detalle_id = detalle_json["detalles"][0]["id"]
        fecha_vencimiento = (ahora_lima().date() + timedelta(days=30)).isoformat()

        antes = self._stock_base()
        recibida = self.client.post(
            f"/api/compras/{credito_id}/recibir",
            json={"lineas": [{
                "compra_detalle_id": detalle_id,
                "fecha_vencimiento": fecha_vencimiento,
                "codigo_lote": "TEST-COMPRA-LOTE",
            }]},
            headers=secretary,
        )
        self.assertEqual(recibida.status_code, 200)
        self.assertEqual(self._stock_base() - antes, 2 * self.equivalencia)

        recibida_dos_veces = self.client.post(
            f"/api/compras/{credito_id}/recibir", json={}, headers=secretary
        )
        self.assertEqual(recibida_dos_veces.status_code, 409)
        detalle_recibido = self.client.get(f"/api/compras/{credito_id}", headers=manager).get_json()
        self.assertEqual(detalle_recibido["estado"], "RECIBIDA")
        self.assertEqual(
            detalle_recibido["fecha_vencimiento_pago"],
            (ahora_lima().date() + timedelta(days=15)).isoformat(),
        )
        cuenta = detalle_recibido["cuenta_por_pagar"]
        self.assertIsNotNone(cuenta)
        pago_cuenta = self.client.post(
            f"/api/cuentas-por-pagar/{cuenta['id']}/pagos",
            json={"monto": cuenta["saldo"], "metodo_pago": "EFECTIVO"},
            headers=manager,
        )
        self.assertEqual(pago_cuenta.status_code, 201, pago_cuenta.get_json())
        pendiente = self.client.post(
            "/api/compras", json=self._body("000003"), headers=secretary
        )
        self.assertEqual(pendiente.status_code, 201)
        pendiente_id = pendiente.get_json()["id"]
        no_motivo = self.client.post(
            f"/api/compras/{pendiente_id}/cancelar", json={}, headers=manager
        )
        self.assertEqual(no_motivo.status_code, 400)
        secretaria_cancel = self.client.post(
            f"/api/compras/{pendiente_id}/cancelar",
            json={"motivo": "TEST"},
            headers=secretary,
        )
        self.assertEqual(secretaria_cancel.status_code, 403)
        cancelada = self.client.post(
            f"/api/compras/{pendiente_id}/cancelar",
            json={"motivo": "TEST-COMPRA-CANCELADA"},
            headers=manager,
        )
        self.assertEqual(cancelada.status_code, 200)
        cancelada_contado = self.client.post(
            f"/api/compras/{contado_id}/cancelar",
            json={"motivo": "TEST-COMPRA-CANCELADA"},
            headers=manager,
        )
        self.assertEqual(cancelada_contado.status_code, 200)

        desactivar = self.client.delete(f"/api/proveedores/{self.provider_id}", headers=manager)
        self.assertEqual(desactivar.status_code, 200)
        inactivo = self.client.post(
            "/api/compras", json=self._body("000004"), headers=secretary
        )
        self.assertEqual(inactivo.status_code, 409)
        reactivar = self.client.post(
            f"/api/proveedores/{self.provider_id}/reactivar", headers=manager
        )
        self.assertEqual(reactivar.status_code, 200)

        ingreso = self.client.post(
            "/api/ingresos",
            json={
                "proveedor": "TEST-COMPRA-INGRESO",
                "documento_ref": "TEST-COMPRA-INGRESO",
                "lineas": [{
                    "producto_id": self.producto_id,
                    "presentacion_id": self.presentacion_id,
                    "cantidad": 1,
                    "fecha_vencimiento": (
                        ahora_lima().date() + timedelta(days=30)
                    ).isoformat(),
                    "codigo_lote": "TEST-COMPRA-INGRESO-LOTE",
                }],
            },
            headers=manager,
        )
        self.assertEqual(ingreso.status_code, 201, ingreso.get_json())

        lista = self.client.get(
            "/api/compras?estado=TODOS&pagina=1&limite=20",
            headers=manager,
        )
        self.assertEqual(lista.status_code, 200)
        self.assertIn("X-Total-Resultados", lista.headers)
        self.assertTrue(any(item["id"] == contado_id for item in lista.get_json()))

    def test_recepcion_falla_y_hace_rollback(self):
        secretary = self._headers(self.secretary_token)
        alta = self.client.post(
            "/api/compras", json=self._body("000005"), headers=secretary
        )
        self.assertEqual(alta.status_code, 201)
        compra_id = alta.get_json()["id"]
        fallo = self.client.post(
            f"/api/compras/{compra_id}/recibir", json={}, headers=secretary
        )
        self.assertEqual(fallo.status_code, 400)
        detalle = self.client.get(f"/api/compras/{compra_id}", headers=secretary).get_json()
        self.assertEqual(detalle["estado"], "PENDIENTE_RECEPCION")
        self.assertIsNone(detalle["ingreso_id"])

    def _stock_base(self):
        conexion = type(self).get_connection()
        try:
            with conexion.cursor() as cursor:
                cursor.execute(
                    "SELECT COALESCE(SUM(cantidad_actual), 0) FROM lotes WHERE producto_id = %s",
                    (self.producto_id,),
                )
                return cursor.fetchone()[0]
        finally:
            conexion.close()


if __name__ == "__main__":
    unittest.main()
