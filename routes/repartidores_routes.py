"""Rutas para administrar repartidores y sus vendedores asignados."""

import secrets
import string

import psycopg2
from flask import Blueprint, current_app, jsonify, request

from database import get_connection
from utils.auth_utils import hash_password
from utils.decorators import requiere_rol, requiere_token


repartidores_bp = Blueprint("repartidores", __name__)
ROLES_ADMINISTRADORES = ("GERENTE", "ADMIN")
ESTADOS_VALIDOS = {"activo": True, "inactivo": False}


def respuesta_error_bd(mensaje_log: str):
    """Registra el detalle técnico y devuelve un error seguro."""
    current_app.logger.exception(mensaje_log)
    return jsonify({"mensaje": "Error interno del servidor"}), 500


def generar_password_temporal() -> str:
    """Genera una contraseña temporal legible, mostrada una sola vez."""
    alfabeto = string.ascii_letters + string.digits
    return "Alb-" + "".join(secrets.choice(alfabeto) for _ in range(10))


def obtener_repartidor(cursor, repartidor_id, bloquear=False):
    """Busca exclusivamente un usuario cuyo rol sea REPARTIDOR."""
    bloqueo = " FOR UPDATE" if bloquear else ""
    cursor.execute(
        """
        SELECT id, nombre, usuario, activo, creado_en, primer_login
        FROM usuarios
        WHERE id = %s AND rol = 'REPARTIDOR'
        """ + bloqueo,
        (repartidor_id,),
    )
    return cursor.fetchone()


def serializar_repartidor(fila, vendedores_asignados=0, entregas_en_curso=0):
    """Convierte una fila de repartidor al formato JSON de la API."""
    return {
        "id": fila[0],
        "nombre": fila[1],
        "usuario": fila[2],
        "activo": fila[3],
        "creado_en": fila[4].isoformat() if fila[4] else None,
        "primer_login": fila[5],
        "vendedores_asignados": vendedores_asignados,
        "entregas_en_curso": entregas_en_curso,
    }


def validar_nombre_usuario(datos):
    """Obtiene y valida los campos comunes de creación y edición."""
    nombre = datos.get("nombre")
    usuario = datos.get("usuario")
    if not all(isinstance(valor, str) and valor.strip() for valor in (nombre, usuario)):
        return None, None, jsonify({"mensaje": "El nombre y el usuario son obligatorios"}), 400
    return nombre.strip(), usuario.strip(), None, None


@repartidores_bp.get("/api/repartidores")
@requiere_token
@requiere_rol(*ROLES_ADMINISTRADORES)
def listar_repartidores():
    """Lista repartidores con sus vendedores activos y entregas pendientes."""
    estado = request.args.get("estado", "activo").strip().lower()
    buscar = request.args.get("buscar", "").strip()
    if estado not in ESTADOS_VALIDOS:
        return jsonify({"mensaje": "El estado debe ser activo o inactivo"}), 400

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT u.id, u.nombre, u.usuario, u.activo, u.creado_en,
                       u.primer_login,
                       (
                           SELECT COUNT(*)
                           FROM repartidor_vendedores AS rv
                           WHERE rv.repartidor_id = u.id AND rv.activo = TRUE
                       ) AS vendedores_asignados,
                       (
                           SELECT COUNT(*)
                           FROM entregas AS e
                           WHERE e.repartidor_id = u.id AND e.estado = 'PENDIENTE'
                       ) AS entregas_en_curso
                FROM usuarios AS u
                WHERE u.rol = 'REPARTIDOR'
                  AND u.activo = %s
                  AND (%s = '' OR u.nombre ILIKE %s OR u.usuario ILIKE %s)
                ORDER BY u.nombre, u.id
                """,
                (ESTADOS_VALIDOS[estado], buscar, f"%{buscar}%", f"%{buscar}%"),
            )
            filas = cursor.fetchall()
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al listar repartidores")
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify([
        serializar_repartidor(fila, fila[6], fila[7])
        for fila in filas
    ])


@repartidores_bp.get("/api/repartidores/resumen")
@requiere_token
@requiere_rol(*ROLES_ADMINISTRADORES)
def resumen_repartidores():
    """Obtiene indicadores de reparto para el panel administrativo."""
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    COUNT(*) FILTER (WHERE activo = TRUE) AS activos,
                    COUNT(*) FILTER (WHERE activo = FALSE) AS inactivos,
                    COUNT(*) FILTER (
                        WHERE EXISTS (
                            SELECT 1
                            FROM repartidor_vendedores AS rv
                            WHERE rv.repartidor_id = usuarios.id
                              AND rv.activo = TRUE
                        )
                    ) AS con_vendedores,
                    COUNT(*) FILTER (
                        WHERE NOT EXISTS (
                            SELECT 1
                            FROM repartidor_vendedores AS rv
                            WHERE rv.repartidor_id = usuarios.id
                              AND rv.activo = TRUE
                        )
                    ) AS sin_vendedores
                FROM usuarios
                WHERE rol = 'REPARTIDOR'
                """
            )
            total, activos, inactivos, con_vendedores, sin_vendedores = cursor.fetchone()
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al obtener el resumen de repartidores")
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify({
        "total": total,
        "activos": activos,
        "inactivos": inactivos,
        "con_vendedores": con_vendedores,
        "sin_vendedores": sin_vendedores,
    })


