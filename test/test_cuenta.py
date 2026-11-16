import os
from io import BytesIO
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from routes.cuenta_routes import (
    _detectar_imagen,
    _validar_telefono,
)
from utils.auth_utils import hash_password


class CuentaValidacionTest(unittest.TestCase):
    def test_configuracion_expone_desarrollador(self):
        from config import DESARROLLADOR_SISTEMA

        self.assertEqual(DESARROLLADOR_SISTEMA, "Alex Santillan")

    def test_telefono_valido_y_vacios(self):
        self.assertEqual(_validar_telefono(" +51 987654"), "+51 987654")
        self.assertIsNone(_validar_telefono(None))
        self.assertIsNone(_validar_telefono(""))

    def test_telefono_invalido(self):
        with self.assertRaises(ValueError):
            _validar_telefono("abc123")
        with self.assertRaises(ValueError):
            _validar_telefono("123")

    def test_formatos_por_bytes_magicos(self):
        self.assertEqual(_detectar_imagen(b"\xff\xd8\xffdemo")[0], "jpeg")
        self.assertEqual(_detectar_imagen(b"\x89PNG\r\n\x1a\ndemo")[0], "png")
        self.assertEqual(_detectar_imagen(b"RIFF0000WEBPdemo")[0], "webp")
        self.assertEqual(_detectar_imagen(b"no-es-imagen")[0], None)


class CuentaPermisosHttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app import app

        cls.cliente = app.test_client()

    def test_sin_token_devuelve_401(self):
        respuesta = self.cliente.get("/api/cuenta/perfil")
        self.assertEqual(respuesta.status_code, 401)

    def test_informacion_sistema_expone_desarrollador(self):
        payload = {"usuario_id": 7, "rol": "GERENTE"}
        conexion = _conexion_falsa([(1,)])
        with patch("utils.decorators.verificar_token", return_value=payload), \
             patch("utils.decorators.usuario_activo", return_value=True), \
             patch("routes.cuenta_routes.get_connection", return_value=conexion), \
             patch("routes.cuenta_routes.ahora_lima", return_value=datetime(2026, 11, 16, 10, tzinfo=timezone.utc)):
            respuesta = self.cliente.get(
                "/api/sistema/info",
                headers={"Authorization": "Bearer token-de-prueba"},
            )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.get_json()["desarrollador"], "Alex Santillan")

    def test_roles_pueden_consultar_su_perfil(self):
        for rol in ("GERENTE", "ADMIN", "SECRETARIA", "VENDEDOR", "REPARTIDOR"):
            payload = {"usuario_id": 7, "rol": rol}
            conexion = _conexion_falsa([(7, "Usuario", "usuario", rol, None, False, None, None)])
            with self.subTest(rol=rol), \
                 patch("utils.decorators.verificar_token", return_value=payload), \
                 patch("utils.decorators.usuario_activo", return_value=True), \
                 patch("routes.cuenta_routes.get_connection", return_value=conexion):
                respuesta = self.cliente.get(
                    "/api/cuenta/perfil",
                    headers={"Authorization": "Bearer token-de-prueba"},
                )
            self.assertEqual(respuesta.status_code, 200)
            self.assertEqual(respuesta.get_json()["rol"], rol)

    def test_foto_de_otro_usuario_solo_para_gestion(self):
        for rol, esperado in (("GERENTE", 404), ("ADMIN", 404), ("SECRETARIA", 403), ("VENDEDOR", 403), ("REPARTIDOR", 403)):
            payload = {"usuario_id": 7, "rol": rol}
            conexion = _conexion_falsa([(None,)])
            with self.subTest(rol=rol), \
                 patch("utils.decorators.verificar_token", return_value=payload), \
                 patch("utils.decorators.usuario_activo", return_value=True), \
                 patch("routes.cuenta_routes.get_connection", return_value=conexion):
                respuesta = self.cliente.get(
                    "/api/usuarios/99/foto",
                    headers={"Authorization": "Bearer token-de-prueba"},
                )
            self.assertEqual(respuesta.status_code, esperado)

    def test_foto_invalida_se_rechaza_antes_de_consultar_bd(self):
        payload = {"usuario_id": 7, "rol": "VENDEDOR"}
        with patch("utils.decorators.verificar_token", return_value=payload), \
             patch("utils.decorators.usuario_activo", return_value=True):
            respuesta = self.cliente.post(
                "/api/cuenta/foto",
                data={"foto": (BytesIO(b"texto plano"), "foto.jpg")},
                content_type="multipart/form-data",
                headers={"Authorization": "Bearer token-de-prueba"},
            )
        self.assertEqual(respuesta.status_code, 400)

    def test_password_actual_incorrecta_no_se_revela(self):
        from routes import cuenta_routes

        cuenta_routes._limpiar_fallos_password(7)
        payload = {"usuario_id": 7, "rol": "VENDEDOR"}
        conexion = _conexion_falsa([(hash_password("Correcta1"),)])
        with patch("utils.decorators.verificar_token", return_value=payload), \
             patch("utils.decorators.usuario_activo", return_value=True), \
             patch("routes.cuenta_routes.get_connection", return_value=conexion):
            respuesta = self.cliente.put(
                "/api/cuenta/password",
                json={
                    "password_actual": "Incorrecta1",
                    "password_nueva": "Nueva1234",
                    "confirmacion": "Nueva1234",
                },
                headers={"Authorization": "Bearer token-de-prueba"},
            )
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(respuesta.get_json()["mensaje"], "La contraseña actual es incorrecta")

    def test_password_correcta_no_devuelve_secretos(self):
        from routes import cuenta_routes

        cuenta_routes._limpiar_fallos_password(7)
        payload = {"usuario_id": 7, "rol": "ADMIN"}
        conexion = _conexion_falsa([(hash_password("Correcta1"),)])
        with patch("utils.decorators.verificar_token", return_value=payload), \
             patch("utils.decorators.usuario_activo", return_value=True), \
             patch("routes.cuenta_routes.get_connection", return_value=conexion):
            respuesta = self.cliente.put(
                "/api/cuenta/password",
                json={
                    "password_actual": "Correcta1",
                    "password_nueva": "Nueva1234",
                    "confirmacion": "Nueva1234",
                },
                headers={"Authorization": "Bearer token-de-prueba"},
            )
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotIn("password", respuesta.get_json())


