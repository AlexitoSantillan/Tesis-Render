"""Reportes de gestión construidos sobre las reglas comerciales vigentes."""

from datetime import date, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo
from collections import defaultdict

import psycopg2
from flask import Blueprint, current_app, jsonify, request

from database import get_connection
from services.ventas_reglas import ESTADOS_VENTA
from utils.decorators import requiere_rol, requiere_token
from utils.stock_utils import calcular_stock_comercial
from utils.tiempo import ahora_lima
from services.reportes_export import exportar_reporte, validar_formato
from services.reportes_pdf import exportar_pdf


reportes_bp = Blueprint("reportes", __name__)
_CONDICIONES_PAGO = {"CONTADO", "CREDITO"}
_TIPOS_PRECIO = {"MENOR", "MAYOR"}
PLAZO_PROVEEDOR_DIAS = 6


def _formato_o_error():
    return validar_formato(request.args.get("formato", "json"))


def _limite_exportacion(filtros, formato):
    if formato != "json":
        filtros["pagina"] = 1
        filtros["limite"] = 2_000 if formato == "pdf" else 50_000


_COLUMNAS_EXPORT = {
    "ventas": [("Pedido", "pedido_id", "texto"), ("Fecha", "fecha", "fecha"), ("Cliente", "cliente", "texto"), ("Vendedor", "vendedor", "texto"), ("Estado", "estado", "texto"), ("Origen", "origen", "texto"), ("Condición de pago", "condicion_pago", "texto"), ("Tipo de precio", "tipo_precio", "texto"), ("Total", "total", "importe")],
    "ventas_por_vendedor": [("Vendedor", "vendedor", "texto"), ("Pedidos", "pedidos", "entero"), ("Clientes atendidos", "clientes_atendidos", "entero"), ("Total vendido", "total_vendido", "importe"), ("Promedio por pedido", "promedio_por_pedido", "importe"), ("Total contado", "total_contado", "importe"), ("Total crédito", "total_credito", "importe")],
    "ventas_por_producto": [("Producto", "producto", "texto"), ("Código", "codigo", "texto"), ("Presentación", "presentacion", "texto"), ("Cantidad vendida", "cantidad_vendida", "entero"), ("Unidades base", "unidades_base", "entero"), ("Total vendido", "total_vendido", "importe"), ("Total menor", "total_menor", "importe"), ("Total mayor", "total_mayor", "importe"), ("Cantidad bonificada", "cantidad_bonificada", "entero")],
    "stock": [("Código", "codigo", "texto"), ("Producto", "nombre", "texto"), ("Categoría", "categoria", "texto"), ("Stock comercial", "stock_comercial.texto", "texto"), ("Stock mínimo", "stock_minimo", "entero"), ("Estado", "estado", "texto"), ("Ventas últimos 30 días", "ventas_ultimos_30_dias", "entero"), ("Días de cobertura", "dias_cobertura", "decimal")],
    "lotes_por_vencer": [("Producto", "producto", "texto"), ("Código de lote", "codigo_lote", "texto"), ("Fecha de vencimiento", "fecha_vencimiento", "fecha"), ("Días para vencer", "dias_para_vencer", "entero"), ("Cantidad comercial", "cantidad.texto", "texto"), ("Estado", "estado", "texto")],
    "cobranza_deudas": [("Cliente", "cliente.nombre_negocio", "texto"), ("Vendedor", "vendedor.nombre", "texto"), ("Deuda total", "deuda_total", "importe"), ("Deuda vencida", "deuda_vencida", "importe"), ("Días de atraso máximo", "dias_atraso_maximo", "entero"), ("Última cobranza", "ultima_cobranza", "fecha"), ("Pagos por verificar", "pagos_por_verificar", "entero")],
    "cobranza_cobros": [("Fecha", "fecha", "fecha"), ("Cliente", "cliente.nombre_negocio", "texto"), ("Vendedor", "vendedor.nombre", "texto"), ("Pedido", "pedido_id", "entero"), ("Monto", "monto", "importe"), ("Método", "metodo", "texto"), ("Contexto", "contexto", "texto"), ("Estado de verificación", "estado_verificacion", "texto")],
    "entregas_por_repartidor": [("Repartidor", "repartidor.nombre", "texto"), ("Asignadas", "entregas_asignadas", "entero"), ("Entregadas", "entregadas", "entero"), ("No entregadas", "no_entregadas", "entero"), ("Pendientes", "pendientes", "entero"), ("Tasa sobre resueltas (%)", "tasa_entregas_exitosas", "decimal"), ("Total entregado", "total_entregado", "importe"), ("Cobrado contado", "cobrado_contado", "importe"), ("Crédito generado", "credito_generado", "importe")],
    "entregas": [("Fecha", "fecha", "fecha"), ("Pedido", "pedido_id", "entero"), ("Cliente", "cliente.nombre_negocio", "texto"), ("Vendedor", "vendedor.nombre", "texto"), ("Repartidor", "repartidor.nombre", "texto"), ("Estado", "estado", "texto"), ("Motivo", "motivo", "texto"), ("Receptor", "recibio", "texto"), ("Nombre del receptor", "receptor_nombre", "texto"), ("Relación del receptor", "receptor_relacion", "texto"), ("Total pedido", "total_pedido", "importe"), ("Total entregado", "total_entregado", "importe"), ("Rechazo comercial", "cantidad_rechazada", "texto"), ("Saldo al firmar", "saldo_al_firmar", "importe"), ("Devolución", "devolucion", "texto")],
    "visitas": [("Fecha y hora", "fecha_hora", "fecha"), ("Vendedor", "vendedor.nombre", "texto"), ("Cliente", "cliente.nombre_negocio", "texto"), ("Tipo", "tipo", "texto"), ("Permanencia (segundos)", "permanencia_segundos", "entero"), ("Terminó en pedido", "termino_en_pedido", "texto")],
    "clientes_dia": [("Fecha", "fecha", "fecha"), ("Clientes registrados", "clientes_registrados", "entero"), ("Acumulado", "acumulado", "entero")],
    "clientes_semana": [("Semana desde", "semana_desde", "fecha"), ("Semana hasta", "semana_hasta", "fecha"), ("Clientes registrados", "clientes_registrados", "entero"), ("Acumulado", "acumulado", "entero")],
    "clientes_vendedor": [("Vendedor", "vendedor", "texto"), ("Total clientes", "total_clientes", "entero"), ("Lunes", "LUNES", "entero"), ("Martes", "MARTES", "entero"), ("Miércoles", "MIERCOLES", "entero"), ("Jueves", "JUEVES", "entero"), ("Viernes", "VIERNES", "entero"), ("Sábado", "SABADO", "entero"), ("Domingo", "DOMINGO", "entero"), ("Activos", "activos", "entero"), ("Desactivados", "desactivados", "entero")],
    "clientes_ruta": [("Zona", "zona", "texto"), ("Ruta", "ruta", "texto"), ("Vendedor", "vendedor", "texto"), ("Día de visita", "dia_visita", "texto"), ("Clientes", "cantidad_clientes", "entero")],
}


def _exportar(slug, titulo, formato, payload, total=None):
    if formato == "json":
        return None
    items = payload.get("items", [])
    maximo = 2_000 if formato == "pdf" else 50_000
    if total is not None and total > maximo:
        sugerencia = "Acota las fechas o descarga el Excel." if formato == "pdf" else "Acota las fechas o aplica más filtros."
        return jsonify({"mensaje": f"La exportación supera {maximo:,} filas. {sugerencia}"}), 413
    if formato == "pdf":
        usuario_id = getattr(request, "usuario_actual", {}).get("usuario_id")
        nombre_usuario = "usuario autenticado"
        filtros_pdf = dict(payload.get("filtros", {}))
        conexion = None
        try:
            conexion = get_connection()
            with conexion.cursor() as cursor:
                cursor.execute("SELECT nombre FROM usuarios WHERE id = %s", (usuario_id,))
                fila = cursor.fetchone()
                if fila and fila[0]:
                    nombre_usuario = fila[0]
                for clave in ("vendedor_id", "repartidor_id"):
                    valor = filtros_pdf.get(clave)
                    if valor not in (None, ""):
                        cursor.execute("SELECT nombre FROM usuarios WHERE id = %s", (valor,))
                        nombre = cursor.fetchone()
                        if nombre and nombre[0]:
                            filtros_pdf[clave] = nombre[0]
        except (ConnectionError, psycopg2.Error):
            current_app.logger.warning("No se pudo obtener el nombre del usuario para el PDF")
        finally:
            if conexion is not None:
                conexion.close()
        return exportar_pdf(slug, titulo, filtros_pdf, items,
                            _COLUMNAS_EXPORT[slug], payload.get("resumen"), nombre_usuario)
    return exportar_reporte(slug, titulo, formato, payload.get("filtros", {}), items, _COLUMNAS_EXPORT[slug], payload.get("resumen"))


def _dinero(valor):
    """Serializa importes con exactamente dos decimales."""
    # Igual que services.asistente_tools._numero_soles: ROUND_HALF_EVEN.
    return float(Decimal(valor or 0).quantize(Decimal("0.01")))


def _fecha_lima_iso(valor):
    """Devuelve la fecha de venta con el offset de Lima para el cliente web."""
    if valor is None:
        return None
    if valor.tzinfo is None:
        valor = valor.replace(tzinfo=ZoneInfo("America/Lima"))
    else:
        valor = valor.astimezone(ZoneInfo("America/Lima"))
    return valor.isoformat()


def _mensaje_error(respuesta, defecto):
    return jsonify({"mensaje": defecto}), respuesta