@repartidores_bp.get("/api/repartidores/asignacion/vendedores")
@requiere_token
@requiere_rol(*ROLES_ADMINISTRADORES)
def listar_vendedores_para_asignacion():
    """Lista vendedores activos junto con su repartidor activo, si existe."""
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT v.id, v.nombre, v.usuario, v.tipo_vendedor,
                       rv.repartidor_id, r.nombre
                FROM usuarios AS v
                LEFT JOIN repartidor_vendedores AS rv
                    ON rv.vendedor_id = v.id AND rv.activo = TRUE
                LEFT JOIN usuarios AS r ON r.id = rv.repartidor_id
                WHERE v.rol = 'VENDEDOR' AND v.activo = TRUE
                ORDER BY v.nombre, v.id
                """
            )
            filas = cursor.fetchall()
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al listar vendedores para asignación")
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify([
        {
            "id": vendedor_id,
            "nombre": nombre,
            "usuario": usuario,
            "tipo_vendedor": tipo_vendedor,
            "repartidor_actual": (
                {"id": repartidor_id, "nombre": repartidor_nombre}
                if repartidor_id is not None else None
            ),
        }
        for (
            vendedor_id, nombre, usuario, tipo_vendedor,
            repartidor_id, repartidor_nombre,
        ) in filas
    ])


@repartidores_bp.get("/api/repartidores/<int:repartidor_id>")
@requiere_token
@requiere_rol(*ROLES_ADMINISTRADORES)
def obtener_detalle_repartidor(repartidor_id):
    """Devuelve el repartidor con asignaciones actuales e históricas."""
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            repartidor = obtener_repartidor(cursor, repartidor_id)
            if repartidor is None:
                return jsonify({"mensaje": "Repartidor no encontrado"}), 404

            cursor.execute(
                """
                SELECT rv.id, v.id, v.nombre, v.tipo_vendedor, rv.asignado_en,
                       a.nombre
                FROM repartidor_vendedores AS rv
                INNER JOIN usuarios AS v ON v.id = rv.vendedor_id
                INNER JOIN usuarios AS a ON a.id = rv.asignado_por
                WHERE rv.repartidor_id = %s AND rv.activo = TRUE
                ORDER BY v.nombre, rv.id
                """,
                (repartidor_id,),
            )
            activos = cursor.fetchall()
            cursor.execute(
                """
                SELECT rv.id, v.id, v.nombre, v.tipo_vendedor, rv.asignado_en,
                       rv.desactivado_en, a.nombre
                FROM repartidor_vendedores AS rv
                INNER JOIN usuarios AS v ON v.id = rv.vendedor_id
                INNER JOIN usuarios AS a ON a.id = rv.asignado_por
                WHERE rv.repartidor_id = %s AND rv.activo = FALSE
                ORDER BY rv.desactivado_en DESC NULLS LAST, rv.id DESC
                """,
                (repartidor_id,),
            )
            historicas = cursor.fetchall()
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al consultar el detalle del repartidor")
    finally:
        if conexion is not None:
            conexion.close()

    respuesta = serializar_repartidor(repartidor)
    respuesta["vendedores_asignados"] = [
        {
            "asignacion_id": asignacion_id,
            "id": vendedor_id,
            "nombre": nombre,
            "tipo_vendedor": tipo_vendedor,
            "asignado_en": asignado_en.isoformat() if asignado_en else None,
            "asignado_por": asignado_por,
        }
        for (
            asignacion_id, vendedor_id, nombre, tipo_vendedor, asignado_en,
            asignado_por,
        ) in activos
    ]
    respuesta["historial_asignaciones"] = [
        {
            "asignacion_id": asignacion_id,
            "id": vendedor_id,
            "nombre": nombre,
            "tipo_vendedor": tipo_vendedor,
            "asignado_en": asignado_en.isoformat() if asignado_en else None,
            "desactivado_en": desactivado_en.isoformat() if desactivado_en else None,
            "asignado_por": asignado_por,
        }
        for (
            asignacion_id, vendedor_id, nombre, tipo_vendedor, asignado_en,
            desactivado_en, asignado_por,
        ) in historicas
    ]
    return jsonify(respuesta)


@repartidores_bp.post("/api/repartidores")
@requiere_token
@requiere_rol(*ROLES_ADMINISTRADORES)
def crear_repartidor():
    """Crea un repartidor con contraseña temporal y primer acceso pendiente."""
    datos = request.get_json(silent=True) or {}
    nombre, usuario, respuesta_error, codigo_error = validar_nombre_usuario(datos)
    if respuesta_error is not None:
        return respuesta_error, codigo_error
    if set(datos) - {"nombre", "usuario"}:
        return jsonify({"mensaje": "Solo se permiten los campos nombre y usuario"}), 400

    password_temporal = generar_password_temporal()
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO usuarios (
                    nombre, usuario, password_hash, rol, activo, primer_login
                ) VALUES (%s, %s, %s, 'REPARTIDOR', TRUE, TRUE)
                RETURNING id, nombre, usuario, activo, creado_en, primer_login
                """,
                (nombre, usuario, hash_password(password_temporal)),
            )
            fila = cursor.fetchone()
        conexion.commit()
    except psycopg2.errors.UniqueViolation:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": "El usuario indicado ya existe"}), 409
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al crear el repartidor")
    finally:
        if conexion is not None:
            conexion.close()

    respuesta = serializar_repartidor(fila)
    respuesta["password_temporal"] = password_temporal
    return jsonify(respuesta), 201


