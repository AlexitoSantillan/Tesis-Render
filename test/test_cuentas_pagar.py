"""Pruebas de cuentas por pagar. La parte HTTP solo corre en albeyro_test."""

import os
from io import BytesIO
from pathlib import Path
import unittest
from datetime import timedelta
from decimal import Decimal

from routes.cuentas_pagar_routes import DIAS_ALERTA_PAGO_PROVEEDOR, _dinero
from utils.tiempo import ahora_lima


class CuentasPorPagarValidacionTest(unittest.TestCase):
    def test_montos(self):
        self.assertEqual(_dinero("10.5"), Decimal("10.50"))
        with self.assertRaises(Exception):
            _dinero("1.234")
        with self.assertRaises(Exception):
            _dinero("0")


@unittest.skipUnless(
    os.getenv("RUN_CXP_HTTP") == "1"
    and os.getenv("ALLOW_CXP_TEST_DB") == "1",
    "Pruebas HTTP requieren RUN_CXP_HTTP=1 y ALLOW_CXP_TEST_DB=1",
)
class CuentasPorPagarHttpTest(unittest.TestCase):
    DB_NAME = "albeyro_test"
    PASSWORD = "Temp#Cuentas2026!"
    MANAGER = "TEST-CXP-GERENTE"
    SECRETARY = "TEST-CXP-SECRETARIA"
    VENDOR = "TEST-CXP-VENDEDOR"
    RUC = "20601030013"

    @classmethod
    def setUpClass(cls):
        if os.getenv("DB_NAME") != cls.DB_NAME:
            raise unittest.SkipTest("Solo se permite DB_NAME=albeyro_test")
        from app import app
        from database import get_connection
        from utils.auth_utils import hash_password

        cls.app = app
        cls.client = app.test_client()
        cls.get_connection = get_connection
        cls._cleanup()
        conexion = get_connection()
        try:
            with conexion.cursor() as cursor:
                for nombre, rol in (
                    (cls.MANAGER, "GERENTE"),
                    (cls.SECRETARY, "SECRETARIA"),
                    (cls.VENDOR, "VENDEDOR"),
                ):
                    cursor.execute(
                        """
                        INSERT INTO usuarios
                            (nombre, usuario, password_hash, rol, activo, primer_login)
                        VALUES (%s, %s, %s, %s, TRUE, FALSE)
                        """,
                        (nombre, nombre, hash_password(cls.PASSWORD), rol),
                    )
                cursor.execute(
                    """
                    INSERT INTO proveedores
                        (ruc, razon_social, plazo_credito_dias, dias_entrega, creado_por)
                    VALUES (%s, %s, 15, 6,
                            (SELECT id FROM usuarios WHERE usuario = %s))
                    RETURNING id
                    """,
                    (cls.RUC, "TEST-CXP-PROVEEDOR", cls.MANAGER),
                )
                cls.provider_id = cursor.fetchone()[0]
                cursor.execute(
                    """
                    SELECT p.id, pp.presentacion_id, pp.equivalencia
                      FROM productos p
                      JOIN producto_presentaciones pp ON pp.producto_id = p.id
                                                     AND pp.activo
                     WHERE p.activo
                     ORDER BY p.id, pp.presentacion_id
                     LIMIT 1
                    """
                )
                producto = cursor.fetchone()
                if producto is None:
                    raise unittest.SkipTest("No hay producto/presentacion activa")
                cls.producto_id, cls.presentacion_id, cls.equivalencia = producto
            conexion.commit()
        finally:
            conexion.close()
        cls.manager = cls._login(cls.MANAGER)
        cls.secretary = cls._login(cls.SECRETARY)
        cls.vendor = cls._login(cls.VENDOR)

    @classmethod
    def _login(cls, usuario):
        respuesta = cls.client.post(
            "/api/auth/login", json={"usuario": usuario, "password": cls.PASSWORD}
        )
        if respuesta.status_code != 200:
            raise unittest.SkipTest(f"No se pudo iniciar sesion con {usuario}")
        return respuesta.get_json()["token"]

    @classmethod
    def _headers(cls, token):
        return {"Authorization": f"Bearer {token}"}

    @classmethod
    def _cleanup(cls):
        from database import get_connection

        archivos = []
        conexion = get_connection()
        try:
            with conexion.cursor() as cursor:
                cursor.execute(
                    "SELECT pp.referencia_comprobante FROM pagos_proveedores pp "
                    "JOIN cuentas_por_pagar cxp ON cxp.id = pp.cuenta_id "
                    "WHERE cxp.proveedor_id IN (SELECT id FROM proveedores WHERE ruc = %s) "
                    "AND pp.referencia_comprobante IS NOT NULL",
                    (cls.RUC,),
                )
                archivos = [fila[0] for fila in cursor.fetchall()]
                cursor.execute(
                    "DELETE FROM pagos_proveedores WHERE cuenta_id IN "
                    "(SELECT id FROM cuentas_por_pagar WHERE proveedor_id IN "
                    "(SELECT id FROM proveedores WHERE ruc = %s))",
                    (cls.RUC,),
                )
                cursor.execute(
                    "DELETE FROM cuentas_por_pagar WHERE proveedor_id IN "
                    "(SELECT id FROM proveedores WHERE ruc = %s)",
                    (cls.RUC,),
                )
                cursor.execute(
                    "DELETE FROM movimientos_stock WHERE lote_id IN ("
                    "SELECT l.id FROM lotes l JOIN ingreso_detalles d ON d.id=l.ingreso_detalle_id "
                    "JOIN ingresos_mercaderia i ON i.id=d.ingreso_id "
                    "WHERE i.documento_ref LIKE 'TEST-CXP-%')",
                )
                cursor.execute(
                    "DELETE FROM lotes WHERE ingreso_detalle_id IN ("
                    "SELECT d.id FROM ingreso_detalles d JOIN ingresos_mercaderia i ON i.id=d.ingreso_id "
                    "WHERE i.documento_ref LIKE 'TEST-CXP-%')",
                )
                cursor.execute(
                    "DELETE FROM compras WHERE proveedor_id IN "
                    "(SELECT id FROM proveedores WHERE ruc = %s)",
                    (cls.RUC,),
                )
                cursor.execute(
                    "DELETE FROM ingresos_mercaderia WHERE documento_ref LIKE 'TEST-CXP-%'"
                )
                cursor.execute("DELETE FROM proveedores WHERE ruc = %s", (cls.RUC,))
                cursor.execute(
                    "DELETE FROM usuarios WHERE usuario IN (%s,%s,%s)",
                    (cls.MANAGER, cls.SECRETARY, cls.VENDOR),
                )
            conexion.commit()
        finally:
            conexion.close()
        base = (Path(__file__).resolve().parents[1] / "uploads" / "comprobantes").resolve()
        for texto in archivos:
            candidato = (Path(__file__).resolve().parents[1] / texto).resolve()
            if candidato.is_relative_to(base) and candidato.exists():
                candidato.unlink()

    @classmethod
    def tearDownClass(cls):
        cls._cleanup()

    def _compra(self, numero, condicion="CREDITO", plazo=15, costo="10.00"):
        return {
            "proveedor_id": self.provider_id,
            "tipo_documento": "FACTURA",
            "serie": "TEST-CXP",
            "numero": numero,
            "fecha_documento": "2026-11-12",
            "condicion_pago": condicion,
            "plazo_credito_dias": plazo,
            "igv_monto": "0",
            "observaciones": "TEST-CXP",
            "detalles": [{
                "producto_id": self.producto_id,
                "presentacion_id": self.presentacion_id,
                "cantidad": 2,
                "costo_unitario": costo,
            }],
        }

    def _crear_recibir(self, numero, condicion="CREDITO", plazo=15, costo="10.00"):
        alta = self.client.post(
            "/api/compras", json=self._compra(numero, condicion, plazo, costo),
            headers=self._headers(self.secretary),
        )
        self.assertEqual(alta.status_code, 201, alta.get_json())
        compra_id = alta.get_json()["id"]
        detalle = self.client.get(
            f"/api/compras/{compra_id}", headers=self._headers(self.secretary)
        ).get_json()
        recibir = self.client.post(
            f"/api/compras/{compra_id}/recibir",
            json={"lineas": [{
                "compra_detalle_id": detalle["detalles"][0]["id"],
                "fecha_vencimiento": (ahora_lima().date() + timedelta(days=30)).isoformat(),
                "codigo_lote": f"TEST-CXP-{numero}",
            }]},
            headers=self._headers(self.secretary),
        )
        self.assertEqual(recibir.status_code, 200, recibir.get_json())
        detalle_recibido = self.client.get(
            f"/api/compras/{compra_id}", headers=self._headers(self.manager)
        ).get_json()
        detalle_secretaria = self.client.get(
            f"/api/compras/{compra_id}", headers=self._headers(self.secretary)
        ).get_json()
        self.assertNotIn("cuenta_por_pagar", detalle_secretaria)
        return compra_id, detalle_recibido["cuenta_por_pagar"]

    def test_permisos_y_flujo_pago(self):
        self.assertEqual(self.client.get("/api/cuentas-por-pagar").status_code, 401)
        self.assertEqual(
            self.client.get("/api/cuentas-por-pagar", headers=self._headers(self.vendor)).status_code,
            403,
        )
        compra_id, cuenta = self._crear_recibir("000001")
        self.assertIsNotNone(cuenta)
        cuenta_id = cuenta["id"]
        self.assertEqual(cuenta["saldo"], 20.0)

        pago = self.client.post(
            f"/api/cuentas-por-pagar/{cuenta_id}/pagos",
            json={"monto": 5, "metodo_pago": "EFECTIVO"},
            headers=self._headers(self.manager),
        )
        self.assertEqual(pago.status_code, 201, pago.get_json())
        pago_id = pago.get_json()["pago_id"]
        detalle = self.client.get(
            f"/api/cuentas-por-pagar/{cuenta_id}", headers=self._headers(self.manager)
        ).get_json()
        self.assertEqual(detalle["saldo"], 15.0)

        sin_ref = self.client.post(
            f"/api/cuentas-por-pagar/{cuenta_id}/pagos",
            json={"monto": 1, "metodo_pago": "YAPE"},
            headers=self._headers(self.manager),
        )
        self.assertEqual(sin_ref.status_code, 400)
        mayor = self.client.post(
            f"/api/cuentas-por-pagar/{cuenta_id}/pagos",
            json={"monto": 99, "metodo_pago": "EFECTIVO"},
            headers=self._headers(self.manager),
        )
        self.assertEqual(mayor.status_code, 409)

        total = self.client.post(
            f"/api/cuentas-por-pagar/{cuenta_id}/pagos",
            data={
                "monto": "15",
                "metodo_pago": "YAPE",
                "comprobante": (BytesIO(b"\xff\xd8\xff\xe0"), "test.jpg"),
            },
            content_type="multipart/form-data",
            buffered=True,
            headers=self._headers(self.manager),
        )
        self.assertEqual(total.status_code, 201, total.get_json())
        pago_con_comprobante_id = total.get_json()["pago_id"]
        comprobante = self.client.get(
            f"/api/pagos-proveedores/{pago_con_comprobante_id}/comprobante",
            headers=self._headers(self.manager),
        )
        self.assertEqual(comprobante.status_code, 200)
        self.assertTrue(comprobante.content_type.startswith("image/"))
        self.assertEqual(
            self.client.get(
                f"/api/pagos-proveedores/{pago_con_comprobante_id}/comprobante",
                headers=self._headers(self.secretary),
            ).status_code,
            403,
        )
        proveedor_gerente = self.client.get(
            f"/api/proveedores/{self.provider_id}", headers=self._headers(self.manager)
        ).get_json()
        proveedor_secretaria = self.client.get(
            f"/api/proveedores/{self.provider_id}", headers=self._headers(self.secretary)
        ).get_json()
        self.assertIn("saldo_pendiente", proveedor_gerente)
        self.assertNotIn("saldo_pendiente", proveedor_secretaria)
        detalle = self.client.get(
            f"/api/cuentas-por-pagar/{cuenta_id}", headers=self._headers(self.manager)
        ).get_json()
        self.assertEqual(detalle["estado"], "PAGADA")
        otra = self.client.post(
            f"/api/cuentas-por-pagar/{cuenta_id}/pagos",
            json={"monto": 1, "metodo_pago": "EFECTIVO"},
            headers=self._headers(self.manager),
        )
        self.assertEqual(otra.status_code, 409)

        anul = self.client.post(
            f"/api/pagos-proveedores/{pago_id}/anular",
            json={"motivo": "TEST-CXP-ANULACION"},
            headers=self._headers(self.manager),
        )
        self.assertEqual(anul.status_code, 200, anul.get_json())
        detalle = self.client.get(
            f"/api/cuentas-por-pagar/{cuenta_id}", headers=self._headers(self.manager)
        ).get_json()
        self.assertEqual(detalle["estado"], "PENDIENTE")
        self.assertEqual(detalle["saldo"], 5.0)
        segunda = self.client.post(
            f"/api/pagos-proveedores/{pago_id}/anular",
            json={"motivo": "TEST-CXP-OTRA"}, headers=self._headers(self.manager)
        )
        self.assertEqual(segunda.status_code, 409)
        self.assertGreaterEqual(DIAS_ALERTA_PAGO_PROVEEDOR, 1)

    def test_listado_resumen_alerta_y_compra_contado(self):
        _, cuenta = self._crear_recibir("000002")
        cuenta_id = cuenta["id"]
        conexion = type(self).get_connection()
        try:
            with conexion.cursor() as cursor:
                cursor.execute(
                    "UPDATE cuentas_por_pagar SET fecha_vencimiento = %s WHERE id = %s",
                    (ahora_lima().date() + timedelta(days=2), cuenta_id),
                )
            conexion.commit()
        finally:
            conexion.close()
        lista = self.client.get(
            "/api/cuentas-por-pagar?estado=por_vencer", headers=self._headers(self.manager)
        )
        self.assertEqual(lista.status_code, 200, lista.get_json())
        self.assertTrue(any(item["id"] == cuenta_id for item in lista.get_json()))
        resumen = self.client.get(
            "/api/cuentas-por-pagar/resumen", headers=self._headers(self.manager)
        )
        self.assertEqual(resumen.status_code, 200)
        self.assertGreaterEqual(resumen.get_json()["cuentas_por_vencer"], 1)
        panel = self.client.get(
            "/api/dashboard/resumen?mes=2026-11", headers=self._headers(self.manager)
        )
        self.assertEqual(panel.status_code, 200)
        self.assertIn("pagos_proveedores", panel.get_json().get("alertas", {}))
        bloqueado = self.client.delete(
            f"/api/proveedores/{self.provider_id}", headers=self._headers(self.manager)
        )
        self.assertEqual(bloqueado.status_code, 409, bloqueado.get_json())
        pago_final = self.client.post(
            f"/api/cuentas-por-pagar/{cuenta_id}/pagos",
            json={"monto": cuenta["saldo"], "metodo_pago": "EFECTIVO"},
            headers=self._headers(self.manager),
        )
        self.assertEqual(pago_final.status_code, 201, pago_final.get_json())

        contado, cuenta_contado = self._crear_recibir("000003", "CONTADO", 0)
        self.assertIsNone(cuenta_contado)
        detalle = self.client.get(
            f"/api/compras/{contado}", headers=self._headers(self.manager)
        ).get_json()
        self.assertIsNone(detalle["cuenta_por_pagar"])

    def test_credito_total_cero_y_rollback(self):
        cero = self.client.post(
            "/api/compras", json=self._compra("000004", "CREDITO", 10, "0"),
            headers=self._headers(self.secretary),
        )
        self.assertEqual(cero.status_code, 201, cero.get_json())
        compra_id = cero.get_json()["id"]
        detalle = self.client.get(
            f"/api/compras/{compra_id}", headers=self._headers(self.secretary)
        ).get_json()
        recibir_cero = self.client.post(
            f"/api/compras/{compra_id}/recibir",
            json={"lineas": [{
                "compra_detalle_id": detalle["detalles"][0]["id"],
                "fecha_vencimiento": (ahora_lima().date() + timedelta(days=30)).isoformat(),
                "codigo_lote": "TEST-CXP-CERO",
            }]},
            headers=self._headers(self.secretary),
        )
        self.assertEqual(recibir_cero.status_code, 200, recibir_cero.get_json())
        detalle_cero = self.client.get(
            f"/api/compras/{compra_id}", headers=self._headers(self.manager)
        ).get_json()
        self.assertIsNone(detalle_cero["cuenta_por_pagar"])

        alta_fallo = self.client.post(
            "/api/compras", json=self._compra("000005", "CREDITO", 10, "5"),
            headers=self._headers(self.secretary),
        )
        self.assertEqual(alta_fallo.status_code, 201, alta_fallo.get_json())
        fallo_id = alta_fallo.get_json()["id"]
        fallo = self.client.post(
            f"/api/compras/{fallo_id}/recibir", json={}, headers=self._headers(self.secretary)
        )
        self.assertEqual(fallo.status_code, 400)
        despues = self.client.get(
            f"/api/compras/{fallo_id}", headers=self._headers(self.secretary)
        ).get_json()
        self.assertEqual(despues["estado"], "PENDIENTE_RECEPCION")
        self.assertIsNone(despues["ingreso_id"])

    def test_regresiones_de_objetos_existentes(self):
        conexion = type(self).get_connection()
        try:
            with conexion.cursor() as cursor:
                cursor.execute(
                    "SELECT to_regclass('public.v_productos_stock'), "
                    "to_regprocedure('public.fn_confirmar_pedido(integer)') IS NOT NULL "
                    "OR EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'fn_confirmar_pedido')"
                )
                vista, funcion = cursor.fetchone()
            self.assertIsNotNone(vista)
            self.assertIsNotNone(funcion)
        finally:
            conexion.close()


if __name__ == "__main__":
    unittest.main()
