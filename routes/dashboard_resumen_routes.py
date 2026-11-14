"""Resumen agregado para el dashboard empresarial del gerente.

Las consultas de este modulo son de solo lectura. Cada bloque usa una conexion
independiente para que un error en una consulta no aborte el resto del resumen.
"""

from datetime import date, timedelta
from zoneinfo import ZoneInfo

from flask import Blueprint, current_app, jsonify, request

from database import get_connection
from routes.reportes_panel_routes import (
    _dinero as dinero_panel,
    _fecha_venta_sql,
    _mejor_mes,
    _meses,
    _por_dia,
    _ranking,
    _resumen,
    _top_productos,
)
from routes.reportes_routes import (
    PLAZO_PROVEEDOR_DIAS,
    _presentaciones_por_producto,
    _stock_comercial,
)
from routes.cuentas_pagar_routes import DIAS_ALERTA_PAGO_PROVEEDOR
from services.ventas_reglas import ESTADOS_VENTA
from utils.decorators import requiere_rol, requiere_token
from utils.tiempo import ahora_lima
from routes.visitas_routes import DIAS


dashboard_resumen_bp = Blueprint("dashboard_resumen", __name__)
ZONA_LIMA = ZoneInfo("America/Lima")


def _dinero(valor):
    return dinero_panel(valor)


def _mes_anterior(inicio):
    if inicio.month == 1:
        return date(inicio.year - 1, 12, 1)
    return date(inicio.year, inicio.month - 1, 1)


def _seguro(nombre, funcion, errores):
    """Ejecuta un bloque aislado y devuelve None si su consulta falla."""
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            return funcion(cursor)
    except Exception:
        if conexion is not None:
            conexion.rollback()
        current_app.logger.exception("Error al calcular bloque %s", nombre)
        errores.append(nombre)
        return None
    finally:
        if conexion is not None:
            conexion.close()


def _calcular_ventas(cursor, inicio, fin, anterior_inicio):
    fecha_venta = _fecha_venta_sql("pe")
    actual = _resumen(cursor, None, inicio, fin, fecha_venta)
    anterior = _resumen(cursor, None, anterior_inicio, inicio, fecha_venta)
    total_anterior = anterior["total_vendido"]
    total_actual = actual["total_vendido"]
    variacion = (
        None
        if total_anterior == 0
        else _dinero((total_actual - total_anterior) / total_anterior * 100)
    )
    return {
        "total_vendido": total_actual,
        "mes_anterior_total": total_anterior,
        "variacion_porcentual": variacion,
    }


def _calcular_pedidos(cursor, inicio, fin):
    fecha_venta = _fecha_venta_sql("pe")
    cursor.execute(
        f"""
        SELECT COUNT(*) FILTER (
                   WHERE pe.estado = ANY(%s)
                     AND {fecha_venta} >= %s
                     AND {fecha_venta} < %s
               ),
               COUNT(*) FILTER (WHERE pe.estado = 'PENDIENTE')
        FROM pedidos AS pe
        """,
        (list(ESTADOS_VENTA), inicio, fin),
    )
    cantidad_mes, pendientes = cursor.fetchone()
    return {
        "cantidad_mes": int(cantidad_mes or 0),
        "pendientes_confirmar": int(pendientes or 0),
    }


def _calcular_por_cobrar(cursor, hoy):
    cursor.execute(
        """
        SELECT COALESCE(SUM(saldo), 0),
               COALESCE(SUM(saldo) FILTER (WHERE fecha_vencimiento < %s), 0)
        FROM cuentas_por_cobrar
        WHERE estado = 'PENDIENTE' AND saldo > 0
        """,
        (hoy,),
    )
    total, vencido = cursor.fetchone()
    return {"total": _dinero(total), "vencido": _dinero(vencido)}