@repartidores_bp.put("/api/repartidores/<int:repartidor_id>")
@requiere_token
@requiere_rol(*ROLES_ADMINISTRADORES)
def actualizar_repartidor(repartidor_id):
    """Edita nombre y usuario de un repartidor sin cambiar su rol."""
    datos = request.get_json(silent=True) or {}
    campos_permitidos = {"nombre", "usuario"}
    if not datos or not set(datos).issubset(campos_permitidos):
        return jsonify({"mensaje": "Solo se pueden actualizar nombre y usuario"}), 400
    for campo in campos_permitidos & set(datos):
        if not isinstance(datos[campo], str) or not datos[campo].strip():
            return jsonify({"mensaje": f"El campo {campo} debe ser texto válido"}), 400

    campos = [campo for campo in ("nombre", "usuario") if campo in datos]
    valores = [datos[campo].strip() for campo in campos]
    asignaciones_sql = ", ".join(f"{campo} = %s" for campo in campos)
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                f"UPDATE usuarios SET {asignaciones_sql} "
                "WHERE id = %s AND rol = 'REPARTIDOR'",
                (*valores, repartidor_id),
            )
            actualizado = cursor.rowcount
        conexion.commit()
    except psycopg2.errors.UniqueViolation:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": "El usuario indicado ya existe"}), 409
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al actualizar el repartidor")
    finally:
        if conexion is not None:
            conexion.close()

    if actualizado == 0:
        return jsonify({"mensaje": "Repartidor no encontrado"}), 404
    return jsonify({"mensaje": "Repartidor actualizado correctamente"})