def _parsear_filtros(permitir_cliente=True):
    """Valida los filtros comunes sin consultar ni modificar la base."""
    desde_texto = request.args.get("desde")
    hasta_texto = request.args.get("hasta")
    try:
        desde = date.fromisoformat(desde_texto) if desde_texto else None
        hasta = date.fromisoformat(hasta_texto) if hasta_texto else None
    except ValueError:
        return None, "desde y hasta deben tener formato YYYY-MM-DD"
    if desde and hasta and desde > hasta:
        return None, "desde no puede ser mayor que hasta"

    vendedor_texto = request.args.get("vendedor_id")
    vendedor_id = None
    if vendedor_texto not in (None, ""):
        try:
            vendedor_id = int(vendedor_texto)
        except (TypeError, ValueError):
            return None, "vendedor_id debe ser un entero positivo"
        if vendedor_id <= 0:
            return None, "vendedor_id debe ser un entero positivo"

    condicion_pago = request.args.get("condicion_pago")
    if condicion_pago not in (None, "") and condicion_pago not in _CONDICIONES_PAGO:
        return None, "condicion_pago debe ser CONTADO o CREDITO"
    tipo_precio = request.args.get("tipo_precio")
    if tipo_precio not in (None, "") and tipo_precio not in _TIPOS_PRECIO:
        return None, "tipo_precio debe ser MENOR o MAYOR"
    origen = request.args.get("origen")
    if origen not in (None, "") and origen not in {"MANUAL", "OCR"}:
        return None, "origen debe ser MANUAL u OCR"

    cliente = request.args.get("cliente", "").strip()
    if permitir_cliente and len(cliente) > 100:
        return None, "cliente no puede superar 100 caracteres"
    if not permitir_cliente:
        cliente = ""

    try:
        limite = int(request.args.get("limite", "20"))
        pagina = int(request.args.get("pagina", "1"))
    except (TypeError, ValueError):
        return None, "pagina y limite deben ser números válidos"
    if pagina < 1 or not 1 <= limite <= 100:
        return None, "pagina debe ser mayor o igual a 1 y limite debe estar entre 1 y 100"

    return {
        "desde": desde,
        "hasta": hasta,
        "vendedor_id": vendedor_id,
        "condicion_pago": condicion_pago or None,
        "tipo_precio": tipo_precio or None,
        "origen": origen or None,
        "cliente": cliente,
        "pagina": pagina,
        "limite": limite,
    }, None


def _where_ventas(filtros, alias="pe", incluir_cliente=True):
    """Construye el mismo criterio de fecha de venta usado por el asistente."""
    fecha_venta = (
        f"(COALESCE({alias}.fecha_confirmacion, {alias}.fecha_creacion) "
        "AT TIME ZONE 'America/Lima')"
    )
    condiciones = [f"{alias}.estado = ANY(%s)"]
    parametros = [list(ESTADOS_VENTA)]
    if filtros["desde"]:
        condiciones.append(f"{fecha_venta}::date >= %s")
        parametros.append(filtros["desde"])
    if filtros["hasta"]:
        condiciones.append(f"{fecha_venta}::date <= %s")
        parametros.append(filtros["hasta"])
    if filtros["vendedor_id"] is not None:
        condiciones.append(f"{alias}.vendedor_id = %s")
        parametros.append(filtros["vendedor_id"])
    if filtros["condicion_pago"]:
        condiciones.append(f"{alias}.condicion_pago = %s")
        parametros.append(filtros["condicion_pago"])
    if filtros["tipo_precio"]:
        condiciones.append(f"{alias}.tipo_precio = %s")
        parametros.append(filtros["tipo_precio"])
    if filtros["origen"]:
        condiciones.append(f"{alias}.origen = %s")
        parametros.append(filtros["origen"])
    if incluir_cliente and filtros["cliente"]:
        condiciones.append(
            "(c.nombre_negocio ILIKE %s OR c.representante ILIKE %s "
            "OR c.telefono ILIKE %s)"
        )
        patron = f"%{filtros['cliente']}%"
        parametros.extend((patron, patron, patron))
    return " AND ".join(condiciones), parametros, fecha_venta


def _respuesta_paginada(payload, total, filtros):
    respuesta = jsonify(payload)
    respuesta.headers["X-Total-Resultados"] = str(total)
    respuesta.headers["X-Pagina"] = str(filtros["pagina"])
    respuesta.headers["X-Limite"] = str(filtros["limite"])
    return respuesta


def _presentaciones_por_producto(cursor, producto_ids):
    """Carga una sola vez las presentaciones necesarias para formatear stock."""
    resultado = defaultdict(list)
    ids = [int(producto_id) for producto_id in producto_ids if producto_id is not None]
    if not ids:
        return resultado
    cursor.execute(
        """
        SELECT pp.producto_id, pp.presentacion_id, pr.codigo, pr.nombre,
               pp.equivalencia, pp.vendible, pp.activo, pr.es_armada
        FROM producto_presentaciones AS pp
        INNER JOIN presentaciones AS pr ON pr.id = pp.presentacion_id
        WHERE pp.producto_id = ANY(%s)
        ORDER BY pp.producto_id, pp.equivalencia DESC, pr.orden ASC
        """,
        (ids,),
    )
    for fila in cursor.fetchall():
        resultado[fila[0]].append({
            "presentacion_id": fila[1], "codigo": fila[2], "nombre": fila[3],
            "equivalencia": fila[4], "vendible": fila[5], "activo": fila[6],
            "es_armada": fila[7],
        })
    return resultado


def _stock_comercial(total_base, presentaciones):
    desglose = calcular_stock_comercial(int(total_base or 0), presentaciones)
    return {
        "unidades_base": int(total_base or 0),
        "texto": desglose["texto"],
        "desglose": desglose["desglose"],
        "sobrante_interno": desglose["sobrante_interno"],
    }


def _rechazo_comercial(total_base, presentaciones):
    """Representación pública del rechazo, solo en presentaciones comerciales."""
    desglose = calcular_stock_comercial(int(total_base or 0), presentaciones)
    return {"texto": desglose["texto"], "desglose": desglose["desglose"]}