def _calcular_cobrado_mes(cursor, inicio, fin):
    """Mismo criterio de reportes/cobranza: NO_REQUIERE y VERIFICADO."""
    cursor.execute(
        """
        SELECT COALESCE(SUM(pa.monto) FILTER (
                   WHERE pa.estado_verificacion IN ('VERIFICADO', 'NO_REQUIERE')
               ), 0)
        FROM pagos AS pa
        LEFT JOIN cuentas_por_cobrar AS cxc ON cxc.id = pa.cuenta_id
        LEFT JOIN pedidos AS pe ON pe.id = pa.pedido_id
        JOIN usuarios AS vendedor
          ON vendedor.id = COALESCE(cxc.vendedor_id, pe.vendedor_id)
        WHERE (pa.registrado_en AT TIME ZONE 'America/Lima')::date >= %s
          AND (pa.registrado_en AT TIME ZONE 'America/Lima')::date < %s
        """,
        (inicio, fin),
    )
    return {"total": _dinero(cursor.fetchone()[0])}


def _calcular_entregas_kpis(cursor):
    cursor.execute(
        """
        SELECT COUNT(*) FILTER (WHERE e.estado = 'PENDIENTE')
        FROM entregas AS e
        """
    )
    pendientes = cursor.fetchone()[0] or 0
    return {"pendientes": int(pendientes)}


def _calcular_inventario(cursor):
    filas = _stock_filas(cursor)
    return {
        "por_reponer": sum(1 for fila in filas if fila["estado"] == "REPONER"),
        "lotes_por_vencer": _contar_lotes_urgentes(cursor),
    }


def _stock_filas(cursor):
    cursor.execute(
        """
        SELECT v.producto_id, v.codigo, v.nombre, v.categoria,
               v.stock_minimo, v.stock_total_base, v.stock_vendible_base,
               COALESCE(ventas.cantidad_base, 0)
        FROM v_productos_stock AS v
        LEFT JOIN productos AS p ON p.id = v.producto_id
        LEFT JOIN LATERAL (
            SELECT COALESCE(SUM(dp.cantidad_base) FILTER (WHERE NOT dp.es_bonificacion), 0)
                       AS cantidad_base
            FROM detalle_pedidos AS dp
            INNER JOIN pedidos AS pe ON pe.id = dp.pedido_id
            WHERE dp.producto_id = v.producto_id
              AND pe.estado = ANY(%s)
              AND (COALESCE(pe.fecha_confirmacion, pe.fecha_creacion)
                   AT TIME ZONE 'America/Lima')::date >=
                  ((CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date - 29)
              AND (COALESCE(pe.fecha_confirmacion, pe.fecha_creacion)
                   AT TIME ZONE 'America/Lima')::date <=
                  (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date
        ) AS ventas ON TRUE
        WHERE v.activo = TRUE
        GROUP BY v.producto_id, v.codigo, v.nombre, v.categoria,
                 v.stock_minimo, v.stock_total_base, v.stock_vendible_base,
                 ventas.cantidad_base
        """,
        (list(ESTADOS_VENTA),),
    )
    filas = cursor.fetchall()
    presentaciones = _presentaciones_por_producto(cursor, [fila[0] for fila in filas])
    resultado = []
    for fila in filas:
        ventas_30 = int(fila[7] or 0)
        stock_vendible = int(fila[6] or 0)
        cobertura = (stock_vendible * 30 / ventas_30) if ventas_30 else None
        if stock_vendible <= 0:
            estado = "AGOTADO"
        elif stock_vendible <= int(fila[4] or 0):
            estado = "BAJO_MINIMO"
        elif cobertura is not None and cobertura < PLAZO_PROVEEDOR_DIAS:
            estado = "REPONER"
        else:
            estado = "OK"
        resultado.append(
            {
                "producto": fila[2],
                "stock_texto": _stock_comercial(fila[5], presentaciones[fila[0]])["texto"],
                "dias_cobertura": round(cobertura, 2) if cobertura is not None else None,
                "estado": estado,
            }
        )
    return resultado