class _CursorFalso:
    def __init__(self, filas):
        self.filas = list(filas)
        self.rowcount = 1

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, *_args):
        return None

    def fetchone(self):
        return self.filas.pop(0) if self.filas else None


class _ConexionFalsa:
    def __init__(self, filas):
        self.cursor_falso = _CursorFalso(filas)

    def cursor(self):
        return self.cursor_falso

    def commit(self):
        return None

    def rollback(self):
        return None

    def close(self):
        return None


def _conexion_falsa(filas):
    return _ConexionFalsa(filas)


@unittest.skipUnless(
    os.getenv("RUN_CUENTA_HTTP") == "1"
    and os.getenv("ALLOW_CUENTA_TEST_DB") == "1",
    "Pruebas HTTP CRUD requieren una BD de pruebas y ambas variables de autorización",
)
class CuentaIntegracionHttpTest(unittest.TestCase):
    """Pruebas opt-in: deben ejecutarse solo después de aplicar 021 en albeyro_test."""

    @classmethod
    def setUpClass(cls):
        if os.getenv("DB_NAME") != "albeyro_test":
            raise unittest.SkipTest("La prueba HTTP solo puede usar DB_NAME=albeyro_test")
        credenciales = os.getenv("CUENTA_TEST_CREDENCIALES")
        if not credenciales:
            raise unittest.SkipTest("Define CUENTA_TEST_CREDENCIALES con credenciales de prueba")
        cls.credenciales = credenciales

    def test_guardia_de_bd_de_pruebas(self):
        self.assertEqual(os.getenv("DB_NAME"), "albeyro_test")


if __name__ == "__main__":
    unittest.main()