@reportes_bp.get("/api/reportes/ventas")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def reporte_ventas():
    formato, error_respuesta, error_status = _formato_o_error()
    if error_respuesta:
        return error_respuesta, error_status
    filtros, error = _parsear_filtros()
    if error:
        return _mensaje_error(400, error)
    _limite_exportacion(filtros, formato)

    where, parametros, fecha_venta = _where_ventas(filtros)
    offset = (filtros["pagina"] - 1) * filtros["limite"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            base = (
                " FROM pedidos AS pe "
                "JOIN clientes AS c ON c.id = pe.cliente_id "
                "JOIN usuarios AS u ON u.id = pe.vendedor_id "
                f"WHERE {where}"
            )
            cursor.execute("SELECT COUNT(*)" + base, parametros)
            total_resultados = cursor.fetchone()[0]

            cursor.execute(
                """
                SELECT pe.id, """ + fecha_venta + """, c.nombre_negocio,
                       u.nombre, pe.estado, pe.origen, pe.condicion_pago,
                       pe.tipo_precio, pe.total
                """ + base +
                " ORDER BY " + fecha_venta + " DESC, pe.id DESC LIMIT %s OFFSET %s",
                [*parametros, filtros["limite"], offset],
            )
            items = [
                {
                    "pedido": fila[0],
                    "pedido_id": fila[0],
                    "fecha": _fecha_lima_iso(fila[1]),
                    "cliente": fila[2],
                    "vendedor": fila[3],
                    "estado": fila[4],
                    "origen": fila[5],
                    "condicion_pago": fila[6],
                    "tipo_precio": fila[7],
                    "total": _dinero(fila[8]),
                }
                for fila in cursor.fetchall()
            ]

            cursor.execute(
                """
                SELECT COALESCE(SUM(pe.total), 0), COUNT(*),
                       COALESCE(AVG(pe.total), 0),
                       COALESCE(SUM(pe.total) FILTER (WHERE pe.condicion_pago = 'CONTADO'), 0),
                       COALESCE(SUM(pe.total) FILTER (WHERE pe.condicion_pago = 'CREDITO'), 0),
                       COALESCE(SUM(pe.total) FILTER (WHERE pe.tipo_precio = 'MENOR'), 0),
                       COALESCE(SUM(pe.total) FILTER (WHERE pe.tipo_precio = 'MAYOR'), 0)
                """ + base,
                parametros,
            )
            venta_total, cantidad, ticket, contado, credito, menor, mayor = cursor.fetchone()
    except (ConnectionError, psycopg2.Error):
        current_app.logger.exception("Error al generar reporte de ventas")
        return _mensaje_error(500, "Error interno del servidor")
    finally:
        if conexion is not None:
            conexion.close()

    payload = {
            "items": items,
            "resumen": {
                "venta_total": _dinero(venta_total),
                "cantidad_pedidos": cantidad,
                "ticket_promedio": _dinero(ticket),
                "total_contado": _dinero(contado),
                "total_credito": _dinero(credito),
                "total_menor": _dinero(menor),
                "total_mayor": _dinero(mayor),
            },
            "filtros": {
                "desde": filtros["desde"].isoformat() if filtros["desde"] else None,
                "hasta": filtros["hasta"].isoformat() if filtros["hasta"] else None,
                "vendedor_id": filtros["vendedor_id"],
                "condicion_pago": filtros["condicion_pago"],
                "tipo_precio": filtros["tipo_precio"],
                "origen": filtros["origen"],
                "cliente": filtros["cliente"],
            },
            "paginacion": {"pagina": filtros["pagina"], "limite": filtros["limite"]},
        }
    exportado = _exportar("ventas", "Ventas", formato, payload, total_resultados)
    if exportado is not None:
        return exportado
    return _respuesta_paginada(payload, total_resultados, filtros)


@reportes_bp.get("/api/reportes/ventas-por-vendedor")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def reporte_ventas_por_vendedor():
    formato, error_respuesta, error_status = _formato_o_error()
    if error_respuesta:
        return error_respuesta, error_status
    filtros, error = _parsear_filtros(permitir_cliente=False)
    if error:
        return _mensaje_error(400, error)
    _limite_exportacion(filtros, formato)

    where, parametros, _ = _where_ventas(filtros)
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT u.id, u.nombre, COUNT(pe.id), COUNT(DISTINCT pe.cliente_id),
                       COALESCE(SUM(pe.total), 0), COALESCE(AVG(pe.total), 0),
                       COALESCE(SUM(pe.total) FILTER (WHERE pe.condicion_pago = 'CONTADO'), 0),
                       COALESCE(SUM(pe.total) FILTER (WHERE pe.condicion_pago = 'CREDITO'), 0)
                FROM usuarios AS u
                LEFT JOIN pedidos AS pe
                  ON pe.vendedor_id = u.id AND """ + where + """
                WHERE u.rol = 'VENDEDOR' AND u.activo = TRUE
                GROUP BY u.id, u.nombre
                ORDER BY COALESCE(SUM(pe.total), 0) DESC, u.nombre ASC
                """,
                parametros,
            )
            filas = cursor.fetchall()
    except (ConnectionError, psycopg2.Error):
        current_app.logger.exception("Error al generar ventas por vendedor")
        return _mensaje_error(500, "Error interno del servidor")
    finally:
        if conexion is not None:
            conexion.close()

    items = [
        {
            "vendedor_id": fila[0],
            "vendedor": fila[1],
            "pedidos": fila[2],
            "clientes_atendidos": fila[3],
            "total_vendido": _dinero(fila[4]),
            "promedio_por_pedido": _dinero(fila[5]),
            "total_contado": _dinero(fila[6]),
            "total_credito": _dinero(fila[7]),
        }
        for fila in filas
    ]
    payload = {"items": items, "filtros": {
        "desde": filtros["desde"].isoformat() if filtros["desde"] else None,
        "hasta": filtros["hasta"].isoformat() if filtros["hasta"] else None,
        "vendedor_id": filtros["vendedor_id"],
    }}
    exportado = _exportar("ventas_por_vendedor", "Ventas por vendedor", formato, payload, len(items))
    return exportado if exportado is not None else jsonify(payload)


@reportes_bp.get("/api/reportes/ventas-por-producto")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def reporte_ventas_por_producto():
    formato, error_respuesta, error_status = _formato_o_error()
    if error_respuesta:
        return error_respuesta, error_status
    filtros, error = _parsear_filtros(permitir_cliente=False)
    if error:
        return _mensaje_error(400, error)
    _limite_exportacion(filtros, formato)
    producto_texto = request.args.get("producto", "").strip()
    if len(producto_texto) > 100:
        return _mensaje_error(400, "producto no puede superar 100 caracteres")
    filtros["producto"] = producto_texto

    where, parametros, _ = _where_ventas(filtros, alias="pe", incluir_cliente=False)
    if producto_texto:
        where += " AND (pr.nombre ILIKE %s OR pr.codigo ILIKE %s)"
        patron = f"%{producto_texto}%"
        parametros.extend((patron, patron))

    base = (
        " FROM detalle_pedidos AS dp "
        "INNER JOIN pedidos AS pe ON pe.id = dp.pedido_id "
        "INNER JOIN productos AS pr ON pr.id = dp.producto_id "
        "INNER JOIN presentaciones AS pa ON pa.id = dp.presentacion_id "
        f"WHERE {where}"
    )
    agrupado = (
        "SELECT pr.id AS producto_id, pr.codigo, pr.nombre, pa.id AS presentacion_id, "
        "pa.codigo AS presentacion_codigo, pa.nombre AS presentacion, "
        "COALESCE(SUM(dp.cantidad) FILTER (WHERE NOT dp.es_bonificacion), 0), "
        "COALESCE(SUM(dp.cantidad_base) FILTER (WHERE NOT dp.es_bonificacion), 0), "
        "COALESCE(SUM(dp.subtotal) FILTER (WHERE NOT dp.es_bonificacion), 0), "
        "COALESCE(SUM(dp.subtotal) FILTER (WHERE NOT dp.es_bonificacion AND pe.tipo_precio = 'MENOR'), 0), "
        "COALESCE(SUM(dp.subtotal) FILTER (WHERE NOT dp.es_bonificacion AND pe.tipo_precio = 'MAYOR'), 0), "
        "COALESCE(SUM(dp.cantidad) FILTER (WHERE dp.es_bonificacion), 0), "
        "COALESCE(SUM(dp.cantidad_base) FILTER (WHERE dp.es_bonificacion), 0) "
        + base
        + " GROUP BY pr.id, pr.codigo, pr.nombre, pa.id, pa.codigo, pa.nombre"
    )
    offset = (filtros["pagina"] - 1) * filtros["limite"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM (" + agrupado + ") AS grupos", parametros)
            total_resultados = cursor.fetchone()[0]
            cursor.execute(
                agrupado
                + " ORDER BY SUM(dp.cantidad_base) FILTER (WHERE NOT dp.es_bonificacion) DESC, "
                  "pr.nombre ASC, pa.nombre ASC LIMIT %s OFFSET %s",
                [*parametros, filtros["limite"], offset],
            )
            items = []
            for fila in cursor.fetchall():
                items.append({
                    "producto_id": fila[0], "codigo": fila[1], "producto": fila[2],
                    "presentacion_id": fila[3], "presentacion_codigo": fila[4],
                    "presentacion": fila[5], "cantidad_vendida": fila[6],
                    "unidades_base": fila[7], "total_vendido": _dinero(fila[8]),
                    "total_menor": _dinero(fila[9]), "total_mayor": _dinero(fila[10]),
                    "cantidad_bonificada": fila[11],
                    "unidades_base_bonificadas": fila[12],
                })
            cursor.execute(
                "SELECT COALESCE(SUM(dp.subtotal) FILTER (WHERE NOT dp.es_bonificacion), 0), "
                "COUNT(DISTINCT pr.id)" + base,
                parametros,
            )
            total_vendido, productos_distintos = cursor.fetchone()
            cursor.execute(
                "SELECT pr.id, pr.nombre, COALESCE(SUM(dp.cantidad_base), 0)" + base
                + " AND NOT dp.es_bonificacion GROUP BY pr.id, pr.nombre "
                  "ORDER BY SUM(dp.cantidad_base) DESC, pr.nombre ASC LIMIT 1",
                parametros,
            )
            mas_vendido = cursor.fetchone()
    except (ConnectionError, psycopg2.Error):
        current_app.logger.exception("Error al generar ventas por producto")
        return _mensaje_error(500, "Error interno del servidor")
    finally:
        if conexion is not None:
            conexion.close()

    payload = {
            "items": items,
            "resumen": {
                "total_vendido": _dinero(total_vendido),
                "productos_distintos": productos_distintos,
                "producto_mas_vendido": (
                    {"producto_id": mas_vendido[0], "producto": mas_vendido[1],
                     "unidades_base": mas_vendido[2]}
                    if mas_vendido else None
                ),
            },
            "filtros": {
                "desde": filtros["desde"].isoformat() if filtros["desde"] else None,
                "hasta": filtros["hasta"].isoformat() if filtros["hasta"] else None,
                "vendedor_id": filtros["vendedor_id"],
                "tipo_precio": filtros["tipo_precio"],
                "producto": producto_texto,
            },
            "paginacion": {"pagina": filtros["pagina"], "limite": filtros["limite"]},
        }
    exportado = _exportar("ventas_por_producto", "Ventas por producto", formato, payload, total_resultados)
    if exportado is not None:
        return exportado
    return _respuesta_paginada(payload, total_resultados, filtros)


def _parsear_filtros_stock():
    estado = request.args.get("estado", "").strip().upper()
    estados = {"AGOTADO", "BAJO_MINIMO", "REPONER", "OK"}
    if estado and estado not in estados:
        return None, "estado debe ser AGOTADO, BAJO_MINIMO, REPONER u OK"
    categoria = request.args.get("categoria", "").strip()
    texto = request.args.get("q", "").strip()
    if len(categoria) > 100 or len(texto) > 100:
        return None, "categoria y q no pueden superar 100 caracteres"
    try:
        limite = int(request.args.get("limite", "20"))
        pagina = int(request.args.get("pagina", "1"))
    except (TypeError, ValueError):
        return None, "pagina y limite deben ser números válidos"
    if pagina < 1 or not 1 <= limite <= 100:
        return None, "pagina debe ser mayor o igual a 1 y limite debe estar entre 1 y 100"
    return {
        "estado": estado or None, "categoria": categoria, "q": texto,
        "pagina": pagina, "limite": limite,
    }, None


@reportes_bp.get("/api/reportes/stock")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def reporte_stock():
    formato, error_respuesta, error_status = _formato_o_error()
    if error_respuesta:
        return error_respuesta, error_status
    filtros, error = _parsear_filtros_stock()
    if error:
        return _mensaje_error(400, error)
    _limite_exportacion(filtros, formato)
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT v.producto_id, v.codigo, v.nombre, v.categoria,
                       v.stock_minimo, v.stock_total_base, v.stock_vendible_base,
                       COALESCE(ventas.cantidad_base, 0),
                       COALESCE(ventas.pedidos, 0)
                FROM v_productos_stock AS v
                LEFT JOIN productos AS p ON p.id = v.producto_id
                LEFT JOIN LATERAL (
                    SELECT COALESCE(SUM(dp.cantidad_base) FILTER (WHERE NOT dp.es_bonificacion), 0) AS cantidad_base,
                           COUNT(DISTINCT pe.id) FILTER (WHERE NOT dp.es_bonificacion) AS pedidos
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
                         ventas.cantidad_base, ventas.pedidos
                ORDER BY v.nombre, v.producto_id
                """,
                (list(ESTADOS_VENTA),),
            )
            filas = cursor.fetchall()
            presentaciones = _presentaciones_por_producto(cursor, [fila[0] for fila in filas])
            items = []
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
                if filtros["estado"] and estado != filtros["estado"]:
                    continue
                if filtros["categoria"] and (fila[3] or "").lower() != filtros["categoria"].lower():
                    continue
                if filtros["q"] and filtros["q"].lower() not in f"{fila[1] or ''} {fila[2] or ''}".lower():
                    continue
                cursor.execute(
                    """
                    SELECT l.codigo_lote, l.fecha_vencimiento, l.cantidad_actual
                    FROM lotes AS l
                    WHERE l.producto_id = %s AND l.cantidad_actual > 0
                    ORDER BY l.fecha_vencimiento NULLS LAST, l.id
                    LIMIT 1
                    """,
                    (fila[0],),
                )
                lote = cursor.fetchone()
                items.append({
                    "producto_id": fila[0], "codigo": fila[1], "nombre": fila[2],
                    "categoria": fila[3], "stock_comercial": _stock_comercial(fila[5], presentaciones[fila[0]]),
                    "stock_vendible_base": stock_vendible,
                    "stock_minimo": int(fila[4] or 0), "estado": estado,
                    "lote_proximo_vencimiento": (
                        {"codigo_lote": lote[0], "fecha_vencimiento": lote[1].isoformat(),
                         "cantidad_actual": lote[2]}
                        if lote else None
                    ),
                    "ventas_ultimos_30_dias": ventas_30,
                    "dias_cobertura": round(cobertura, 2) if cobertura is not None else None,
                })
    except (ConnectionError, psycopg2.Error):
        current_app.logger.exception("Error al generar reporte de stock")
        return _mensaje_error(500, "Error interno del servidor")
    finally:
        if conexion is not None:
            conexion.close()

    total_resultados = len(items)
    offset = (filtros["pagina"] - 1) * filtros["limite"]
    pagina_items = items[offset:offset + filtros["limite"]]
    resumen = {
        "productos": total_resultados,
        "agotados": sum(1 for item in items if item["estado"] == "AGOTADO"),
        "bajo_minimo": sum(1 for item in items if item["estado"] == "BAJO_MINIMO"),
        "a_reponer": sum(1 for item in items if item["estado"] == "REPONER"),
    }
    payload = {"items": pagina_items, "resumen": resumen,
               "filtros": filtros,
               "paginacion": {"pagina": filtros["pagina"], "limite": filtros["limite"]}}
    exportado = _exportar("stock", "Stock actual", formato, {**payload, "items": items}, total_resultados)
    if exportado is not None:
        return exportado
    return _respuesta_paginada(payload, total_resultados, filtros)