def _filas_lotes(cursor):
    cursor.execute(
        """
        SELECT l.id, p.id, p.nombre, l.codigo_lote,
               l.fecha_vencimiento, l.cantidad_actual
        FROM lotes AS l
        INNER JOIN productos AS p ON p.id = l.producto_id
        WHERE l.cantidad_actual > 0
        ORDER BY l.fecha_vencimiento ASC, p.nombre ASC, l.id ASC
        """
    )
    filas = cursor.fetchall()
    presentaciones = _presentaciones_por_producto(cursor, [fila[1] for fila in filas])
    hoy = ahora_lima().date()
    resultado = []
    for fila in filas:
        if fila[4] is None:
            continue
        dias = (fila[4] - hoy).days
        estado = "VENCIDO" if dias < 0 else "POR_VENCER" if dias <= 30 else "VIGENTE"
        cantidad = _stock_comercial(fila[5], presentaciones[fila[1]])
        resultado.append(
            {
                "producto": fila[2],
                "lote": fila[3],
                "vence": fila[4].isoformat(),
                "dias": int(dias),
                "cantidad": cantidad["texto"],
                "estado": estado,
            }
        )
    return resultado


def _contar_lotes_urgentes(cursor):
    return sum(1 for fila in _filas_lotes(cursor) if fila["estado"] != "VIGENTE")


def _alertas_stock(cursor):
    filas = [fila for fila in _stock_filas(cursor) if fila["estado"] == "REPONER"]
    filas.sort(key=lambda fila: fila["dias_cobertura"] if fila["dias_cobertura"] is not None else float("inf"))
    return filas[:5]


def _alertas_lotes(cursor):
    filas = [fila for fila in _filas_lotes(cursor) if fila["estado"] != "VIGENTE"]
    filas.sort(key=lambda fila: (fila["dias"], fila["producto"], fila["lote"] or ""))
    return filas[:5]


def _alertas_deudas(cursor, hoy):
    cursor.execute(
        """
        SELECT c.nombre_negocio,
               SUM(cxc.saldo),
               MAX(GREATEST((%s - cxc.fecha_vencimiento), 0))
        FROM cuentas_por_cobrar AS cxc
        JOIN clientes AS c ON c.id = cxc.cliente_id
        WHERE cxc.estado = 'PENDIENTE'
          AND cxc.saldo > 0
          AND cxc.fecha_vencimiento < %s
        GROUP BY c.id, c.nombre_negocio
        ORDER BY SUM(cxc.saldo) DESC, MAX(cxc.fecha_vencimiento) ASC
        LIMIT 5
        """,
        (hoy, hoy),
    )
    return [
        {
            "cliente": fila[0],
            "saldo": _dinero(fila[1]),
            "dias_vencida": int(fila[2] or 0),
        }
        for fila in cursor.fetchall()
    ]


def _alertas_pagos_proveedores(cursor, hoy):
    limite = hoy + timedelta(days=DIAS_ALERTA_PAGO_PROVEEDOR)
    cursor.execute(
        """
        SELECT p.razon_social,
               c.serie || '-' || c.numero,
               cxp.saldo,
               cxp.fecha_vencimiento,
               CASE WHEN cxp.fecha_vencimiento < %s THEN 'VENCIDA'
                    ELSE 'POR_VENCER' END,
               CASE WHEN cxp.fecha_vencimiento < %s
                    THEN (%s - cxp.fecha_vencimiento)
                    ELSE NULL END,
               CASE WHEN cxp.fecha_vencimiento >= %s
                    THEN (cxp.fecha_vencimiento - %s)
                    ELSE NULL END
          FROM cuentas_por_pagar AS cxp
          INNER JOIN proveedores AS p ON p.id = cxp.proveedor_id
          INNER JOIN compras AS c ON c.id = cxp.compra_id
         WHERE cxp.estado = 'PENDIENTE'
           AND cxp.saldo > 0
           AND cxp.fecha_vencimiento <= %s
         ORDER BY cxp.fecha_vencimiento ASC, cxp.id ASC
         LIMIT 5
        """,
        (hoy, hoy, hoy, hoy, hoy, limite),
    )
    return [
        {
            "proveedor": fila[0],
            "documento": fila[1],
            "saldo": _dinero(fila[2]),
            "fecha_vencimiento": fila[3].isoformat(),
            "estado": fila[4],
            "dias_atraso": int(fila[5]) if fila[5] is not None else None,
            "dias_restantes": int(fila[6]) if fila[6] is not None else None,
        }
        for fila in cursor.fetchall()
    ]


