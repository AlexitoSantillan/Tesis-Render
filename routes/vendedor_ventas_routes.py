"""Ventas del vendedor autenticado para la aplicación móvil."""

from decimal import Decimal, ROUND_HALF_EVEN

import psycopg2
from flask import Blueprint, current_app, jsonify, request

from database import get_connection
from services.asistente_tools import _fecha_venta_sql, _periodo
from services.ventas_reglas import ESTADOS_VENTA
from utils.decorators import requiere_rol, requiere_token


vendedor_ventas_bp = Blueprint("vendedor_ventas", __name__)


def _dinero(valor):
    """Serializa un importe con dos decimales, igual que los reportes."""
    return float(Decimal(valor or 0).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN))


def _error(mensaje, estado):
    return jsonify({"mensaje": mensaje}), estado


def _rangos_periodos():
    rangos = {}
    for nombre in ("hoy", "semana", "mes"):
        fechas, error = _periodo(nombre)
        if error:
            return None, "No se pudo calcular el periodo de ventas"
        rangos[nombre] = fechas
    return rangos, None


def _resumen_periodo(cursor, vendedor_id, fechas):
    fecha_venta = _fecha_venta_sql("pe")
    cursor.execute(
        f"""
        SELECT COALESCE(SUM(pe.total), 0), COUNT(pe.id), COALESCE(AVG(pe.total), 0)
        FROM pedidos AS pe
        WHERE pe.vendedor_id = %s
          AND pe.estado = ANY(%s)
          AND {fecha_venta}::date BETWEEN %s AND %s
        """,
        (vendedor_id, list(ESTADOS_VENTA), fechas[0], fechas[1]),
    )
    total, cantidad, promedio = cursor.fetchone()
    return {
        "total_vendido": _dinero(total),
        "cantidad_pedidos": int(cantidad or 0),
        "ticket_promedio": _dinero(promedio),
    }


def _por_dia(cursor, vendedor_id, fechas):
    fecha_venta = _fecha_venta_sql("pe")
    cursor.execute(
        f"""
        SELECT {fecha_venta}::date, COALESCE(SUM(pe.total), 0), COUNT(pe.id)
        FROM pedidos AS pe
        WHERE pe.vendedor_id = %s
          AND pe.estado = ANY(%s)
          AND {fecha_venta}::date BETWEEN %s AND %s
        GROUP BY {fecha_venta}::date
        ORDER BY {fecha_venta}::date DESC
        """,
        (vendedor_id, list(ESTADOS_VENTA), fechas[0], fechas[1]),
    )
    return [
        {
            "fecha": fila[0].isoformat(),
            "total_vendido": _dinero(fila[1]),
            "cantidad_pedidos": int(fila[2] or 0),
        }
        for fila in cursor.fetchall()
    ]


def _por_cliente(cursor, vendedor_id, fechas):
    fecha_venta = _fecha_venta_sql("pe")
    cursor.execute(
        f"""
        SELECT c.id, c.nombre_negocio, COALESCE(SUM(pe.total), 0),
               COUNT(pe.id), COALESCE(AVG(pe.total), 0)
        FROM pedidos AS pe
        INNER JOIN clientes AS c ON c.id = pe.cliente_id
        WHERE pe.vendedor_id = %s
          AND pe.estado = ANY(%s)
          AND {fecha_venta}::date BETWEEN %s AND %s
          AND c.activo = TRUE
        GROUP BY c.id, c.nombre_negocio
        ORDER BY COALESCE(SUM(pe.total), 0) DESC, c.nombre_negocio ASC, c.id ASC
        """,
        (vendedor_id, list(ESTADOS_VENTA), fechas[0], fechas[1]),
    )
    return [
        {
            "cliente_id": fila[0],
            "cliente": fila[1],
            "total_vendido": _dinero(fila[2]),
            "cantidad_pedidos": int(fila[3] or 0),
            "ticket_promedio": _dinero(fila[4]),
        }
        for fila in cursor.fetchall()
    ]


def _por_producto(cursor, vendedor_id, fechas):
    """Top 8 sin ingreso por bonificaciones, igual que ventas-por-producto."""
    fecha_venta = _fecha_venta_sql("pe")
    cursor.execute(
        f"""
        SELECT pr.nombre, pa.nombre,
               COALESCE(SUM(dp.cantidad) FILTER (WHERE NOT dp.es_bonificacion), 0),
               COALESCE(SUM(dp.subtotal) FILTER (WHERE NOT dp.es_bonificacion), 0)
        FROM detalle_pedidos AS dp
        INNER JOIN pedidos AS pe ON pe.id = dp.pedido_id
        INNER JOIN productos AS pr ON pr.id = dp.producto_id
        INNER JOIN presentaciones AS pa ON pa.id = dp.presentacion_id
        WHERE pe.vendedor_id = %s
          AND pe.estado = ANY(%s)
          AND {fecha_venta}::date BETWEEN %s AND %s
        GROUP BY pr.id, pr.nombre, pa.id, pa.nombre
        ORDER BY COALESCE(SUM(dp.subtotal) FILTER (WHERE NOT dp.es_bonificacion), 0) DESC,
                 pr.nombre ASC, pa.nombre ASC
        LIMIT 8
        """,
        (vendedor_id, list(ESTADOS_VENTA), fechas[0], fechas[1]),
    )
    return [
        {
            "producto": fila[0],
            "presentacion": fila[1],
            "unidades": int(fila[2] or 0),
            "total_vendido": _dinero(fila[3]),
        }
        for fila in cursor.fetchall()
    ]


