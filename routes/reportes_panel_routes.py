"""Endpoint de datos para el panel gráfico de ventas del dashboard."""

from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_EVEN

import psycopg2
from flask import Blueprint, current_app, jsonify, request

from database import get_connection
from services.asistente_tools import _fecha_venta_sql
from services.ventas_reglas import ESTADOS_VENTA
from utils.decorators import requiere_rol, requiere_token
from utils.tiempo import ahora_lima


reportes_panel_bp = Blueprint("reportes_panel", __name__)


def _dinero(valor):
    return float(
        Decimal(valor or 0).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_EVEN
        )
    )


def _error(mensaje, estado=400):
    return jsonify({"mensaje": mensaje}), estado


def _meses(mes_texto):
    """Devuelve inicio y fin exclusivo del mes en hora de Lima."""
    if mes_texto is None:
        actual = ahora_lima().date()
        mes_texto = actual.strftime("%Y-%m")

    if not isinstance(mes_texto, str):
        return None, None, "mes debe tener formato YYYY-MM"

    try:
        seleccionado = datetime.strptime(mes_texto, "%Y-%m").date().replace(day=1)
    except ValueError:
        return None, None, "mes debe tener formato YYYY-MM"

    if mes_texto != seleccionado.strftime("%Y-%m"):
        return None, None, "mes debe tener formato YYYY-MM"

    actual = ahora_lima().date().replace(day=1)
    if seleccionado > actual:
        return None, None, "mes no puede ser futuro"

    if seleccionado.month == 12:
        siguiente = date(seleccionado.year + 1, 1, 1)
    else:
        siguiente = date(seleccionado.year, seleccionado.month + 1, 1)

    return seleccionado, siguiente, None


def _resumen(cursor, vendedor_id, inicio, fin, fecha_venta):
    cursor.execute(
        f"""
        SELECT COALESCE(SUM(pe.total), 0), COUNT(pe.id), COALESCE(AVG(pe.total), 0)
        FROM pedidos AS pe
        WHERE pe.estado = ANY(%s)
          AND {fecha_venta} >= %s
          AND {fecha_venta} < %s
          AND (%s IS NULL OR pe.vendedor_id = %s)
        """,
        (list(ESTADOS_VENTA), inicio, fin, vendedor_id, vendedor_id),
    )
    total, cantidad, promedio = cursor.fetchone()
    return {
        "total_vendido": _dinero(total),
        "cantidad_pedidos": int(cantidad or 0),
        "ticket_promedio": _dinero(promedio),
    }


def _mejor_mes(cursor, fecha_venta):
    cursor.execute(
        f"""
        SELECT TO_CHAR(DATE_TRUNC('month', {fecha_venta}), 'YYYY-MM'),
               COALESCE(SUM(pe.total), 0)
        FROM pedidos AS pe
        WHERE pe.estado = ANY(%s)
        GROUP BY DATE_TRUNC('month', {fecha_venta})
        ORDER BY COALESCE(SUM(pe.total), 0) DESC,
                 DATE_TRUNC('month', {fecha_venta}) DESC
        LIMIT 1
        """,
        (list(ESTADOS_VENTA),),
    )
    fila = cursor.fetchone()
    if fila is None:
        return None
    return {"etiqueta": fila[0], "total_vendido": _dinero(fila[1])}


def _ranking(cursor, inicio, fin, fecha_venta):
    cursor.execute(
        f"""
        SELECT u.id, u.nombre, u.tipo_vendedor,
               COALESCE(SUM(pe.total), 0), COUNT(pe.id),
               COUNT(DISTINCT pe.cliente_id)
        FROM usuarios AS u
        LEFT JOIN pedidos AS pe
          ON pe.vendedor_id = u.id
         AND pe.estado = ANY(%s)
         AND {fecha_venta} >= %s
         AND {fecha_venta} < %s
        WHERE u.rol = 'VENDEDOR' AND u.activo = TRUE
        GROUP BY u.id, u.nombre, u.tipo_vendedor
        ORDER BY COALESCE(SUM(pe.total), 0) DESC, u.nombre ASC, u.id ASC
        """,
        (list(ESTADOS_VENTA), inicio, fin),
    )
    filas = cursor.fetchall()
    lider = filas[0][3] if filas else Decimal("0")
    resultado = []
    for posicion, fila in enumerate(filas, start=1):
        total = fila[3] or Decimal("0")
        porcentaje = (Decimal(total) * Decimal("100") / Decimal(lider)) if lider else Decimal("0")
        resultado.append(
            {
                "posicion": posicion,
                "vendedor_id": fila[0],
                "nombre": fila[1],
                "tipo_vendedor": fila[2],
                "total_vendido": _dinero(total),
                "cantidad_pedidos": int(fila[4] or 0),
                "clientes_atendidos": int(fila[5] or 0),
                "porcentaje_del_lider": _dinero(porcentaje),
            }
        )
    return resultado