def _parsear_dias_vencer():
    try:
        dias = int(request.args.get("dias", "30"))
    except (TypeError, ValueError):
        return None, "dias debe ser un número entero entre 0 y 365"
    if not 0 <= dias <= 365:
        return None, "dias debe estar entre 0 y 365"
    return dias, None


@reportes_bp.get("/api/reportes/lotes-por-vencer")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def reporte_lotes_por_vencer():
    formato, error_respuesta, error_status = _formato_o_error()
    if error_respuesta:
        return error_respuesta, error_status
    dias, error = _parsear_dias_vencer()
    if error:
        return _mensaje_error(400, error)
    try:
        limite = int(request.args.get("limite", "20"))
        pagina = int(request.args.get("pagina", "1"))
    except (TypeError, ValueError):
        return _mensaje_error(400, "pagina y limite deben ser números válidos")
    if pagina < 1 or not 1 <= limite <= 100:
        return _mensaje_error(400, "pagina debe ser mayor o igual a 1 y limite debe estar entre 1 y 100")
    if formato != "json":
        pagina, limite = 1, 50_000
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT l.id, p.id, p.codigo, p.nombre, l.codigo_lote,
                       l.fecha_vencimiento, l.cantidad_actual
                FROM lotes AS l
                INNER JOIN productos AS p ON p.id = l.producto_id
                WHERE l.cantidad_actual > 0
                ORDER BY l.fecha_vencimiento ASC, p.nombre ASC, l.id ASC
                """,
                (),
            )
            filas = cursor.fetchall()
            presentaciones = _presentaciones_por_producto(cursor, [fila[1] for fila in filas])
            hoy = ahora_lima().date()
            items = []
            for fila in filas:
                dias_para_vencer = (fila[5] - hoy).days
                if dias_para_vencer < 0:
                    estado = "VENCIDO"
                elif dias_para_vencer <= dias:
                    estado = "POR_VENCER"
                else:
                    estado = "VIGENTE"
                items.append({
                    "lote_id": fila[0], "producto_id": fila[1], "codigo": fila[2],
                    "producto": fila[3], "codigo_lote": fila[4],
                    "fecha_vencimiento": fila[5].isoformat(),
                    "dias_para_vencer": dias_para_vencer,
                    "cantidad": _stock_comercial(fila[6], presentaciones[fila[1]]),
                    "estado": estado,
                })
    except (ConnectionError, psycopg2.Error):
        current_app.logger.exception("Error al generar lotes por vencer")
        return _mensaje_error(500, "Error interno del servidor")
    finally:
        if conexion is not None:
            conexion.close()

    items_total = len(items)
    offset = (pagina - 1) * limite
    payload = {
        "items": items[offset:offset + limite],
        "resumen": {
            "vencidos": sum(1 for item in items if item["estado"] == "VENCIDO"),
            "por_vencer": sum(
                1 for item in items if item["estado"] == "POR_VENCER"
            ),
            "total_cajas_afectadas": _dinero(sum(
                (item["cantidad"]["unidades_base"] / max(
                    next((int(p["equivalencia"]) for p in presentaciones[item["producto_id"]]
                         if p.get("codigo") == "CJA"), 1), 1
                )) for item in items if item["estado"] != "VIGENTE"
            )),
        },
        "filtros": {"dias": dias},
        "paginacion": {"pagina": pagina, "limite": limite},
    }
    exportado = _exportar("lotes_por_vencer", "Lotes por vencer", formato, {**payload, "items": items}, items_total)
    if exportado is not None:
        return exportado
    return _respuesta_paginada(payload, items_total, {"pagina": pagina, "limite": limite})


def _parsear_rango_reportes():
    try:
        desde = date.fromisoformat(request.args["desde"]) if request.args.get("desde") else None
        hasta = date.fromisoformat(request.args["hasta"]) if request.args.get("hasta") else None
    except ValueError:
        return None, "desde y hasta deben tener formato YYYY-MM-DD"
    if desde and hasta and desde > hasta:
        return None, "desde no puede ser mayor que hasta"
    try:
        limite = int(request.args.get("limite", "20")); pagina = int(request.args.get("pagina", "1"))
    except (TypeError, ValueError):
        return None, "pagina y limite deben ser números válidos"
    if pagina < 1 or not 1 <= limite <= 100:
        return None, "pagina debe ser mayor o igual a 1 y limite debe estar entre 1 y 100"
    vendedor_texto = request.args.get("vendedor_id")
    vendedor_id = None
    if vendedor_texto not in (None, ""):
        try: vendedor_id = int(vendedor_texto)
        except (TypeError, ValueError): return None, "vendedor_id debe ser un entero positivo"
        if vendedor_id <= 0: return None, "vendedor_id debe ser un entero positivo"
    return {"desde": desde, "hasta": hasta, "limite": limite, "pagina": pagina, "vendedor_id": vendedor_id}, None


def _condiciones_fecha(alias, filtros, campo):
    fecha = f"({alias}.{campo} AT TIME ZONE 'America/Lima')::date"
    condiciones = []
    params = []
    if filtros["desde"]: condiciones.append(fecha + " >= %s"); params.append(filtros["desde"])
    if filtros["hasta"]: condiciones.append(fecha + " <= %s"); params.append(filtros["hasta"])
    return condiciones, params


@reportes_bp.get("/api/reportes/cobranza/deudas")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def reporte_cobranza_deudas():
    formato, error_respuesta, error_status = _formato_o_error()
    if error_respuesta:
        return error_respuesta, error_status
    filtros, error = _parsear_rango_reportes()
    if error: return _mensaje_error(400, error)
    estado = request.args.get("estado", "").upper()
    if estado not in {"", "VIGENTE", "VENCIDA"}: return _mensaje_error(400, "estado debe ser VIGENTE o VENCIDA")
    cliente = request.args.get("cliente", "").strip()
    if len(cliente) > 100: return _mensaje_error(400, "cliente no puede superar 100 caracteres")
    _limite_exportacion(filtros, formato)
    condiciones = ["cxc.estado = 'PENDIENTE'", "cxc.saldo > 0"]; params = []
    if filtros["vendedor_id"] is not None: condiciones.append("cxc.vendedor_id = %s"); params.append(filtros["vendedor_id"])
    if cliente:
        condiciones.append("(c.nombre_negocio ILIKE %s OR c.representante ILIKE %s OR c.telefono ILIKE %s)")
        params.extend([f"%{cliente}%"] * 3)
    base_where = " AND ".join(condiciones)
    hoy_sql = "(CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date"
    cte = f"""
        WITH por_cliente AS (
          SELECT c.id AS cliente_id, c.nombre_negocio,
                 MIN(cxc.vendedor_id) AS vendedor_id, MIN(u.nombre) AS vendedor,
                 SUM(cxc.saldo) AS deuda_total,
                 SUM(cxc.saldo) FILTER (WHERE cxc.fecha_vencimiento < {hoy_sql}) AS deuda_vencida,
                 MAX(GREATEST(({hoy_sql} - cxc.fecha_vencimiento), 0)) AS dias_atraso_maximo,
                 MAX(pa.registrado_en) FILTER (WHERE pa.contexto='COBRANZA' AND pa.estado_verificacion <> 'OBSERVADO') AS ultima_cobranza,
                 COUNT(pa.id) FILTER (WHERE pa.estado_verificacion='PENDIENTE') AS pagos_por_verificar
          FROM cuentas_por_cobrar cxc
          JOIN clientes c ON c.id=cxc.cliente_id
          JOIN usuarios u ON u.id=cxc.vendedor_id
          LEFT JOIN pagos pa ON pa.cuenta_id=cxc.id
          WHERE {base_where}
          GROUP BY c.id,c.nombre_negocio
        )
    """
    where_final = ""
    if estado == "VIGENTE": where_final = " WHERE COALESCE(deuda_vencida,0)=0"
    elif estado == "VENCIDA": where_final = " WHERE COALESCE(deuda_vencida,0)>0"
    conn = None
    try:
        conn = get_connection()
        with conn.cursor() as cur:
            cur.execute(cte + "SELECT COUNT(*) FROM por_cliente" + where_final, params); total = cur.fetchone()[0]
            cur.execute(cte + "SELECT * FROM por_cliente" + where_final + " ORDER BY deuda_vencida DESC NULLS LAST, dias_atraso_maximo DESC, nombre_negocio LIMIT %s OFFSET %s", params + [filtros["limite"], (filtros["pagina"]-1)*filtros["limite"]])
            filas = cur.fetchall()
            cur.execute(cte + "SELECT COALESCE(SUM(deuda_total),0),COALESCE(SUM(deuda_vencida),0),COUNT(*),COUNT(*) FILTER (WHERE COALESCE(deuda_vencida,0)>0) FROM por_cliente" + where_final, params); resumen = cur.fetchone()
    except (ConnectionError, psycopg2.Error):
        current_app.logger.exception("Error al generar reporte de deudas"); return _mensaje_error(500, "Error interno del servidor")
    finally:
        if conn is not None: conn.close()
    items = [{"cliente": {"id": f[0], "nombre_negocio": f[1]}, "vendedor": {"id": f[2], "nombre": f[3]}, "deuda_total": _dinero(f[4]), "deuda_vencida": _dinero(f[5]), "dias_atraso_maximo": int(f[6] or 0), "ultima_cobranza": _fecha_lima_iso(f[7]), "pagos_por_verificar": f[8]} for f in filas]
    payload = {"items": items, "resumen": {"deuda_total": _dinero(resumen[0]), "deuda_vencida": _dinero(resumen[1]), "clientes_con_deuda": resumen[2], "clientes_con_deuda_vencida": resumen[3]}, "filtros": {"estado": estado or None, "cliente": cliente, "vendedor_id": filtros["vendedor_id"]}, "paginacion": {"pagina": filtros["pagina"], "limite": filtros["limite"]}}
    exportado = _exportar("cobranza_deudas", "Deudas de cobranza", formato, payload, total)
    if exportado is not None:
        return exportado
    return _respuesta_paginada(payload, total, filtros)


@reportes_bp.get("/api/reportes/cobranza/cobros")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def reporte_cobranza_cobros():
    formato, error_respuesta, error_status = _formato_o_error()
    if error_respuesta:
        return error_respuesta, error_status
    filtros, error = _parsear_rango_reportes()
    if error: return _mensaje_error(400, error)
    metodo = request.args.get("metodo", "").upper(); contexto = request.args.get("contexto", "").upper(); estado = request.args.get("estado_verificacion", "").upper()
    if metodo and metodo not in {"EFECTIVO", "YAPE", "PLIN", "TRANSFERENCIA", "OTRO"}: return _mensaje_error(400, "metodo no es válido")
    if contexto and contexto not in {"ENTREGA", "COBRANZA"}: return _mensaje_error(400, "contexto debe ser ENTREGA o COBRANZA")
    if estado and estado not in {"PENDIENTE", "OBSERVADO", "VERIFICADO", "NO_REQUIERE"}: return _mensaje_error(400, "estado_verificacion no es válido")
    _limite_exportacion(filtros, formato)
    condiciones, params = _condiciones_fecha("pa", filtros, "registrado_en"); condiciones += ["pa.id IS NOT NULL"]
    if filtros["vendedor_id"] is not None: condiciones.append("COALESCE(cxc.vendedor_id,p.vendedor_id)=%s"); params.append(filtros["vendedor_id"])
    if metodo: condiciones.append("pa.metodo=%s"); params.append(metodo)
    if contexto: condiciones.append("pa.contexto=%s"); params.append(contexto)
    if estado: condiciones.append("pa.estado_verificacion=%s"); params.append(estado)
    where = " AND ".join(condiciones)
    conn=None
    try:
        conn=get_connection()
        with conn.cursor() as cur:
            base=" FROM pagos pa JOIN clientes c ON c.id=pa.cliente_id LEFT JOIN pedidos p ON p.id=pa.pedido_id LEFT JOIN cuentas_por_cobrar cxc ON cxc.id=pa.cuenta_id JOIN usuarios v ON v.id=COALESCE(cxc.vendedor_id,p.vendedor_id) WHERE "+where
            cur.execute("SELECT COUNT(*)"+base,params); total=cur.fetchone()[0]
            cur.execute("SELECT pa.id,pa.registrado_en,c.id,c.nombre_negocio,v.id,v.nombre,pa.pedido_id,pa.monto,pa.metodo,pa.contexto,pa.estado_verificacion"+base+" ORDER BY pa.registrado_en DESC,pa.id DESC LIMIT %s OFFSET %s",params+[filtros["limite"],(filtros["pagina"]-1)*filtros["limite"]]); filas=cur.fetchall()
            cur.execute("SELECT COALESCE(SUM(pa.monto) FILTER (WHERE pa.estado_verificacion IN ('VERIFICADO','NO_REQUIERE')),0),COALESCE(SUM(pa.monto) FILTER (WHERE pa.estado_verificacion='PENDIENTE'),0),COALESCE(SUM(pa.monto) FILTER (WHERE pa.estado_verificacion='OBSERVADO'),0),COALESCE(SUM(pa.monto) FILTER (WHERE pa.metodo='EFECTIVO' AND pa.estado_verificacion IN ('VERIFICADO','NO_REQUIERE')),0),COALESCE(SUM(pa.monto) FILTER (WHERE pa.metodo='YAPE' AND pa.estado_verificacion IN ('VERIFICADO','NO_REQUIERE')),0),COALESCE(SUM(pa.monto) FILTER (WHERE pa.metodo='PLIN' AND pa.estado_verificacion IN ('VERIFICADO','NO_REQUIERE')),0),COALESCE(SUM(pa.monto) FILTER (WHERE pa.metodo='TRANSFERENCIA' AND pa.estado_verificacion IN ('VERIFICADO','NO_REQUIERE')),0),COALESCE(SUM(pa.monto) FILTER (WHERE pa.metodo='OTRO' AND pa.estado_verificacion IN ('VERIFICADO','NO_REQUIERE')),0),COALESCE(SUM(pa.monto) FILTER (WHERE pa.contexto='ENTREGA' AND pa.estado_verificacion IN ('VERIFICADO','NO_REQUIERE')),0),COALESCE(SUM(pa.monto) FILTER (WHERE pa.contexto='COBRANZA' AND pa.estado_verificacion IN ('VERIFICADO','NO_REQUIERE')),0)"+base,params); resumen=cur.fetchone()
    except (ConnectionError, psycopg2.Error): current_app.logger.exception("Error al generar cobros"); return _mensaje_error(500,"Error interno del servidor")
    finally:
        if conn is not None: conn.close()
    items=[{"pago_id":f[0],"fecha":_fecha_lima_iso(f[1]),"cliente":{"id":f[2],"nombre_negocio":f[3]},"vendedor":{"id":f[4],"nombre":f[5]},"pedido_id":f[6],"monto":_dinero(f[7]),"metodo":f[8],"contexto":f[9],"estado_verificacion":f[10]} for f in filas]
    payload = {"items":items,"resumen":{"total_cobrado_verificado":_dinero(resumen[0]),"por_verificar":_dinero(resumen[1]),"observado":_dinero(resumen[2]),"total_por_metodo":{"EFECTIVO":_dinero(resumen[3]),"YAPE":_dinero(resumen[4]),"PLIN":_dinero(resumen[5]),"TRANSFERENCIA":_dinero(resumen[6]),"OTRO":_dinero(resumen[7])},"total_cobrado_entrega":_dinero(resumen[8]),"total_cobrado_cobranza":_dinero(resumen[9])},"filtros":{"desde":filtros["desde"].isoformat() if filtros["desde"] else None,"hasta":filtros["hasta"].isoformat() if filtros["hasta"] else None,"vendedor_id":filtros["vendedor_id"],"metodo":metodo or None,"contexto":contexto or None,"estado_verificacion":estado or None},"paginacion":{"pagina":filtros["pagina"],"limite":filtros["limite"]}}
    exportado = _exportar("cobranza_cobros", "Cobros de cobranza", formato, payload, total)
    if exportado is not None:
        return exportado
    return _respuesta_paginada(payload,total,filtros)


def _filtros_entregas():
    filtros, error = _parsear_rango_reportes()
    if error: return None, error
    estado = request.args.get("estado", "").upper(); motivo = request.args.get("motivo", "").upper()
    if estado and estado not in {"PENDIENTE", "ENTREGADO", "NO_ENTREGADO"}: return None, "estado de entrega no es válido"
    if motivo and motivo not in {"TIENDA_CERRADA", "CLIENTE_AUSENTE", "RECHAZO_TOTAL", "OTRO"}: return None, "motivo de entrega no es válido"
    filtros["estado"] = estado; filtros["motivo"] = motivo
    rep = request.args.get("repartidor_id")
    if rep not in (None, ""):
        try: filtros["repartidor_id"] = int(rep)
        except (TypeError, ValueError): return None, "repartidor_id debe ser un entero positivo"
        if filtros["repartidor_id"] <= 0: return None, "repartidor_id debe ser un entero positivo"
    else: filtros["repartidor_id"] = None
    return filtros, None


def _where_entregas(filtros, alias="e", campo_fecha="fecha_hora_entrega"):
    if campo_fecha == "fecha_hora_entrega":
        fecha_expr = f"(COALESCE({alias}.fecha_hora_entrega,{alias}.inicio_reparto_en) AT TIME ZONE 'America/Lima')::date"
        condiciones = []
        params = []
        if filtros["desde"]: condiciones.append(fecha_expr + " >= %s"); params.append(filtros["desde"])
        if filtros["hasta"]: condiciones.append(fecha_expr + " <= %s"); params.append(filtros["hasta"])
    else:
        condiciones, params = _condiciones_fecha(alias, filtros, campo_fecha)
    if filtros.get("repartidor_id") is not None: condiciones.append(f"{alias}.repartidor_id=%s"); params.append(filtros["repartidor_id"])
    if filtros.get("estado"): condiciones.append(f"{alias}.estado=%s"); params.append(filtros["estado"])
    if filtros.get("motivo"): condiciones.append(f"COALESCE({alias}.motivo_codigo,{alias}.motivo_no_entrega)=%s"); params.append(filtros["motivo"])
    return (" AND ".join(condiciones) if condiciones else "TRUE"), params


@reportes_bp.get("/api/reportes/entregas/por-repartidor")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def reporte_entregas_por_repartidor():
    formato, error_respuesta, error_status = _formato_o_error()
    if error_respuesta:
        return error_respuesta, error_status
    filtros, error = _filtros_entregas()
    if error: return _mensaje_error(400, error)
    _limite_exportacion(filtros, formato)
    where, params = _where_entregas(filtros)
    conn=None
    try:
        conn=get_connection()
        with conn.cursor() as cur:
            cur.execute(f"""
                SELECT r.id,r.nombre,COUNT(e.id),COUNT(e.id) FILTER (WHERE e.estado='ENTREGADO'),
                       COUNT(e.id) FILTER (WHERE e.estado='NO_ENTREGADO'),
                       COUNT(e.id) FILTER (WHERE e.estado='PENDIENTE'),
                       COUNT(e.id) FILTER (WHERE e.estado='NO_ENTREGADO' AND e.motivo_codigo='TIENDA_CERRADA'),
                       COUNT(e.id) FILTER (WHERE e.estado='NO_ENTREGADO' AND e.motivo_codigo='CLIENTE_AUSENTE'),
                       COUNT(e.id) FILTER (WHERE e.estado='NO_ENTREGADO' AND e.motivo_codigo='RECHAZO_TOTAL'),
                       COUNT(e.id) FILTER (WHERE e.estado='NO_ENTREGADO' AND COALESCE(e.motivo_codigo,e.motivo_no_entrega)='OTRO'),
                       COUNT(e.id) FILTER (WHERE e.estado='ENTREGADO' AND COALESCE(det.rechazos,0)>0),
                       COALESCE(SUM(det.total_entregado),0),
                       COALESCE(SUM(pay.contado),0), COALESCE(SUM(cx.credito),0)
                FROM entregas e JOIN usuarios r ON r.id=e.repartidor_id
                LEFT JOIN LATERAL (SELECT COALESCE(SUM(ed.subtotal_entregado),0) total_entregado, COALESCE(SUM(ed.cantidad_rechazada_base),0) rechazos FROM entrega_detalles ed WHERE ed.entrega_id=e.id) det ON TRUE
                LEFT JOIN LATERAL (SELECT COALESCE(SUM(pa.monto) FILTER (WHERE pa.contexto='ENTREGA' AND pa.estado_verificacion<>'OBSERVADO' AND p2.condicion_pago='CONTADO'),0) contado FROM pagos pa JOIN pedidos p2 ON p2.id=pa.pedido_id WHERE pa.entrega_id=e.id) pay ON TRUE
                LEFT JOIN LATERAL (SELECT COALESCE(SUM(cxc.monto_original),0) credito FROM cuentas_por_cobrar cxc WHERE cxc.entrega_id=e.id) cx ON TRUE
                WHERE {where}
                GROUP BY r.id,r.nombre ORDER BY r.nombre
            """, params)
            filas=cur.fetchall()
    except (ConnectionError, psycopg2.Error): current_app.logger.exception("Error al generar entregas por repartidor"); return _mensaje_error(500,"Error interno del servidor")
    finally:
        if conn is not None: conn.close()
    total = len(filas)
    offset = (filtros["pagina"] - 1) * filtros["limite"]
    items=[]
    for f in filas:
        asignadas=f[2]; entregadas=f[3]
        no_entregadas = f[4]
        resueltas = entregadas + no_entregadas
        items.append({"repartidor":{"id":f[0],"nombre":f[1]},"entregas_asignadas":asignadas,"entregadas":entregadas,"no_entregadas":no_entregadas,"pendientes":f[5],"motivos":{"tienda_cerrada":f[6],"cliente_ausente":f[7],"rechazo_total":f[8],"otro":f[9]},"pedidos_con_rechazo_parcial":f[10],"tasa_entregas_exitosas":round(entregadas*100/resueltas,2) if resueltas else None,"total_entregado":_dinero(f[11]),"cobrado_contado":_dinero(f[12]),"credito_generado":_dinero(f[13])})
    payload = {"items":items[offset:offset + filtros["limite"]],"filtros":{"desde":filtros["desde"].isoformat() if filtros["desde"] else None,"hasta":filtros["hasta"].isoformat() if filtros["hasta"] else None,"repartidor_id":filtros["repartidor_id"]},"paginacion":{"pagina":filtros["pagina"],"limite":filtros["limite"]}}
    if formato != "json":
        payload["items"] = items
    exportado = _exportar("entregas_por_repartidor", "Entregas por repartidor", formato, payload, total)
    if exportado is not None:
        return exportado
    return _respuesta_paginada(payload, total, filtros)


@reportes_bp.get("/api/reportes/entregas")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def reporte_entregas():
    formato, error_respuesta, error_status = _formato_o_error()
    if error_respuesta:
        return error_respuesta, error_status
    filtros, error = _filtros_entregas()
    if error: return _mensaje_error(400, error)
    vendedor_texto=request.args.get("vendedor_id")
    vendedor_id=None
    if vendedor_texto not in (None, ""):
        try: vendedor_id=int(vendedor_texto)
        except (TypeError,ValueError): return _mensaje_error(400,"vendedor_id debe ser un entero positivo")
        if vendedor_id<=0: return _mensaje_error(400,"vendedor_id debe ser un entero positivo")
    filtros["vendedor_id"]=vendedor_id
    _limite_exportacion(filtros, formato)
    where, params = _where_entregas(filtros)
    if vendedor_id is not None: where += " AND p.vendedor_id=%s"; params.append(vendedor_id)
    conn=None
    try:
        conn=get_connection()
        with conn.cursor() as cur:
            base=" FROM entregas e JOIN pedidos p ON p.id=e.pedido_id JOIN clientes c ON c.id=p.cliente_id JOIN usuarios v ON v.id=p.vendedor_id JOIN usuarios r ON r.id=e.repartidor_id WHERE "+where
            cur.execute("SELECT COUNT(*)"+base,params); total=cur.fetchone()[0]
            cur.execute("SELECT e.id,e.fecha_hora_entrega,e.inicio_reparto_en,p.id,c.id,c.nombre_negocio,v.id,v.nombre,r.id,r.nombre,e.estado,COALESCE(e.motivo_codigo,e.motivo_no_entrega),p.total,e.saldo_al_firmar,e.receptor_es_cliente,e.receptor_nombre,e.receptor_relacion"+base+" ORDER BY COALESCE(e.fecha_hora_entrega,e.inicio_reparto_en) DESC,e.id DESC LIMIT %s OFFSET %s",params+[filtros["limite"],(filtros["pagina"]-1)*filtros["limite"]]); filas=cur.fetchall()
            ids=[f[0] for f in filas]; detalles={}
            if ids:
                cur.execute("SELECT ed.entrega_id,dp.producto_id,pr.nombre,ed.cantidad_rechazada_base,ed.subtotal_entregado FROM entrega_detalles ed JOIN detalle_pedidos dp ON dp.id=ed.detalle_pedido_id JOIN productos pr ON pr.id=dp.producto_id WHERE ed.entrega_id=ANY(%s) ORDER BY ed.id",(ids,))
                for row in cur.fetchall(): detalles.setdefault(row[0],[]).append(row)
            pres=_presentaciones_por_producto(cur,[row[1] for vals in detalles.values() for row in vals])
            items=[]
            for f in filas:
                det=detalles.get(f[0],[]); rechazo=[]
                for row in det:
                    if row[3]: rechazo.append({"producto":row[2],"cantidad":_rechazo_comercial(row[3],pres[row[1]])})
                cur.execute("SELECT CASE WHEN COUNT(*) FILTER (WHERE estado='POR_RECIBIR')>0 THEN 'POR_RECIBIR' WHEN COUNT(*) FILTER (WHERE estado='RECIBIDA')>0 THEN 'RECIBIDA' ELSE NULL END FROM devoluciones_almacen da JOIN entrega_detalles ed ON ed.id=da.entrega_detalle_id WHERE ed.entrega_id=%s",(f[0],)); devolucion=cur.fetchone()[0]
                recibio = "Cliente" if f[14] is True else (f"{f[15]} ({f[16]})" if f[15] else None)
                items.append({"entrega_id":f[0],"fecha":_fecha_lima_iso(f[1] or f[2]),"pedido_id":f[3],"cliente":{"id":f[4],"nombre_negocio":f[5]},"vendedor":{"id":f[6],"nombre":f[7]},"repartidor":{"id":f[8],"nombre":f[9]},"estado":f[10],"motivo":f[11],"receptor_nombre":f[15],"receptor_relacion":f[16],"recibio":recibio,"total_pedido":_dinero(f[12]),"total_entregado":_dinero(sum((row[4] or 0) for row in det)),"cantidad_rechazada":rechazo,"saldo_al_firmar":_dinero(f[13]),"devolucion":devolucion})
            cur.execute("SELECT COUNT(*),COUNT(*) FILTER (WHERE e.estado='ENTREGADO'),COUNT(*) FILTER (WHERE e.estado='NO_ENTREGADO'),COALESCE(SUM((SELECT COALESCE(SUM(ed.subtotal_entregado),0) FROM entrega_detalles ed WHERE ed.entrega_id=e.id)),0),COUNT(*) FILTER (WHERE EXISTS (SELECT 1 FROM devoluciones_almacen da JOIN entrega_detalles ed ON ed.id=da.entrega_detalle_id WHERE ed.entrega_id=e.id AND da.estado='POR_RECIBIR'))"+base,params); resumen=cur.fetchone()
    except (ConnectionError, psycopg2.Error): current_app.logger.exception("Error al generar detalle de entregas"); return _mensaje_error(500,"Error interno del servidor")
    finally:
        if conn is not None: conn.close()
    payload = {"items":items,"resumen":{"entregas":resumen[0],"entregadas":resumen[1],"no_entregadas":resumen[2],"total_entregado":_dinero(resumen[3]),"devoluciones_por_recibir":resumen[4]},"filtros":{"desde":filtros["desde"].isoformat() if filtros["desde"] else None,"hasta":filtros["hasta"].isoformat() if filtros["hasta"] else None,"repartidor_id":filtros["repartidor_id"],"vendedor_id":vendedor_id,"estado":filtros["estado"] or None,"motivo":filtros["motivo"] or None},"paginacion":{"pagina":filtros["pagina"],"limite":filtros["limite"]}}
    exportado = _exportar("entregas", "Entregas", formato, payload, total)
    if exportado is not None:
        return exportado
    return _respuesta_paginada(payload,total,filtros)


@reportes_bp.get("/api/reportes/visitas")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def reporte_visitas():
    """Reporte de visitas, separado de la pantalla operativa de seguimiento.

    ``PEDIDO`` identifica visitas creadas junto con un pedido. ``PERMANENCIA``
    identifica una visita declarada cuya permanencia fue verificada y alcanzó
    los minutos configurados. Las demás visitas declaradas quedan como
    ``DECLARADA`` para no presentar como permanencia una visita sin evidencia.
    """
    formato, error_respuesta, error_status = _formato_o_error()
    if error_respuesta:
        return error_respuesta, error_status
    filtros, error = _parsear_rango_reportes()
    if error:
        return _mensaje_error(400, error)

    tipo = request.args.get("tipo", request.args.get("tipo_visita", "")).strip().upper()
    if tipo not in {"", "PEDIDO", "PERMANENCIA", "DECLARADA"}:
        return _mensaje_error(400, "tipo debe ser PEDIDO, PERMANENCIA o DECLARADA")
    filtros["tipo"] = tipo or None
    _limite_exportacion(filtros, formato)

    condiciones = []
    params = []
    if filtros["desde"]:
        condiciones.append("v.fecha >= %s")
        params.append(filtros["desde"])
    if filtros["hasta"]:
        condiciones.append("v.fecha <= %s")
        params.append(filtros["hasta"])
    if filtros["vendedor_id"] is not None:
        condiciones.append("v.vendedor_id = %s")
        params.append(filtros["vendedor_id"])
    where = " AND ".join(condiciones) or "TRUE"
    if tipo:
        condiciones_tipo = " WHERE tipo = %s"
        params_tipo = [tipo]
    else:
        condiciones_tipo = ""
        params_tipo = []

    cte = f"""
        WITH configuracion AS (
            SELECT COALESCE((
                SELECT minutos_permanencia * 60
                FROM parametros_monitoreo
                WHERE id = 1
            ), 180) AS segundos_minimos
        ), visitas_base AS (
            SELECT v.id AS visita_id,
                   COALESCE(
                       v.registrado_en,
                       ((v.fecha + COALESCE(v.hora_inicio, TIME '00:00:00'))
                         AT TIME ZONE 'America/Lima')
                   ) AS fecha_hora,
                   v.vendedor_id,
                   u.nombre AS vendedor_nombre,
                   v.cliente_id,
                   c.nombre_negocio AS cliente_nombre,
                   v.origen,
                   v.resultado,
                   v.pedido_id,
                   v.permanencia_segundos,
                   CASE
                       WHEN v.origen = 'PEDIDO' THEN 'PEDIDO'
                       WHEN v.verificacion_gps = 'VERIFICADA'
                            AND v.permanencia_segundos >= configuracion.segundos_minimos
                           THEN 'PERMANENCIA'
                       ELSE 'DECLARADA'
                   END AS tipo,
                   (v.pedido_id IS NOT NULL OR v.resultado = 'CON_PEDIDO') AS termino_en_pedido
            FROM visitas v
            JOIN usuarios u ON u.id = v.vendedor_id
            JOIN clientes c ON c.id = v.cliente_id
            CROSS JOIN configuracion
            WHERE {where}
        ), filtradas AS (
            SELECT * FROM visitas_base{condiciones_tipo}
        )
    """
    conteo_params = [*params, *params_tipo]
    conn = None
    try:
        conn = get_connection()
        with conn.cursor() as cursor:
            cursor.execute(cte + "SELECT COUNT(*) FROM filtradas", conteo_params)
            total = cursor.fetchone()[0]
            cursor.execute(
                cte
                + """SELECT visita_id, fecha_hora, vendedor_id, vendedor_nombre,
                           cliente_id, cliente_nombre, tipo, permanencia_segundos,
                           termino_en_pedido, resultado
                    FROM filtradas
                    ORDER BY fecha_hora DESC NULLS LAST, visita_id DESC
                    LIMIT %s OFFSET %s""",
                [*conteo_params, filtros["limite"],
                 (filtros["pagina"] - 1) * filtros["limite"]],
            )
            filas = cursor.fetchall()
            cursor.execute(
                cte
                + """SELECT COUNT(*),
                           COUNT(*) FILTER (WHERE termino_en_pedido),
                           COUNT(*) FILTER (WHERE NOT termino_en_pedido),
                           AVG(permanencia_segundos)
                    FROM filtradas""",
                conteo_params,
            )
            resumen = cursor.fetchone()
    except (ConnectionError, psycopg2.Error):
        current_app.logger.exception("Error al generar reporte de visitas")
        return _mensaje_error(500, "Error interno del servidor")
    finally:
        if conn is not None:
            conn.close()

    def _promedio_segundos(valor):
        return round(float(valor), 2) if valor is not None else None

    items = [
        {
            "visita_id": fila[0],
            "fecha_hora": _fecha_lima_iso(fila[1]),
            "vendedor": {"id": fila[2], "nombre": fila[3]},
            "cliente": {"id": fila[4], "nombre_negocio": fila[5]},
            "tipo": fila[6],
            "permanencia_segundos": int(fila[7]) if fila[7] is not None else None,
            "termino_en_pedido": bool(fila[8]),
            "resultado": fila[9],
        }
        for fila in filas
    ]
    filtros_json = {
        "desde": filtros["desde"].isoformat() if filtros["desde"] else None,
        "hasta": filtros["hasta"].isoformat() if filtros["hasta"] else None,
        "vendedor_id": filtros["vendedor_id"],
        "tipo": filtros["tipo"],
    }
    payload = {
        "items": items,
        "resumen": {
            "total_visitas": int(resumen[0] or 0),
            "con_pedido": int(resumen[1] or 0),
            "sin_pedido": int(resumen[2] or 0),
            "permanencia_promedio_segundos": _promedio_segundos(resumen[3]),
        },
        "filtros": filtros_json,
        "paginacion": {
            "pagina": filtros["pagina"],
            "limite": filtros["limite"],
        },
    }
    if formato != "json":
        # Los formatos de descarga no se paginan, pero sí conservan los mismos filtros.
        payload["items"] = items
    exportado = _exportar("visitas", "Visitas", formato, payload, total)
    if exportado is not None:
        return exportado
    return _respuesta_paginada(payload, total, filtros)


@reportes_bp.get("/api/reportes/clientes")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def reporte_clientes():
    """Reporte de clientes registrados, agrupado por fecha o vendedor."""
    formato, error_respuesta, error_status = _formato_o_error()
    if error_respuesta:
        return error_respuesta, error_status

    agrupacion = request.args.get("agrupar", "").strip().lower()
    if agrupacion not in {"dia", "semana", "vendedor", "ruta"}:
        return _mensaje_error(400, "agrupar es obligatorio y debe ser dia, semana, vendedor o ruta")

    filtros, error = _parsear_rango_reportes()
    if error:
        return _mensaje_error(400, error)
    estado = request.args.get("estado", "todos").strip().lower()
    if estado not in {"todos", "activos", "desactivados"}:
        return _mensaje_error(400, "estado debe ser todos, activos o desactivados")
    filtros["estado"] = estado
    filtros["agrupar"] = agrupacion
    _limite_exportacion(filtros, formato)

    fecha_registro = "(c.creado_en AT TIME ZONE 'America/Lima')::date"
    estado_condicion = []
    estado_parametros = []
    if estado != "todos":
        estado_condicion.append("c.activo = %s")
        estado_parametros.append(estado == "activos")

    # El detalle por fecha usa clientes distintos y, cuando se filtra por
    # vendedor, exige una asignación activa a ese vendedor.
    detalle_condiciones = list(estado_condicion)
    detalle_parametros = list(estado_parametros)
    if filtros["vendedor_id"] is not None:
        detalle_condiciones.append(
            "EXISTS (SELECT 1 FROM asignaciones_clientes acv "
            "WHERE acv.cliente_id = c.id AND acv.vendedor_id = %s AND acv.activo = TRUE)"
        )
        detalle_parametros.append(filtros["vendedor_id"])
    detalle_where = " AND ".join(detalle_condiciones) or "TRUE"

    def _condiciones_con_rango(base_condiciones, base_parametros, desde, hasta):
        condiciones = list(base_condiciones)
        parametros = list(base_parametros)
        if desde is not None:
            condiciones.append(f"{fecha_registro} >= %s")
            parametros.append(desde)
        if hasta is not None:
            condiciones.append(f"{fecha_registro} <= %s")
            parametros.append(hasta)
        return condiciones, parametros

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            # Resumen: respeta estado y vendedor, pero mantiene separadas las
            # tarjetas de activos/desactivados y cuenta registrados en el rango.
            resumen_condiciones = list(estado_condicion)
            resumen_parametros = list(estado_parametros)
            if filtros["vendedor_id"] is not None:
                resumen_condiciones.append(
                    "(ac.vendedor_id = %s OR ac.id IS NULL)"
                )
                resumen_parametros.append(filtros["vendedor_id"])
            resumen_where = " AND ".join(resumen_condiciones) or "TRUE"
            cursor.execute(
                f"""
                SELECT COUNT(DISTINCT c.id),
                       COUNT(DISTINCT c.id) FILTER (WHERE c.activo = TRUE),
                       COUNT(DISTINCT c.id) FILTER (WHERE c.activo = FALSE),
                       COUNT(DISTINCT c.id) FILTER (WHERE ac.id IS NULL)
                FROM clientes c
                LEFT JOIN asignaciones_clientes ac
                  ON ac.cliente_id = c.id AND ac.activo = TRUE
                WHERE {resumen_where}
                """,
                resumen_parametros,
            )
            total_clientes, activos, desactivados, sin_vendedor = cursor.fetchone()

            condiciones_rango, parametros_rango = _condiciones_con_rango(
                resumen_condiciones,
                resumen_parametros,
                filtros["desde"],
                filtros["hasta"],
            )
            rango_where = " AND ".join(condiciones_rango) or "TRUE"
            cursor.execute(
                f"""
                SELECT COUNT(DISTINCT c.id)
                FROM clientes c
                LEFT JOIN asignaciones_clientes ac
                  ON ac.cliente_id = c.id AND ac.activo = TRUE
                WHERE {rango_where}
                """,
                parametros_rango,
            )
            registrados_en_rango = cursor.fetchone()[0]

            items = []
            if agrupacion in {"dia", "semana"}:
                # Si falta un extremo del rango, se completa con las fechas
                # mínima/máxima disponibles para el filtro seleccionado.
                cursor.execute(
                    f"SELECT MIN({fecha_registro}), MAX({fecha_registro}) "
                    f"FROM clientes c WHERE {detalle_where}",
                    detalle_parametros,
                )
                fecha_minima, fecha_maxima = cursor.fetchone()
                desde = filtros["desde"] or fecha_minima
                hasta = filtros["hasta"] or fecha_maxima
                if desde is not None and hasta is not None:
                    if agrupacion == "semana":
                        desde = desde - timedelta(days=desde.weekday())
                        hasta = hasta + timedelta(days=6 - hasta.weekday())
                        expresion_agrupacion = (
                            f"date_trunc('week', ({fecha_registro}::timestamp))::date"
                        )
                    else:
                        expresion_agrupacion = fecha_registro

                    cursor.execute(
                        f"""
                        SELECT {expresion_agrupacion} AS periodo,
                               COUNT(DISTINCT c.id)
                        FROM clientes c
                        WHERE {detalle_where}
                          AND {fecha_registro} BETWEEN %s AND %s
                        GROUP BY 1
                        ORDER BY 1
                        """,
                        [*detalle_parametros, desde, hasta],
                    )
                    conteos = {fila[0]: int(fila[1]) for fila in cursor.fetchall()}
                    acumulado = 0
                    periodo = desde
                    while periodo <= hasta:
                        cantidad = conteos.get(periodo, 0)
                        acumulado += cantidad
                        if agrupacion == "dia":
                            items.append({
                                "fecha": periodo.isoformat(),
                                "clientes_registrados": cantidad,
                                "acumulado": acumulado,
                            })
                            periodo += timedelta(days=1)
                        else:
                            items.append({
                                "semana_desde": periodo.isoformat(),
                                "semana_hasta": (periodo + timedelta(days=6)).isoformat(),
                                "clientes_registrados": cantidad,
                                "acumulado": acumulado,
                            })
                            periodo += timedelta(days=7)
            elif agrupacion == "ruta":
                condiciones_ruta = ["ac.activo = TRUE", "ac.ruta_id IS NOT NULL", "r.activo = TRUE", "z.activo = TRUE"]
                parametros_ruta = []
                if estado != "todos":
                    condiciones_ruta.append("c.activo = %s")
                    parametros_ruta.append(estado == "activos")
                if filtros["vendedor_id"] is not None:
                    condiciones_ruta.append("ac.vendedor_id = %s")
                    parametros_ruta.append(filtros["vendedor_id"])
                if filtros["desde"] is not None:
                    condiciones_ruta.append(f"{fecha_registro} >= %s")
                    parametros_ruta.append(filtros["desde"])
                if filtros["hasta"] is not None:
                    condiciones_ruta.append(f"{fecha_registro} <= %s")
                    parametros_ruta.append(filtros["hasta"])
                where_ruta = " AND ".join(condiciones_ruta)
                cursor.execute(
                    f"""
                    SELECT z.nombre, r.nombre, u.nombre, ac.dia_visita,
                           COUNT(DISTINCT c.id)
                    FROM asignaciones_clientes ac
                    JOIN clientes c ON c.id = ac.cliente_id
                    JOIN rutas r ON r.id = ac.ruta_id
                    JOIN zonas z ON z.id = r.zona_id
                    JOIN usuarios u ON u.id = ac.vendedor_id
                    WHERE {where_ruta}
                    GROUP BY z.nombre, r.nombre, u.nombre, ac.dia_visita
                    ORDER BY z.nombre, r.nombre, u.nombre, ac.dia_visita
                    """,
                    parametros_ruta,
                )
                items = [
                    {"zona": fila[0], "ruta": fila[1], "vendedor": fila[2], "dia_visita": fila[3], "cantidad_clientes": int(fila[4] or 0)}
                    for fila in cursor.fetchall()
                ]
            else:
                condiciones_join = ["ac.cliente_id = c.id"]
                parametros_join = []
                if estado != "todos":
                    condiciones_join.append("c.activo = %s")
                    parametros_join.append(estado == "activos")
                if filtros["desde"] is not None:
                    condiciones_join.append(f"{fecha_registro} >= %s")
                    parametros_join.append(filtros["desde"])
                if filtros["hasta"] is not None:
                    condiciones_join.append(f"{fecha_registro} <= %s")
                    parametros_join.append(filtros["hasta"])
                join_clientes = " AND ".join(condiciones_join)
                condiciones_usuarios = ["u.rol = 'VENDEDOR'"]
                parametros_usuarios = []
                if filtros["vendedor_id"] is not None:
                    condiciones_usuarios.append("u.id = %s")
                    parametros_usuarios.append(filtros["vendedor_id"])
                where_usuarios = " AND ".join(condiciones_usuarios)
                cursor.execute(
                    f"""
                    SELECT u.id, u.nombre,
                           COUNT(DISTINCT c.id),
                           COUNT(DISTINCT c.id) FILTER (WHERE ac.dia_visita = 'LUNES'),
                           COUNT(DISTINCT c.id) FILTER (WHERE ac.dia_visita = 'MARTES'),
                           COUNT(DISTINCT c.id) FILTER (WHERE ac.dia_visita = 'MIERCOLES'),
                           COUNT(DISTINCT c.id) FILTER (WHERE ac.dia_visita = 'JUEVES'),
                           COUNT(DISTINCT c.id) FILTER (WHERE ac.dia_visita = 'VIERNES'),
                           COUNT(DISTINCT c.id) FILTER (WHERE ac.dia_visita = 'SABADO'),
                           COUNT(DISTINCT c.id) FILTER (WHERE ac.dia_visita = 'DOMINGO'),
                           COUNT(DISTINCT c.id) FILTER (WHERE c.activo = TRUE),
                           COUNT(DISTINCT c.id) FILTER (WHERE c.activo = FALSE)
                    FROM usuarios u
                    LEFT JOIN asignaciones_clientes ac
                      ON ac.vendedor_id = u.id AND ac.activo = TRUE
                    LEFT JOIN clientes c ON {join_clientes}
                    WHERE {where_usuarios}
                    GROUP BY u.id, u.nombre
                    ORDER BY u.nombre, u.id
                    """,
                    [*parametros_join, *parametros_usuarios],
                )
                for fila in cursor.fetchall():
                    items.append({
                        "vendedor_id": fila[0],
                        "vendedor": fila[1],
                        "total_clientes": int(fila[2] or 0),
                        "LUNES": int(fila[3] or 0),
                        "MARTES": int(fila[4] or 0),
                        "MIERCOLES": int(fila[5] or 0),
                        "JUEVES": int(fila[6] or 0),
                        "VIERNES": int(fila[7] or 0),
                        "SABADO": int(fila[8] or 0),
                        "DOMINGO": int(fila[9] or 0),
                        "activos": int(fila[10] or 0),
                        "desactivados": int(fila[11] or 0),
                    })

                sin_vendedor_condiciones = []
                sin_vendedor_parametros = []
                if estado != "todos":
                    sin_vendedor_condiciones.append("c.activo = %s")
                    sin_vendedor_parametros.append(estado == "activos")
                if filtros["desde"] is not None:
                    sin_vendedor_condiciones.append(f"{fecha_registro} >= %s")
                    sin_vendedor_parametros.append(filtros["desde"])
                if filtros["hasta"] is not None:
                    sin_vendedor_condiciones.append(f"{fecha_registro} <= %s")
                    sin_vendedor_parametros.append(filtros["hasta"])
                sin_vendedor_where = " AND ".join(sin_vendedor_condiciones) or "TRUE"
                cursor.execute(
                    f"""
                    SELECT COUNT(DISTINCT c.id)
                    FROM clientes c
                    WHERE {sin_vendedor_where}
                      AND NOT EXISTS (
                          SELECT 1 FROM asignaciones_clientes ac
                          WHERE ac.cliente_id = c.id AND ac.activo = TRUE
                      )
                    """,
                    sin_vendedor_parametros,
                )
                sin_vendedor_total = int(cursor.fetchone()[0] or 0)
                items.append({
                    "vendedor_id": None,
                    "vendedor": "Sin vendedor asignado",
                    "total_clientes": sin_vendedor_total,
                    "LUNES": 0,
                    "MARTES": 0,
                    "MIERCOLES": 0,
                    "JUEVES": 0,
                    "VIERNES": 0,
                    "SABADO": 0,
                    "DOMINGO": 0,
                    "activos": sin_vendedor_total if estado == "activos" else 0,
                    "desactivados": sin_vendedor_total if estado == "desactivados" else 0,
                })
    except (ConnectionError, psycopg2.Error):
        current_app.logger.exception("Error al generar reporte de clientes")
        return _mensaje_error(500, "Error interno del servidor")
    finally:
        if conexion is not None:
            conexion.close()

    resumen = {
        "total_clientes": int(total_clientes or 0),
        "activos": int(activos or 0),
        "desactivados": int(desactivados or 0),
        "sin_vendedor": int(sin_vendedor or 0),
        "registrados_en_rango": int(registrados_en_rango or 0),
    }
    filtros_json = {
        "agrupar": agrupacion,
        "desde": filtros["desde"].isoformat() if filtros["desde"] else None,
        "hasta": filtros["hasta"].isoformat() if filtros["hasta"] else None,
        "vendedor_id": filtros["vendedor_id"],
        "estado": estado,
    }
    payload = {
        "items": items,
        "resumen": resumen,
        "filtros": filtros_json,
        "paginacion": {"pagina": 1, "limite": len(items)},
    }
    slug = f"clientes_{agrupacion}"
    titulo = {
        "dia": "Clientes por día",
        "semana": "Clientes por semana",
        "vendedor": "Clientes por vendedor",
        "ruta": "Clientes por ruta",
    }[agrupacion]
    exportado = _exportar(slug, titulo, formato, payload, len(items))
    if exportado is not None:
        return exportado
    return _respuesta_paginada(payload, len(items), {"pagina": 1, "limite": max(1, len(items))})
