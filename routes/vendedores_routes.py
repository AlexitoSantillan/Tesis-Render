"""Rutas para la administración de vendedores del dashboard."""

import secrets
import string
from decimal import Decimal

import psycopg2
from flask import Blueprint, current_app, jsonify, request

from database import get_connection
from services.ventas_reglas import ESTADOS_VENTA
from utils.auth_utils import hash_password
from utils.decorators import requiere_rol, requiere_token
from utils.tiempo import ahora_lima


vendedores_bp = Blueprint("vendedores", __name__)
ROLES_ADMINISTRADORES = ("GERENTE", "ADMIN")
ESTADOS_VALIDOS = {"activo": True, "inactivo": False}
TIPOS_VENDEDOR = {"COBERTURA", "MAYORISTA"}
DIAS_VISITA = (
    "LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES", "SABADO", "DOMINGO",
)


def obtener_hora_lima():
    """Obtiene la hora comercial desde el reloj centralizado de Lima."""
    return ahora_lima()


def respuesta_error_bd(mensaje_log: str):
    """Registra el detalle técnico y devuelve un error seguro al cliente."""
    current_app.logger.exception(mensaje_log)
    return jsonify({"mensaje": "Error interno del servidor"}), 500


def generar_password_temporal() -> str:
    """Genera una contraseña temporal legible que se devuelve solo una vez."""
    alfabeto = string.ascii_letters + string.digits
    return "Alb-" + "".join(secrets.choice(alfabeto) for _ in range(10))


def convertir_decimal(valor):
    """Convierte NUMERIC de PostgreSQL a un valor serializable por JSON."""
    return float(valor) if isinstance(valor, Decimal) else valor


def obtener_vendedor(cursor, vendedor_id):
    """Busca exclusivamente un usuario cuyo rol sea VENDEDOR."""
    cursor.execute(
        """
        SELECT id, nombre, usuario, activo, creado_en, primer_login, tipo_vendedor
        FROM usuarios
        WHERE id = %s AND rol = 'VENDEDOR'
        """,
        (vendedor_id,),
    )
    return cursor.fetchone()


@vendedores_bp.get("/api/vendedores/<int:vendedor_id>/clientes")
@requiere_token
@requiere_rol(*ROLES_ADMINISTRADORES)
def listar_clientes_vendedor(vendedor_id):
    """Lista las asignaciones activas permanentes de un vendedor."""
    dia = request.args.get("dia")
    busqueda = request.args.get("q", "").strip()
    if dia is not None:
        dia = dia.strip().upper()
        if dia not in DIAS_VISITA:
            return jsonify({"mensaje": "El día debe ser de LUNES a DOMINGO"}), 400

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            if obtener_vendedor(cursor, vendedor_id) is None:
                return jsonify({"mensaje": "Vendedor no encontrado"}), 404

            cursor.execute(
                """
                SELECT ac.id, c.id, c.nombre_negocio, c.telefono, c.direccion,
                       c.ruta, c.latitud, c.longitud, ac.dia_visita
                FROM asignaciones_clientes AS ac
                INNER JOIN clientes AS c ON c.id = ac.cliente_id
                WHERE ac.vendedor_id = %s
                  AND ac.activo = TRUE
                  AND c.activo = TRUE
                  AND (%s IS NULL OR ac.dia_visita = %s)
                  AND (%s = '' OR c.nombre_negocio ILIKE %s
                       OR COALESCE(c.direccion, '') ILIKE %s
                       OR COALESCE(c.ruta, '') ILIKE %s)
                ORDER BY ac.dia_visita, c.nombre_negocio, ac.id
                """,
                (vendedor_id, dia, dia, busqueda, f"%{busqueda}%", f"%{busqueda}%", f"%{busqueda}%"),
            )
            clientes = [
                {
                    "asignacion_id": asignacion_id,
                    "cliente_id": cliente_id,
                    "nombre_negocio": nombre_negocio,
                    "telefono": telefono,
                    "direccion": direccion,
                    "ruta": ruta,
                    "latitud": latitud,
                    "longitud": longitud,
                    "dia_visita": dia_visita,
                }
                for (
                    asignacion_id, cliente_id, nombre_negocio, telefono, direccion,
                    ruta, latitud, longitud, dia_visita,
                ) in cursor.fetchall()
            ]
            cursor.execute(
                """
                SELECT ac.dia_visita, COUNT(DISTINCT ac.cliente_id)
                FROM asignaciones_clientes AS ac
                INNER JOIN clientes AS c ON c.id = ac.cliente_id
                WHERE ac.vendedor_id = %s AND ac.activo = TRUE AND c.activo = TRUE
                GROUP BY ac.dia_visita
                """,
                (vendedor_id,),
            )
            conteos = {dia_nombre: 0 for dia_nombre in DIAS_VISITA}
            conteos.update(dict(cursor.fetchall()))
            cursor.execute(
                """
                SELECT COUNT(DISTINCT ac.cliente_id),
                       COUNT(DISTINCT ac.cliente_id) FILTER (
                           WHERE c.latitud IS NULL OR c.longitud IS NULL
                       )
                FROM asignaciones_clientes AS ac
                INNER JOIN clientes AS c ON c.id = ac.cliente_id
                WHERE ac.vendedor_id = %s AND ac.activo = TRUE AND c.activo = TRUE
                """,
                (vendedor_id,),
            )
            total_clientes, sin_coordenadas = cursor.fetchone()
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al consultar los clientes del vendedor")
    finally:
        if conexion is not None:
            conexion.close()

    dia_hoy = DIAS_VISITA[obtener_hora_lima().weekday()]
    return jsonify({
        "clientes": clientes,
        "total_clientes": total_clientes,
        "conteo_por_dia": conteos,
        "clientes_sin_coordenadas": sin_coordenadas,
        "dia_hoy": dia_hoy,
    })