def _operacion_entregas(cursor, hoy):
    fecha = "(COALESCE(e.fecha_hora_entrega, e.inicio_reparto_en) AT TIME ZONE 'America/Lima')::date"
    cursor.execute(
        f"""
        SELECT COUNT(*) FILTER (WHERE e.estado IN ('ENTREGADO', 'NO_ENTREGADO')),
               COUNT(*) FILTER (WHERE e.estado = 'PENDIENTE')
        FROM entregas AS e
        WHERE {fecha} = %s
        """,
        (hoy,),
    )
    resueltas, pendientes = cursor.fetchone()
    return {"resueltas": int(resueltas or 0), "pendientes": int(pendientes or 0)}


def _operacion_visitas(cursor, hoy):
    dia = DIAS[hoy.weekday()]
    cursor.execute(
        """
        SELECT COUNT(DISTINCT ac.cliente_id),
               COUNT(DISTINCT v.cliente_id) FILTER (WHERE v.id IS NOT NULL)
        FROM usuarios AS u
        LEFT JOIN asignaciones_clientes AS ac
          ON ac.vendedor_id = u.id
         AND ac.activo = TRUE
         AND ac.dia_visita = %s
        LEFT JOIN clientes AS c
          ON c.id = ac.cliente_id AND c.activo = TRUE
        LEFT JOIN visitas AS v
          ON v.vendedor_id = u.id
         AND v.cliente_id = c.id
         AND v.fecha = %s
        WHERE u.rol = 'VENDEDOR' AND u.activo = TRUE
        """,
        (dia, hoy),
    )
    programados, visitados = cursor.fetchone()
    programados = int(programados or 0)
    visitados = int(visitados or 0)
    return {
        "clientes_programados": programados,
        "visitados_validos": visitados,
        "cumplimiento_porcentual": round(visitados * 100 / programados, 2) if programados else 0.0,
    }


def _operacion_asistencia(cursor, hoy, ahora):
    cursor.execute(
        """
        SELECT cierra_en, cerrada_en
        FROM asistencia_ventanas
        WHERE fecha = %s
        ORDER BY id DESC
        LIMIT 1
        """,
        (hoy,),
    )
    fila_ventana = cursor.fetchone()
    cursor.execute(
        """
        SELECT COUNT(DISTINCT u.id),
               COUNT(DISTINCT a.usuario_id)
        FROM usuarios AS u
        LEFT JOIN asistencias AS a
          ON a.usuario_id = u.id
         AND a.fecha = %s
         AND a.tipo = 'ENTRADA'
        WHERE u.activo = TRUE
          AND u.rol IN ('VENDEDOR', 'REPARTIDOR')
        """,
        (hoy,),
    )
    total, presentes = cursor.fetchone()
    total = int(total or 0)
    presentes = int(presentes or 0)
    if fila_ventana is None:
        estado_ventana = "sin_abrir"
        cierra_en = None
        faltas = None
    else:
        cierra_lima = fila_ventana[0]
        if cierra_lima.tzinfo is None:
            cierra_lima = cierra_lima.replace(tzinfo=ZONA_LIMA)
        else:
            cierra_lima = cierra_lima.astimezone(ZONA_LIMA)
        ahora_lima = ahora
        if ahora_lima.tzinfo is None:
            ahora_lima = ahora_lima.replace(tzinfo=ZONA_LIMA)
        else:
            ahora_lima = ahora_lima.astimezone(ZONA_LIMA)
        cerrada = fila_ventana[1] is not None or ahora_lima >= cierra_lima
        estado_ventana = "cerrada" if cerrada else "abierta"
        cierra_en = cierra_lima.strftime("%H:%M")
        faltas = max(0, total - presentes) if cerrada else None
    return {
        "ventana": estado_ventana,
        "cierra_en": cierra_en,
        "presentes": presentes,
        "faltas": faltas,
        "total_trabajadores": total,
    }


