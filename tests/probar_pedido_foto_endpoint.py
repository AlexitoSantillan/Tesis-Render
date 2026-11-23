"""Pruebas del endpoint OCR con BD y Claude simulados; no usan red ni BD."""

import io
import unittest
from unittest.mock import patch

from flask import request
from PIL import Image

from routes.pedido_foto_routes import analizar_pedido_foto
from services.llm_proveedor import ProveedorOcupado


def jpeg_valido():
    imagen = Image.new("RGB", (600, 400), (240, 240, 240))
    salida = io.BytesIO()
    imagen.save(salida, format="JPEG")
    return salida.getvalue()


CATALOGO_FILAS = [
    (1, 1, "Mega Wafer Vainilla", "Caja", "00012", 1, 20),
    (2, 1, "Wafer Individual Vainilla", "Caja", "00013", 1, 0),
    (3, 1, "Black Out Menta", "Caja", "00001", 1, 10),
]


def resultado_base():
    return {
        "ok": True,
        "cliente_texto": "Bodega Demo",
        "lineas": [{
            "texto_original": "2 Mega Wafer",
            "producto_id": 1,
            "presentacion_id": 1,
            "cantidad": 2,
            "confianza": "alta",
            "banderas": [],
            "candidatos": [],
        }],
        "descartadas": [],
        "observaciones": None,
        "tokens_entrada": 100,
        "tokens_salida": 50,
        "modelo": "modelo-falso",
    }


class CursorFalso:
    def __init__(self, usos=0, filas=None):
        self.usos = usos
        self.filas = filas if filas is not None else list(CATALOGO_FILAS)
        self.queries = []
        self.insertados = 0
        self._ultimo = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, consulta, parametros=None):
        self.queries.append((consulta, parametros))
        if "SELECT COUNT(*) FROM pedido_foto_usos" in consulta:
            self._ultimo = (self.usos,)
        elif consulta.lstrip().startswith("SELECT pg_advisory_xact_lock"):
            self._ultimo = None
        elif "FROM producto_presentaciones" in consulta:
            self._ultimo = None
        elif consulta.lstrip().startswith("INSERT INTO pedido_foto_usos"):
            self.insertados += 1

    def fetchone(self):
        return self._ultimo

    def fetchall(self):
        return self.filas


class ConexionFalsa:
    def __init__(self, cursor):
        self.cursor_falso = cursor
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def cursor(self):
        return self.cursor_falso

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


class ProveedorFalso:
    def __init__(self, resultado=None, error=None):
        self.resultado = resultado
        self.error = error
        self.llamadas = 0

    def analizar_nota_pedido(self, *_):
        self.llamadas += 1
        if self.error:
            raise self.error
        return self.resultado


