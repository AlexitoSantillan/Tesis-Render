"""Decoradores para proteger rutas de la API."""

from functools import wraps

import psycopg2
from flask import current_app, jsonify, request

from database import get_connection
from utils.auth_utils import verificar_token


def usuario_activo(usuario_id: int) -> bool:
    """Comprueba que la cuenta del JWT siga existiendo y esté habilitada."""
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                "SELECT activo FROM usuarios WHERE id = %s",
                (usuario_id,),
            )
            fila_usuario = cursor.fetchone()
        return fila_usuario is not None and bool(fila_usuario[0])
    finally:
        if conexion is not None:
            conexion.close()


def requiere_token(funcion):
    """Exige un JWT valido e incorpora su payload a la solicitud actual."""
    @wraps(funcion)
    def funcion_protegida(*args, **kwargs):
        encabezado_autorizacion = request.headers.get("Authorization", "")
        esquema, separador, token = encabezado_autorizacion.partition(" ")

        if esquema != "Bearer" or not separador or not token:
            return jsonify({"mensaje": "No autorizado"}), 401

        usuario_actual = verificar_token(token)
        if usuario_actual is None:
            return jsonify({"mensaje": "No autorizado"}), 401

        try:
            activo = usuario_activo(usuario_actual["usuario_id"])
        except (ConnectionError, psycopg2.Error, KeyError):
            current_app.logger.exception("No se pudo validar el estado del usuario")
            return jsonify({"mensaje": "Error interno del servidor"}), 500

        if not activo:
            return jsonify({"mensaje": "Usuario inactivo o no autorizado"}), 401

        if usuario_actual.get("tipo_token") == "MONITOREO":
            return jsonify({"mensaje": "El token de monitoreo no sirve como sesión normal"}), 401

        request.usuario_actual = usuario_actual
        return funcion(*args, **kwargs)

    return funcion_protegida


def requiere_rol(*roles_permitidos):
    """Exige que el usuario autenticado tenga uno de los roles indicados."""
    def decorador(funcion):
        @wraps(funcion)
        def funcion_con_rol(*args, **kwargs):
            usuario_actual = getattr(request, "usuario_actual", None)
            rol = usuario_actual.get("rol") if usuario_actual else None

            if rol not in roles_permitidos:
                return jsonify(
                    {"mensaje": "No tienes permisos para esta acción"}
                ), 403

            return funcion(*args, **kwargs)

        return funcion_con_rol

    return decorador