@vendedores_bp.get("/api/vendedores")
@requiere_token
@requiere_rol(*ROLES_ADMINISTRADORES)
def listar_vendedores():
    """Lista vendedores con sus indicadores comerciales actuales."""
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
                SELECT u.id, u.nombre, u.usuario, u.activo, u.tipo_vendedor,
                       (SELECT COUNT(*) FROM asignaciones_clientes AS ac
                        WHERE ac.vendedor_id = u.id AND ac.activo = TRUE)
                           AS clientes_asignados,
                       (SELECT COUNT(*) FROM pedidos AS pe
                        WHERE pe.vendedor_id = u.id
                          AND pe.estado = ANY(%s)
                          AND (COALESCE(pe.fecha_confirmacion, pe.fecha_creacion)
                               AT TIME ZONE 'America/Lima')::date =
                              (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date
                       ) AS pedidos_hoy,
                       COALESCE((SELECT SUM(pe.total) FROM pedidos AS pe
                        WHERE pe.vendedor_id = u.id
                          AND pe.estado = ANY(%s)
                          AND (COALESCE(pe.fecha_confirmacion, pe.fecha_creacion)
                               AT TIME ZONE 'America/Lima') >=
                              date_trunc('month', CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')
                          AND (COALESCE(pe.fecha_confirmacion, pe.fecha_creacion)
                               AT TIME ZONE 'America/Lima') <
                              date_trunc('month', CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')
                              + INTERVAL '1 month'), 0)
                           AS total_vendido_mes
                FROM usuarios AS u
                WHERE u.rol = 'VENDEDOR'
                  AND u.activo = %s
                  AND (%s = '' OR u.nombre ILIKE %s OR u.usuario ILIKE %s)
                ORDER BY u.nombre, u.id
                """,
                (list(ESTADOS_VENTA), list(ESTADOS_VENTA), ESTADOS_VALIDOS[estado], buscar, f"%{buscar}%", f"%{buscar}%"),
            )
            filas = cursor.fetchall()
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al listar vendedores")
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify([
        {
            "id": fila[0],
            "nombre": fila[1],
            "usuario": fila[2],
            "activo": fila[3],
            "tipo_vendedor": fila[4],
            "clientes_asignados": fila[5],
            "pedidos_hoy": fila[6],
            "total_vendido_mes": convertir_decimal(fila[7]),
        }
        for fila in filas
    ])


@vendedores_bp.get("/api/vendedores/<int:vendedor_id>")
@requiere_token
@requiere_rol(*ROLES_ADMINISTRADORES)
def obtener_detalle_vendedor(vendedor_id):
    """Devuelve el detalle de un vendedor, sus clientes y sus últimos pedidos."""
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            fila_vendedor = obtener_vendedor(cursor, vendedor_id)
            if fila_vendedor is None:
                return jsonify({"mensaje": "Vendedor no encontrado"}), 404

            cursor.execute(
                """
                SELECT c.id, c.nombre_negocio, ac.dia_visita
                FROM asignaciones_clientes AS ac
                INNER JOIN clientes AS c ON c.id = ac.cliente_id
                WHERE ac.vendedor_id = %s AND ac.activo = TRUE
                ORDER BY c.nombre_negocio
                """,
                (vendedor_id,),
            )
            clientes = cursor.fetchall()
            cursor.execute(
                """
                SELECT pe.id, c.nombre_negocio, pe.estado, pe.total, pe.fecha_creacion
                FROM pedidos AS pe
                INNER JOIN clientes AS c ON c.id = pe.cliente_id
                WHERE pe.vendedor_id = %s
                ORDER BY pe.fecha_creacion DESC, pe.id DESC
                LIMIT 10
                """,
                (vendedor_id,),
            )
            pedidos = cursor.fetchall()
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al consultar el vendedor")
    finally:
        if conexion is not None:
            conexion.close()

    (
        vendedor_id,
        nombre,
        usuario,
        activo,
        creado_en,
        primer_login,
        tipo_vendedor,
    ) = fila_vendedor
    return jsonify({
        "id": vendedor_id,
        "nombre": nombre,
        "usuario": usuario,
        "activo": activo,
        "creado_en": creado_en.isoformat() if creado_en else None,
        "primer_login": primer_login,
        "tipo_vendedor": tipo_vendedor,
        "clientes_asignados": [
            {"id": cliente_id, "nombre_negocio": negocio, "dia_visita": dia}
            for cliente_id, negocio, dia in clientes
        ],
        "ultimos_pedidos": [
            {
                "id": pedido_id,
                "cliente": cliente,
                "estado": estado,
                "total": convertir_decimal(total),
                "fecha": fecha.isoformat() if fecha else None,
            }
            for pedido_id, cliente, estado, total, fecha in pedidos
        ],
    })


@vendedores_bp.post("/api/vendedores")
@requiere_token
@requiere_rol(*ROLES_ADMINISTRADORES)
def crear_vendedor():
    """Crea un vendedor con contraseña temporal y primer inicio pendiente."""
    datos = request.get_json(silent=True) or {}
    nombre = datos.get("nombre")
    usuario = datos.get("usuario")
    tipo_vendedor = datos.get("tipo_vendedor")
    if not all(isinstance(valor, str) and valor.strip() for valor in (nombre, usuario)):
        return jsonify({"mensaje": "El nombre y el usuario son obligatorios"}), 400
    if tipo_vendedor not in TIPOS_VENDEDOR:
        return jsonify({"mensaje": "tipo_vendedor debe ser COBERTURA o MAYORISTA"}), 400

    password_temporal = generar_password_temporal()
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO usuarios (
                    nombre, usuario, password_hash, rol, activo, primer_login,
                    tipo_vendedor
                ) VALUES (%s, %s, %s, 'VENDEDOR', TRUE, TRUE, %s)
                RETURNING id, nombre, usuario, activo, primer_login, tipo_vendedor
                """,
                (
                    nombre.strip(), usuario.strip(), hash_password(password_temporal),
                    tipo_vendedor,
                ),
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
        return respuesta_error_bd("Error al crear el vendedor")
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify({
        "id": fila[0],
        "nombre": fila[1],
        "usuario": fila[2],
        "activo": fila[3],
        "primer_login": fila[4],
        "tipo_vendedor": fila[5],
        "password_temporal": password_temporal,
    }), 201


@vendedores_bp.put("/api/vendedores/<int:vendedor_id>")
@requiere_token
@requiere_rol(*ROLES_ADMINISTRADORES)
def actualizar_vendedor(vendedor_id):
    """Edita datos de un vendedor sin permitir cambios de rol."""
    datos = request.get_json(silent=True) or {}
    campos_permitidos = {"nombre", "usuario", "tipo_vendedor"}
    if not datos or not set(datos).issubset(campos_permitidos):
        return jsonify({"mensaje": "Solo se pueden actualizar nombre, usuario y tipo_vendedor"}), 400
    for campo in ("nombre", "usuario"):
        if campo in datos and (not isinstance(datos[campo], str) or not datos[campo].strip()):
            return jsonify({"mensaje": f"El campo {campo} debe ser texto válido"}), 400
    if "tipo_vendedor" in datos and datos["tipo_vendedor"] not in TIPOS_VENDEDOR:
        return jsonify({"mensaje": "tipo_vendedor debe ser COBERTURA o MAYORISTA"}), 400

    campos_ordenados = [campo for campo in ("nombre", "usuario", "tipo_vendedor") if campo in datos]
    valores = [datos[campo].strip() if campo in {"nombre", "usuario"} else datos[campo] for campo in campos_ordenados]
    campos_sql = ", ".join(f"{campo} = %s" for campo in campos_ordenados)
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                f"UPDATE usuarios SET {campos_sql} WHERE id = %s AND rol = 'VENDEDOR'",
                (*valores, vendedor_id),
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
        return respuesta_error_bd("Error al actualizar el vendedor")
    finally:
        if conexion is not None:
            conexion.close()

    if actualizado == 0:
        return jsonify({"mensaje": "Vendedor no encontrado"}), 404
    return jsonify({"mensaje": "Vendedor actualizado correctamente"})


@vendedores_bp.put("/api/vendedores/<int:vendedor_id>/estado")
@requiere_token
@requiere_rol(*ROLES_ADMINISTRADORES)
def cambiar_estado_vendedor(vendedor_id):
    """Activa o desactiva un vendedor sin borrar su historial."""
    datos = request.get_json(silent=True) or {}
    activo = datos.get("activo")
    if not isinstance(activo, bool):
        return jsonify({"mensaje": "El campo activo debe ser verdadero o falso"}), 400

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                "UPDATE usuarios SET activo = %s WHERE id = %s AND rol = 'VENDEDOR'",
                (activo, vendedor_id),
            )
            actualizado = cursor.rowcount
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al cambiar el estado del vendedor")
    finally:
        if conexion is not None:
            conexion.close()

    if actualizado == 0:
        return jsonify({"mensaje": "Vendedor no encontrado"}), 404
    mensaje = "Vendedor activado correctamente" if activo else "Vendedor desactivado correctamente"
    return jsonify({"mensaje": mensaje})


@vendedores_bp.put("/api/vendedores/<int:vendedor_id>/restablecer-password")
@requiere_token
@requiere_rol(*ROLES_ADMINISTRADORES)
def restablecer_password_vendedor(vendedor_id):
    """Genera una contraseña temporal y exige el cambio en el siguiente inicio."""
    password_temporal = generar_password_temporal()
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                UPDATE usuarios
                SET password_hash = %s, primer_login = TRUE
                WHERE id = %s AND rol = 'VENDEDOR'
                """,
                (hash_password(password_temporal), vendedor_id),
            )
            actualizado = cursor.rowcount
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al restablecer la contraseña del vendedor")
    finally:
        if conexion is not None:
            conexion.close()

    if actualizado == 0:
        return jsonify({"mensaje": "Vendedor no encontrado"}), 404
    return jsonify({
        "mensaje": "Contraseña temporal generada correctamente",
        "password_temporal": password_temporal,
        "primer_login": True,
    })
