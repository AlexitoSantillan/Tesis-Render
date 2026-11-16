"""Rutas de autenticacion."""

import psycopg2
from flask import Blueprint, current_app, jsonify, request

from database import get_connection
from utils.auth_utils import generar_token, verificar_password
from utils.tiempo import ahora_lima


auth_bp = Blueprint("auth", __name__)


@auth_bp.post("/api/auth/login")
def login():
    """Autentica a un usuario activo y retorna su token de acceso."""
    datos = request.get_json(silent=True) or {}
    usuario = datos.get("usuario")
    password = datos.get("password")

    if not isinstance(usuario, str) or not isinstance(password, str):
        return jsonify({"mensaje": "Usuario o contraseña incorrectos"}), 401

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, nombre, usuario, password_hash, rol, activo, primer_login,
                       tipo_vendedor
                FROM usuarios
                WHERE usuario = %s
                """,
                (usuario,),
            )
            fila_usuario = cursor.fetchone()
    except (ConnectionError, psycopg2.Error):
        current_app.logger.exception("Error al consultar el usuario en la base de datos")
        return jsonify({"mensaje": "Error interno del servidor"}), 500
    finally:
        if conexion is not None:
            conexion.close()

    if fila_usuario is None:
        return jsonify({"mensaje": "Usuario o contraseña incorrectos"}), 401

    (
        usuario_id,
        nombre,
        nombre_usuario,
        password_hash,
        rol,
        activo,
        primer_login,
        tipo_vendedor,
    ) = fila_usuario
    if not activo or not verificar_password(password, password_hash):
        return jsonify({"mensaje": "Usuario o contraseña incorrectos"}), 401

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                "UPDATE usuarios SET ultimo_login_en = %s WHERE id = %s",
                (ahora_lima(), usuario_id),
            )
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        current_app.logger.exception("No se pudo registrar la fecha del último acceso")
        return jsonify({"mensaje": "Error interno del servidor"}), 500
    finally:
        if conexion is not None:
            conexion.close()

    token = generar_token(usuario_id, rol)
    return jsonify(
        {
            "token": token,
            "primer_login": primer_login,
            "usuario": {
                "id": usuario_id,
                "nombre": nombre,
                "usuario": nombre_usuario,
                "rol": rol,
                "tipo_vendedor": tipo_vendedor,
            },
        }
    )