def _mejor_mes(cursor, vendedor_id, inicio_mes_actual):
    fecha_venta = _fecha_venta_sql("pe")
    cursor.execute(
        f"""
        SELECT TO_CHAR(DATE_TRUNC('month', {fecha_venta}), 'YYYY-MM'),
               COALESCE(SUM(pe.total), 0)
        FROM pedidos AS pe
        WHERE pe.vendedor_id = %s
          AND pe.estado = ANY(%s)
          AND {fecha_venta}::date < %s
        GROUP BY DATE_TRUNC('month', {fecha_venta})
        ORDER BY COALESCE(SUM(pe.total), 0) DESC,
                 DATE_TRUNC('month', {fecha_venta}) DESC
        LIMIT 1
        """,
        (vendedor_id, list(ESTADOS_VENTA), inicio_mes_actual),
    )
    fila = cursor.fetchone()
    if fila is None:
        return None
    return {"etiqueta": fila[0], "total_vendido": _dinero(fila[1])}


def _ranking(cursor, vendedor_id, rango_mes):
    fecha_venta = _fecha_venta_sql("pe")
    cursor.execute(
        f"""
        SELECT u.id, COALESCE(SUM(pe.total), 0)
        FROM usuarios AS u
        LEFT JOIN pedidos AS pe
          ON pe.vendedor_id = u.id
         AND pe.estado = ANY(%s)
         AND {fecha_venta}::date BETWEEN %s AND %s
        WHERE u.rol = 'VENDEDOR' AND u.activo = TRUE
        GROUP BY u.id
        ORDER BY COALESCE(SUM(pe.total), 0) DESC, u.id ASC
        """,
        (list(ESTADOS_VENTA), rango_mes[0], rango_mes[1]),
    )
    filas = cursor.fetchall()
    posicion = None
    total_propio = Decimal("0")
    for indice, fila in enumerate(filas, start=1):
        if fila[0] == vendedor_id:
            posicion = indice
            total_propio = fila[1] or Decimal("0")
            break

    total_vendedores = len(filas)
    lider = filas[0][1] if filas else Decimal("0")
    porcentaje = (Decimal(total_propio) * Decimal("100") / Decimal(lider)) if lider else Decimal("0")
    return {
        "posicion": posicion or 0,
        "total_vendedores": total_vendedores,
        "porcentaje_del_lider": _dinero(porcentaje),
        "soy_lider": bool(posicion == 1),
    }


@vendedor_ventas_bp.get("/api/vendedor/mis-ventas")
@requiere_token
@requiere_rol("VENDEDOR")
def mis_ventas():
    """Resume únicamente las ventas del vendedor autenticado."""
    periodo = request.args.get("periodo", "mes").strip().lower()
    if periodo not in {"hoy", "semana", "mes"}:
        return _error("periodo debe ser hoy, semana o mes", 400)
    if "vendedor_id" in request.args:
        return _error("vendedor_id no es un parámetro válido; se usa el usuario autenticado", 400)

    vendedor_id = request.usuario_actual["usuario_id"]
    rangos, error = _rangos_periodos()
    if error:
        return _error(error, 500)

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            periodos = {
                nombre: _resumen_periodo(cursor, vendedor_id, fechas)
                for nombre, fechas in rangos.items()
            }
            rango_seleccionado = rangos[periodo]
            por_dia = _por_dia(cursor, vendedor_id, rango_seleccionado)
            por_cliente = _por_cliente(cursor, vendedor_id, rango_seleccionado)
            por_producto = _por_producto(cursor, vendedor_id, rango_seleccionado)
            mejor_mes = _mejor_mes(cursor, vendedor_id, rangos["mes"][0])
            ranking = _ranking(cursor, vendedor_id, rangos["mes"])
    except (ConnectionError, psycopg2.Error):
        current_app.logger.exception("Error al generar Mis ventas")
        return _error("Error interno del servidor", 500)
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify({
        "periodos": periodos,
        "periodo_seleccionado": periodo,
        "mejor_mes": mejor_mes,
        "por_dia": por_dia,
        "por_cliente": por_cliente,
        "por_producto": por_producto,
        "ranking": ranking,
    })