@dashboard_resumen_bp.get("/api/dashboard/resumen")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def dashboard_resumen():
    inicio, fin, error = _meses(request.args.get("mes"))
    if error:
        return jsonify({"mensaje": error}), 400

    ahora = ahora_lima()
    hoy = ahora.date()
    anterior_inicio = _mes_anterior(inicio)
    errores = []

    kpis = {
        "ventas": _seguro(
            "kpis.ventas",
            lambda cursor: _calcular_ventas(cursor, inicio, fin, anterior_inicio),
            errores,
        ),
        "pedidos": _seguro(
            "kpis.pedidos",
            lambda cursor: _calcular_pedidos(cursor, inicio, fin),
            errores,
        ),
        "por_cobrar": _seguro(
            "kpis.por_cobrar",
            lambda cursor: _calcular_por_cobrar(cursor, hoy),
            errores,
        ),
        "cobrado_mes": _seguro(
            "kpis.cobrado_mes",
            lambda cursor: _calcular_cobrado_mes(cursor, inicio, fin),
            errores,
        ),
        "entregas": _seguro(
            "kpis.entregas",
            lambda cursor: _calcular_entregas_kpis(cursor),
            errores,
        ),
        "inventario": _seguro(
            "kpis.inventario",
            lambda cursor: _calcular_inventario(cursor),
            errores,
        ),
    }

    comercial = {
        "mejor_mes": _seguro(
            "comercial.mejor_mes",
            lambda cursor: _mejor_mes(cursor, _fecha_venta_sql("pe")),
            errores,
        ),
        "ranking_vendedores": _seguro(
            "comercial.ranking_vendedores",
            lambda cursor: _ranking(cursor, inicio, fin, _fecha_venta_sql("pe")),
            errores,
        ),
        "top_productos": _seguro(
            "comercial.top_productos",
            lambda cursor: _top_productos(cursor, inicio, fin, _fecha_venta_sql("pe")),
            errores,
        ),
        "por_dia": _seguro(
            "comercial.por_dia",
            lambda cursor: _por_dia(cursor, inicio, fin, _fecha_venta_sql("pe")),
            errores,
        ),
    }

    operacion_hoy = {
        "asistencia": _seguro(
            "operacion_hoy.asistencia",
            lambda cursor: _operacion_asistencia(cursor, hoy, ahora),
            errores,
        ),
        "visitas": _seguro(
            "operacion_hoy.visitas",
            lambda cursor: _operacion_visitas(cursor, hoy),
            errores,
        ),
        "entregas": _seguro(
            "operacion_hoy.entregas",
            lambda cursor: _operacion_entregas(cursor, hoy),
            errores,
        ),
    }

    alertas = {
        "stock_por_reponer": _seguro(
            "alertas.stock_por_reponer",
            lambda cursor: _alertas_stock(cursor),
            errores,
        ),
        "lotes_por_vencer": _seguro(
            "alertas.lotes_por_vencer",
            lambda cursor: _alertas_lotes(cursor),
            errores,
        ),
        "deudas_vencidas": _seguro(
            "alertas.deudas_vencidas",
            lambda cursor: _alertas_deudas(cursor, hoy),
            errores,
        ),
        "pagos_proveedores": _seguro(
            "alertas.pagos_proveedores",
            lambda cursor: _alertas_pagos_proveedores(cursor, hoy),
            errores,
        ),
    }

    respuesta = {
        "mes": inicio.strftime("%Y-%m"),
        "generado_en": ahora.isoformat(),
        "kpis": kpis,
        "comercial": comercial,
        "operacion_hoy": operacion_hoy,
        "alertas": alertas,
        "errores": errores,
    }
    return jsonify(respuesta)
