"""Rutas para la administracion de usuarios."""

import psycopg2
from flask import Blueprint, current_app, jsonify, request

from database import get_connection
from utils.auth_utils import hash_password
from utils.decorators import requiere_rol, requiere_token


usuarios_bp = Blueprint("usuarios", __name__)
ROLES_CREABLES = {"VENDEDOR", "REPARTIDOR", "SECRETARIA"}
TIPOS_VENDEDOR = {"COBERTURA", "MAYORISTA"}


def respuesta_error_bd(mensaje_log: str):
    """Registra un error de base de datos y genera una respuesta uniforme."""
    current_app.logger.exception(mensaje_log)
    return jsonify({"mensaje": "Error interno del servidor"}), 500


@usuarios_bp.post("/api/usuarios")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def crear_usuario():
    """Crea vendedores, repartidores o una secretaria autorizada."""
    datos = request.get_json(silent=True) or {}
    nombre = datos.get("nombre")
    nombre_usuario = datos.get("usuario")
    password = datos.get("password")
    rol = datos.get("rol")
    tipo_vendedor = datos.get("tipo_vendedor")

    if (
        not all(isinstance(valor, str) and valor.strip() for valor in (
            nombre, nombre_usuario, password, rol
        ))
        or rol not in ROLES_CREABLES
    ):
        return jsonify(
            {"mensaje": "Datos inválidos. El rol debe ser VENDEDOR, REPARTIDOR o SECRETARIA"}
        ), 400
    if rol == "SECRETARIA" and request.usuario_actual["rol"] != "GERENTE":
        return jsonify(
            {"mensaje": "Solo GERENTE puede crear usuarios SECRETARIA"}
        ), 403
    if rol == "VENDEDOR" and tipo_vendedor not in TIPOS_VENDEDOR:
        return jsonify(
            {"mensaje": "tipo_vendedor debe ser COBERTURA o MAYORISTA"}
        ), 400

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO usuarios (
                    nombre, usuario, password_hash, rol, primer_login, tipo_vendedor
                ) VALUES (%s, %s, %s, %s, TRUE, %s)
                RETURNING id, nombre, usuario, rol, tipo_vendedor
                """,
                (
                    nombre.strip(),
                    nombre_usuario.strip(),
                    hash_password(password),
                    rol,
                    tipo_vendedor if rol == "VENDEDOR" else None,
                ),
            )
            usuario_creado = cursor.fetchone()
        conexion.commit()
    except psycopg2.errors.UniqueViolation:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": "El usuario indicado ya existe"}), 409
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al crear el usuario en la base de datos")
    finally:
        if conexion is not None:
            conexion.close()

    usuario_id, nombre, nombre_usuario, rol, tipo_vendedor = usuario_creado
    return jsonify(
        {
            "id": usuario_id,
            "nombre": nombre,
            "usuario": nombre_usuario,
            "rol": rol,
            "tipo_vendedor": tipo_vendedor,
        }
    ), 201


@usuarios_bp.get("/api/usuarios")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def listar_usuarios():
    """Lista usuarios sin exponer sus hashes de contrasena."""
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, nombre, usuario, rol, activo, tipo_vendedor
                FROM usuarios
                ORDER BY id
                """
            )
            filas_usuarios = cursor.fetchall()
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al listar los usuarios de la base de datos")
    finally:
        if conexion is not None:
            conexion.close()

    usuarios = [
        {
            "id": usuario_id,
            "nombre": nombre,
            "usuario": nombre_usuario,
            "rol": rol,
            "activo": activo,
            "tipo_vendedor": tipo_vendedor,
        }
        for usuario_id, nombre, nombre_usuario, rol, activo, tipo_vendedor in filas_usuarios
    ]
    return jsonify(usuarios)


@usuarios_bp.put("/api/usuarios/primer-login")
@requiere_token
def completar_primer_login():
    """Finaliza el primer acceso del usuario autenticado."""
    datos = request.get_json(silent=True) or {}
    nueva_password = datos.get("nueva_password")

    if nueva_password is not None and (
        not isinstance(nueva_password, str) or not nueva_password.strip()
    ):
        return jsonify({"mensaje": "La nueva contraseña no es válida"}), 400

    usuario_id = request.usuario_actual["usuario_id"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            if nueva_password is None:
                cursor.execute(
                    """
                    UPDATE usuarios
                    SET primer_login = FALSE
                    WHERE id = %s
                    """,
                    (usuario_id,),
                )
            else:
                cursor.execute(
                    """
                    UPDATE usuarios
                    SET password_hash = %s, primer_login = FALSE
                    WHERE id = %s
                    """,
                    (hash_password(nueva_password), usuario_id),
                )
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al actualizar el primer acceso del usuario")
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify({"mensaje": "Actualizado correctamente"})