@repartidores_bp.patch("/api/repartidores/<int:repartidor_id>/estado")
@requiere_token
@requiere_rol(*ROLES_ADMINISTRADORES)
def cambiar_estado_repartidor(repartidor_id):
    """Activa o desactiva un repartidor y cierra sus asignaciones al desactivar."""
    datos = request.get_json(silent=True) or {}
    activo = datos.get("activo")
    if not isinstance(activo, bool):
        return jsonify({"mensaje": "El campo activo debe ser verdadero o falso"}), 400

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            repartidor = obtener_repartidor(cursor, repartidor_id, bloquear=True)
            if repartidor is None:
                conexion.rollback()
                return jsonify({"mensaje": "Repartidor no encontrado"}), 404

            asignaciones_cerradas = 0
            if not activo:
                cursor.execute(
                    """
                    SELECT COUNT(*)
                    FROM entregas
                    WHERE repartidor_id = %s AND estado = 'PENDIENTE'
                    """,
                    (repartidor_id,),
                )
                if cursor.fetchone()[0] > 0:
                    conexion.rollback()
                    return jsonify({
                        "mensaje": "No se puede desactivar el repartidor porque tiene entregas pendientes"
                    }), 409
                cursor.execute(
                    """
                    UPDATE repartidor_vendedores
                    SET activo = FALSE, desactivado_en = NOW()
                    WHERE repartidor_id = %s AND activo = TRUE
                    """,
                    (repartidor_id,),
                )
                asignaciones_cerradas = cursor.rowcount

            cursor.execute(
                "UPDATE usuarios SET activo = %s WHERE id = %s AND rol = 'REPARTIDOR'",
                (activo, repartidor_id),
            )
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al cambiar el estado del repartidor")
    finally:
        if conexion is not None:
            conexion.close()

    mensaje = "Repartidor activado correctamente" if activo else "Repartidor desactivado correctamente"
    return jsonify({"mensaje": mensaje, "asignaciones_cerradas": asignaciones_cerradas})