class PedidoFotoEndpointTest(unittest.TestCase):
    @staticmethod
    def respuesta_http(resultado):
        if isinstance(resultado, tuple):
            respuesta, estado = resultado
            respuesta.status_code = estado
            return respuesta
        return resultado

    def llamar(self, resultado=None, usos=0, archivo=None, proveedor_error=None, rol="VENDEDOR"):
        cursor = CursorFalso(usos=usos)
        conexion = ConexionFalsa(cursor)
        proveedor = ProveedorFalso(resultado=resultado, error=proveedor_error)
        archivo = archivo if archivo is not None else jpeg_valido()
        ruta = "/api/pedidos/foto/analizar"
        with patch("routes.pedido_foto_routes.get_connection", return_value=conexion), \
             patch("routes.pedido_foto_routes.crear_proveedor", return_value=proveedor):
            with __import__("flask").Flask(__name__).test_request_context(
                ruta,
                method="POST",
                data={"foto": (io.BytesIO(archivo), "nota.jpg")},
                content_type="multipart/form-data",
            ):
                request.usuario_actual = {"usuario_id": 7, "rol": rol}
                respuesta = self.respuesta_http(analizar_pedido_foto.__wrapped__.__wrapped__())
        return respuesta, conexion, cursor, proveedor

    def test_nota_normal_y_stock_sin_bloqueo(self):
        respuesta, conexion, cursor, proveedor = self.llamar(resultado_base())
        self.assertEqual(respuesta.status_code, 200)
        datos = respuesta.get_json()
        self.assertEqual(datos["lineas"][0]["stock_disponible"], 20)
        self.assertFalse(datos["lineas"][0]["sin_stock"])
        self.assertEqual(datos["fotos_restantes_hoy"], 4)
        self.assertNotIn("tokens_entrada", datos)
        self.assertNotIn("modelo", datos)
        self.assertEqual(cursor.insertados, 1)
        self.assertEqual(conexion.commits, 1)
        self.assertEqual(proveedor.llamadas, 1)

    def test_ambiguo_y_tachado(self):
        resultado = resultado_base()
        resultado["lineas"] = [{
            "texto_original": "wafer vainilla",
            "producto_id": None,
            "presentacion_id": None,
            "cantidad": 1,
            "confianza": "media",
            "banderas": ["producto_ambiguo"],
            "candidatos": [1, 2],
        }]
        resultado["descartadas"] = [{
            "texto_original": "black out tachado",
            "producto_id": 3,
            "presentacion_id": 1,
            "cantidad": 1,
            "confianza": "baja",
            "banderas": ["tachado"],
            "candidatos": [],
        }]
        respuesta, *_ = self.llamar(resultado)
        datos = respuesta.get_json()
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(datos["lineas"][0]["candidatos"], [1, 2])
        self.assertEqual(datos["descartadas"][0]["banderas"], ["tachado"])

    def test_id_inventado_va_a_no_reconocidos(self):
        resultado = resultado_base()
        resultado["lineas"][0]["producto_id"] = 9999
        respuesta, conexion, cursor, _ = self.llamar(resultado)
        datos = respuesta.get_json()
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(datos["lineas"], [])
        self.assertEqual(datos["no_reconocidos"][0]["texto_original"], "2 Mega Wafer")
        self.assertEqual(cursor.insertados, 1)
        self.assertEqual(conexion.commits, 1)

        resultado = resultado_base()
        resultado["lineas"][0]["producto_id"] = None
        resultado["lineas"][0]["presentacion_id"] = None
        resultado["lineas"][0]["banderas"] = ["producto_ambiguo"]
        resultado["lineas"][0]["candidatos"] = [9999]
        respuesta, *_ = self.llamar(resultado)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(len(respuesta.get_json()["no_reconocidos"]), 1)

    def test_limite_no_llama_a_claude(self):
        respuesta, conexion, cursor, proveedor = self.llamar(resultado_base(), usos=5)
        self.assertEqual(respuesta.status_code, 429)
        self.assertIn("límite de 5 fotos", respuesta.get_json()["mensaje"])
        self.assertEqual(proveedor.llamadas, 0)
        self.assertEqual(cursor.insertados, 0)
        self.assertEqual(conexion.rollbacks, 1)

    def test_imagen_invalida_y_grande_no_llaman(self):
        respuesta, _, _, proveedor = self.llamar(resultado_base(), archivo=b"texto")
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(proveedor.llamadas, 0)
        respuesta, _, _, proveedor = self.llamar(resultado_base(), archivo=b"x" * (5 * 1024 * 1024 + 1))
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(proveedor.llamadas, 0)

    def test_falla_claude_no_descuenta(self):
        respuesta, conexion, cursor, proveedor = self.llamar(
            proveedor_error=ProveedorOcupado(529),
        )
        self.assertEqual(respuesta.status_code, 503)
        self.assertEqual(proveedor.llamadas, 1)
        self.assertEqual(cursor.insertados, 0)
        self.assertEqual(conexion.rollbacks, 1)

    def test_rol_no_permitido_y_sin_token(self):
        app = __import__("flask").Flask(__name__)
        with app.test_request_context("/api/pedidos/foto/analizar", method="POST"):
            request.usuario_actual = {"usuario_id": 7, "rol": "GERENTE"}
            respuesta = self.respuesta_http(analizar_pedido_foto.__wrapped__())
        self.assertEqual(respuesta.status_code, 403)
        with app.test_request_context("/api/pedidos/foto/analizar", method="POST"):
            respuesta = self.respuesta_http(analizar_pedido_foto())
        self.assertEqual(respuesta.status_code, 401)


if __name__ == "__main__":
    unittest.main()