def _top_productos(cursor, inicio, fin, fecha_venta):
    cursor.execute(
        f"""
        SELECT pr.nombre, pa.nombre,
               COALESCE(SUM(dp.cantidad) FILTER (WHERE NOT dp.es_bonificacion), 0),
               COALESCE(SUM(dp.subtotal) FILTER (WHERE NOT dp.es_bonificacion), 0)
        FROM detalle_pedidos AS dp
        INNER JOIN pedidos AS pe ON pe.id = dp.pedido_id
        INNER JOIN productos AS pr ON pr.id = dp.producto_id
        INNER JOIN presentaciones AS pa ON pa.id = dp.presentacion_id
        WHERE pe.estado = ANY(%s)
          AND {fecha_venta} >= %s
          AND {fecha_venta} < %s
        GROUP BY pr.id, pr.nombre, pa.id, pa.nombre
        ORDER BY COALESCE(SUM(dp.subtotal) FILTER (WHERE NOT dp.es_bonificacion), 0) DESC,
                 pr.nombre ASC, pa.nombre ASC
        LIMIT 8
        """,
        (list(ESTADOS_VENTA), inicio, fin),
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


def _por_dia(cursor, inicio, fin, fecha_venta):
    cursor.execute(
        f"""
        SELECT {fecha_venta}::date, COALESCE(SUM(pe.total), 0), COUNT(pe.id)
        FROM pedidos AS pe
        WHERE pe.estado = ANY(%s)
          AND {fecha_venta} >= %s
          AND {fecha_venta} < %s
        GROUP BY {fecha_venta}::date
        ORDER BY {fecha_venta}::date ASC
        """,
        (list(ESTADOS_VENTA), inicio, fin),
    )
    return [
        {
            "fecha": fila[0].isoformat(),
            "total_vendido": _dinero(fila[1]),
            "cantidad_pedidos": int(fila[2] or 0),
        }
        for fila in cursor.fetchall()
    ]


@reportes_panel_bp.get("/api/reportes/panel-ventas")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def panel_ventas():
    inicio, fin, error = _meses(request.args.get("mes"))
    if error:
        return _error(error, 400)

    mes_anterior = inicio.replace(day=1)
    if mes_anterior.month == 1:
        mes_anterior = date(mes_anterior.year - 1, 12, 1)
    else:
        mes_anterior = date(mes_anterior.year, mes_anterior.month - 1, 1)

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            fecha_venta = _fecha_venta_sql("pe")
            resumen = _resumen(cursor, None, inicio, fin, fecha_venta)
            resumen_anterior = _resumen(
                cursor, None, mes_anterior, inicio, fecha_venta
            )
            anterior = resumen_anterior["total_vendido"]
            actual = resumen["total_vendido"]
            variacion = None if anterior == 0 else _dinero((actual - anterior) / anterior * 100)

            mejor_mes = _mejor_mes(cursor, fecha_venta)
            ranking = _ranking(cursor, inicio, fin, fecha_venta)
            top_productos = _top_productos(cursor, inicio, fin, fecha_venta)
            por_dia = _por_dia(cursor, inicio, fin, fecha_venta)

    except (ConnectionError, psycopg2.Error):
        current_app.logger.exception("Error al generar el panel de ventas")
        return _error("Error interno del servidor", 500)
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify(
        {
            "mes": inicio.strftime("%Y-%m"),
            "resumen": {
                **resumen,
                "vendedores_con_ventas": sum(
                    1 for vendedor in ranking if vendedor["cantidad_pedidos"] > 0
                ),
            },
            "mes_anterior": {
                "etiqueta": mes_anterior.strftime("%Y-%m"),
                "total_vendido": anterior,
                "variacion_porcentual": variacion,
            },
            "mejor_mes": mejor_mes,
            "ranking_vendedores": ranking,
            "top_productos": top_productos,
            "por_dia": por_dia,
        }
    )