@repartidores_bp.post("/api/repartidores/<int:repartidor_id>/restablecer-password")
@requiere_token
@requiere_rol(*ROLES_ADMINISTRADORES)
def restablecer_password_repartidor(repartidor_id):
    """Genera una contraseña temporal y exige cambio en el siguiente acceso."""
    password_temporal = generar_password_temporal()
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                UPDATE usuarios
                SET password_hash = %s, primer_login = TRUE
                WHERE id = %s AND rol = 'REPARTIDOR'
                """,
                (hash_password(password_temporal), repartidor_id),
            )
            actualizado = cursor.rowcount
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al restablecer la contraseña del repartidor")
    finally:
        if conexion is not None:
            conexion.close()

    if actualizado == 0:
        return jsonify({"mensaje": "Repartidor no encontrado"}), 404
    return jsonify({
        "mensaje": "Contraseña temporal generada correctamente",
        "password_temporal": password_temporal,
        "primer_login": True,
    })


@repartidores_bp.put("/api/repartidores/<int:repartidor_id>/vendedores")
@requiere_token
@requiere_rol(*ROLES_ADMINISTRADORES)
def reemplazar_vendedores_repartidor(repartidor_id):
    """Reemplaza atómicamente el conjunto de vendedores de un repartidor."""
    datos = request.get_json(silent=True) or {}
    vendedores = datos.get("vendedores")
    confirmar_reasignacion = datos.get("confirmar_reasignacion", False)
    if not isinstance(vendedores, list) or any(
        not isinstance(vendedor_id, int) or isinstance(vendedor_id, bool)
        for vendedor_id in vendedores
    ):
        return jsonify({"mensaje": "vendedores debe ser una lista de identificadores enteros"}), 400
    if len(vendedores) != len(set(vendedores)):
        return jsonify({"mensaje": "Un vendedor no puede repetirse en la asignación"}), 400
    if not isinstance(confirmar_reasignacion, bool):
        return jsonify({"mensaje": "confirmar_reasignacion debe ser verdadero o falso"}), 400

    usuario_id = request.usuario_actual["usuario_id"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            repartidor = obtener_repartidor(cursor, repartidor_id, bloquear=True)
            if repartidor is None:
                conexion.rollback()
                return jsonify({"mensaje": "Repartidor no encontrado"}), 404
            if not repartidor[3]:
                conexion.rollback()
                return jsonify({"mensaje": "No se pueden asignar vendedores a un repartidor inactivo"}), 400

            cursor.execute(
                """
                SELECT id, nombre
                FROM usuarios
                WHERE id = ANY(%s) AND rol = 'VENDEDOR' AND activo = TRUE
                FOR UPDATE
                """,
                (vendedores,),
            )
            vendedores_validos = cursor.fetchall()
            if len(vendedores_validos) != len(vendedores):
                conexion.rollback()
                return jsonify({
                    "mensaje": "Todos los seleccionados deben ser vendedores activos"
                }), 400

            cursor.execute(
                """
                SELECT rv.id, rv.vendedor_id, v.nombre, rv.repartidor_id, r.nombre
                FROM repartidor_vendedores AS rv
                INNER JOIN usuarios AS v ON v.id = rv.vendedor_id
                INNER JOIN usuarios AS r ON r.id = rv.repartidor_id
                WHERE rv.activo = TRUE
                  AND rv.vendedor_id = ANY(%s)
                FOR UPDATE
                """,
                (vendedores,),
            )
            asignaciones_seleccionadas = cursor.fetchall()
            conflictos = [
                fila for fila in asignaciones_seleccionadas
                if fila[3] != repartidor_id
            ]
            if conflictos and not confirmar_reasignacion:
                conexion.rollback()
                return jsonify({
                    "mensaje": "Hay vendedores asignados a otro repartidor; confirma la reasignación para continuar",
                    "reasignaciones": [
                        {
                            "vendedor": {"id": fila[1], "nombre": fila[2]},
                            "repartidor_actual": {"id": fila[3], "nombre": fila[4]},
                        }
                        for fila in conflictos
                    ],
                }), 409

            cursor.execute(
                """
                SELECT id, vendedor_id
                FROM repartidor_vendedores
                WHERE repartidor_id = %s AND activo = TRUE
                FOR UPDATE
                """,
                (repartidor_id,),
            )
            asignaciones_actuales = cursor.fetchall()
            vendedores_actuales = {fila[1] for fila in asignaciones_actuales}
            vendedores_nuevos = set(vendedores)

            asignaciones_cerradas = 0
            vendedores_quitados = vendedores_actuales - vendedores_nuevos
            if vendedores_quitados:
                cursor.execute(
                    """
                    UPDATE repartidor_vendedores
                    SET activo = FALSE, desactivado_en = NOW()
                    WHERE repartidor_id = %s
                      AND activo = TRUE
                      AND vendedor_id = ANY(%s)
                    """,
                    (repartidor_id, list(vendedores_quitados)),
                )
                asignaciones_cerradas += cursor.rowcount

            if conflictos:
                vendedores_en_conflicto = [fila[1] for fila in conflictos]
                cursor.execute(
                    """
                    UPDATE repartidor_vendedores
                    SET activo = FALSE, desactivado_en = NOW()
                    WHERE activo = TRUE
                      AND vendedor_id = ANY(%s)
                      AND repartidor_id <> %s
                    """,
                    (vendedores_en_conflicto, repartidor_id),
                )
                asignaciones_cerradas += cursor.rowcount

            vendedores_a_crear = vendedores_nuevos - vendedores_actuales
            asignaciones_creadas = 0
            for vendedor_id in vendedores_a_crear:
                cursor.execute(
                    """
                    INSERT INTO repartidor_vendedores (
                        repartidor_id, vendedor_id, asignado_por
                    ) VALUES (%s, %s, %s)
                    """,
                    (repartidor_id, vendedor_id, usuario_id),
                )
                asignaciones_creadas += 1
        conexion.commit()
    except psycopg2.errors.UniqueViolation:
        if conexion is not None:
            conexion.rollback()
        return jsonify({
            "mensaje": "No se pudo completar la asignación porque un vendedor ya tiene otro repartidor activo"
        }), 409
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al reemplazar las asignaciones del repartidor")
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify({
        "mensaje": "Vendedores asignados correctamente",
        "asignaciones_creadas": asignaciones_creadas,
        "asignaciones_cerradas": asignaciones_cerradas,
    })
