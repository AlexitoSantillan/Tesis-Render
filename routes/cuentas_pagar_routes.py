"""Cuentas por pagar y pagos a proveedores."""

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import psycopg2
from flask import Blueprint, current_app, jsonify, request

from database import get_connection
from routes.entregas_routes import borrar_archivos, enviar_archivo_privado, guardar_imagen
from utils.decorators import requiere_rol, requiere_token
from utils.tiempo import ahora_lima


cuentas_pagar_bp = Blueprint("cuentas_pagar", __name__)
ROLES = ("GERENTE", "ADMIN")
DIAS_ALERTA_PAGO_PROVEEDOR = 3
ESTADOS_FILTRO = {"pendientes", "pagadas", "vencidas", "por_vencer", "todas"}
METODOS_PAGO = {"EFECTIVO", "YAPE", "PLIN", "TRANSFERENCIA", "OTRO"}
DECIMAL_2 = Decimal("0.01")


class ErrorValidacionPagoProveedor(ValueError):
    """Error de entrada que se devuelve como HTTP 400."""


def _error_bd(mensaje_log):
    current_app.logger.exception(mensaje_log)
    return jsonify({"mensaje": "Error interno del servidor"}), 500


def _fecha(valor, nombre, obligatoria=False):
    if valor in (None, ""):
        if obligatoria:
            raise ErrorValidacionPagoProveedor(f"{nombre} es obligatoria")
        return None
    if not isinstance(valor, str):
        raise ErrorValidacionPagoProveedor(f"{nombre} debe tener formato YYYY-MM-DD")
    try:
        return date.fromisoformat(valor)
    except ValueError as error:
        raise ErrorValidacionPagoProveedor(
            f"{nombre} debe tener formato YYYY-MM-DD"
        ) from error


def _dinero(valor, nombre="monto"):
    if isinstance(valor, bool) or valor is None:
        raise ErrorValidacionPagoProveedor(f"{nombre} debe ser un número válido")
    try:
        resultado = Decimal(str(valor))
    except (InvalidOperation, ValueError) as error:
        raise ErrorValidacionPagoProveedor(f"{nombre} debe ser un número válido") from error
    if not resultado.is_finite() or resultado <= 0:
        raise ErrorValidacionPagoProveedor(f"{nombre} debe ser mayor que cero")
    if abs(resultado.as_tuple().exponent) > 2:
        raise ErrorValidacionPagoProveedor(f"{nombre} no puede tener más de dos decimales")
    return resultado.quantize(DECIMAL_2, rounding=ROUND_HALF_UP)


def _texto(valor, nombre, maximo, obligatorio=False):
    if valor is None:
        if obligatorio:
            raise ErrorValidacionPagoProveedor(f"{nombre} es obligatorio")
        return None
    if not isinstance(valor, str):
        raise ErrorValidacionPagoProveedor(f"{nombre} debe ser texto")
    valor = " ".join(valor.strip().split())
    if obligatorio and not valor:
        raise ErrorValidacionPagoProveedor(f"{nombre} es obligatorio")
    if len(valor) > maximo:
        raise ErrorValidacionPagoProveedor(f"{nombre} no puede superar los {maximo} caracteres")
    return valor or None


def _iso(valor):
    return valor.isoformat() if valor is not None else None


def _importe(valor):
    return float(Decimal(str(valor)).quantize(DECIMAL_2, rounding=ROUND_HALF_UP))


def _validar_filtros():
    estado = request.args.get("estado", "todas").strip().lower()
    if estado not in ESTADOS_FILTRO:
        raise ErrorValidacionPagoProveedor(
            "estado debe ser pendientes, pagadas, vencidas, por_vencer o todas"
        )
    proveedor_id = request.args.get("proveedor_id")
    if proveedor_id is not None:
        try:
            proveedor_id = int(proveedor_id)
        except ValueError as error:
            raise ErrorValidacionPagoProveedor("proveedor_id debe ser un entero positivo") from error
        if proveedor_id <= 0:
            raise ErrorValidacionPagoProveedor("proveedor_id debe ser un entero positivo")
    desde = _fecha(request.args.get("desde"), "desde")
    hasta = _fecha(request.args.get("hasta"), "hasta")
    if desde and hasta and desde > hasta:
        raise ErrorValidacionPagoProveedor("desde no puede ser posterior a hasta")
    q = request.args.get("q", "").strip()
    if len(q) > 100:
        raise ErrorValidacionPagoProveedor("q no puede superar los 100 caracteres")
    try:
        pagina = int(request.args.get("pagina", "1"))
        limite = int(request.args.get("limite", "20"))
    except ValueError as error:
        raise ErrorValidacionPagoProveedor("pagina y limite deben ser números válidos") from error
    if pagina < 1 or not 1 <= limite <= 100:
        raise ErrorValidacionPagoProveedor("pagina debe ser mayor o igual que 1 y limite entre 1 y 100")
    return estado, proveedor_id, desde, hasta, q, pagina, limite


def _fila_cuenta(fila):
    return {
        "id": fila[0],
        "compra_id": fila[1],
        "proveedor": {"id": fila[2], "razon_social": fila[3], "ruc": fila[4]},
        "documento": f"{fila[5]}-{fila[6]}",
        "tipo_documento": fila[7],
        "monto_original": _importe(fila[8]),
        "saldo": _importe(fila[9]),
        "fecha_emision": _iso(fila[10]),
        "fecha_vencimiento": _iso(fila[11]),
        "estado": fila[12],
        "dias_para_vencer": int(fila[13]) if fila[13] is not None else None,
        "dias_atraso": int(fila[14]) if fila[14] is not None else None,
    }


def _obtener_detalle(cursor, cuenta_id):
    cursor.execute(
        """
        SELECT cxp.id, cxp.compra_id, p.id, p.razon_social, p.ruc,
               c.serie, c.numero, c.tipo_documento, cxp.monto_original,
               cxp.saldo, cxp.fecha_emision, cxp.fecha_vencimiento,
               cxp.estado,
               CASE WHEN cxp.fecha_vencimiento >=
                    (clock_timestamp() AT TIME ZONE 'America/Lima')::date
                    THEN (cxp.fecha_vencimiento -
                          (clock_timestamp() AT TIME ZONE 'America/Lima')::date)
                    ELSE NULL END,
               CASE WHEN cxp.fecha_vencimiento <
                    (clock_timestamp() AT TIME ZONE 'America/Lima')::date
                    THEN ((clock_timestamp() AT TIME ZONE 'America/Lima')::date -
                          cxp.fecha_vencimiento)
                    ELSE NULL END,
               c.fecha_documento, c.condicion_pago, c.plazo_credito_dias,
               c.total, c.ingreso_id
          FROM cuentas_por_pagar AS cxp
          INNER JOIN compras AS c ON c.id = cxp.compra_id
          INNER JOIN proveedores AS p ON p.id = cxp.proveedor_id
         WHERE cxp.id = %s
        """,
        (cuenta_id,),
    )
    fila = cursor.fetchone()
    if fila is None:
        return None
    cursor.execute(
        """
        SELECT id, monto, metodo_pago, referencia_comprobante, observaciones,
               fecha_pago, estado, registrado_por, creado_en, anulado_por,
               anulado_en, motivo_anulacion
          FROM pagos_proveedores
         WHERE cuenta_id = %s
         ORDER BY fecha_pago DESC, id DESC
        """,
        (cuenta_id,),
    )
    pagos = [
        {
            "id": pago[0],
            "monto": _importe(pago[1]),
            "metodo_pago": pago[2],
            "referencia_comprobante": pago[3],
            "observaciones": pago[4],
            "fecha_pago": _iso(pago[5]),
            "estado": pago[6],
            "registrado_por": pago[7],
            "creado_en": _iso(pago[8]),
            "anulado_por": pago[9],
            "anulado_en": _iso(pago[10]),
            "motivo_anulacion": pago[11],
        }
        for pago in cursor.fetchall()
    ]
    return {
        **_fila_cuenta(fila),
        "compra": {
            "id": fila[1],
            "fecha_documento": _iso(fila[15]),
            "condicion_pago": fila[16],
            "plazo_credito_dias": fila[17],
            "total": _importe(fila[18]),
            "ingreso_id": fila[19],
        },
        "pagos": pagos,
    }


def _error_funcion(error):
    mensaje = getattr(getattr(error, "diag", None), "message_primary", None) or str(error)
    texto = mensaje.lower()
    if "no existe" in texto:
        return jsonify({"mensaje": mensaje}), 404
    if any(palabra in texto for palabra in ("no está", "no esta", "supera", "anulado", "anulada")):
        return jsonify({"mensaje": mensaje}), 409
    if any(palabra in texto for palabra in ("monto", "método", "metodo", "referencia", "motivo")):
        return jsonify({"mensaje": mensaje}), 400
    return _error_bd("Error en función de cuentas por pagar")


@cuentas_pagar_bp.get("/api/cuentas-por-pagar")
@requiere_token
@requiere_rol(*ROLES)
def listar_cuentas_por_pagar():
    try:
        estado, proveedor_id, desde, hasta, q, pagina, limite = _validar_filtros()
    except ErrorValidacionPagoProveedor as error:
        return jsonify({"mensaje": str(error)}), 400

    condiciones = []
    parametros = []
    hoy = ahora_lima().date()
    if estado == "pendientes":
        condiciones.append("cxp.estado = 'PENDIENTE' AND cxp.saldo > 0")
    elif estado == "pagadas":
        condiciones.append("cxp.estado = 'PAGADA'")
    elif estado == "vencidas":
        condiciones.append("cxp.estado = 'PENDIENTE' AND cxp.saldo > 0 AND cxp.fecha_vencimiento < %s")
        parametros.append(hoy)
    elif estado == "por_vencer":
        condiciones.append(
            "cxp.estado = 'PENDIENTE' AND cxp.saldo > 0 "
            "AND cxp.fecha_vencimiento >= %s AND cxp.fecha_vencimiento <= %s"
        )
        parametros.extend((hoy, hoy + timedelta(days=DIAS_ALERTA_PAGO_PROVEEDOR)))
    if proveedor_id:
        condiciones.append("cxp.proveedor_id = %s")
        parametros.append(proveedor_id)
    if desde:
        condiciones.append("cxp.fecha_vencimiento >= %s")
        parametros.append(desde)
    if hasta:
        condiciones.append("cxp.fecha_vencimiento <= %s")
        parametros.append(hasta)
    if q:
        condiciones.append("((c.serie || '-' || c.numero) ILIKE %s OR p.razon_social ILIKE %s)")
        patron = f"%{q}%"
        parametros.extend((patron, patron))
    where = f"WHERE {' AND '.join(condiciones)}" if condiciones else ""
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT COUNT(*)
                  FROM cuentas_por_pagar AS cxp
                  INNER JOIN compras AS c ON c.id = cxp.compra_id
                  INNER JOIN proveedores AS p ON p.id = cxp.proveedor_id
                  {where}
                """,
                parametros,
            )
            total = cursor.fetchone()[0]
            cursor.execute(
                f"""
                SELECT cxp.id, cxp.compra_id, p.id, p.razon_social, p.ruc,
                       c.serie, c.numero, c.tipo_documento, cxp.monto_original,
                       cxp.saldo, cxp.fecha_emision, cxp.fecha_vencimiento,
                       cxp.estado,
                       CASE WHEN cxp.fecha_vencimiento >= %s
                            THEN (cxp.fecha_vencimiento - %s) ELSE NULL END,
                       CASE WHEN cxp.fecha_vencimiento < %s
                            THEN (%s - cxp.fecha_vencimiento) ELSE NULL END
                  FROM cuentas_por_pagar AS cxp
                  INNER JOIN compras AS c ON c.id = cxp.compra_id
                  INNER JOIN proveedores AS p ON p.id = cxp.proveedor_id
                  {where}
                 ORDER BY cxp.fecha_vencimiento ASC, cxp.id ASC
                 LIMIT %s OFFSET %s
                """,
                [hoy, hoy, hoy, hoy] + parametros + [limite, (pagina - 1) * limite],
            )
            filas = cursor.fetchall()
    except (ConnectionError, psycopg2.Error):
        return _error_bd("Error al listar cuentas por pagar")
    finally:
        if conexion is not None:
            conexion.close()
    respuesta = jsonify([_fila_cuenta(fila) for fila in filas])
    respuesta.headers["X-Total-Resultados"] = str(total)
    respuesta.headers["X-Pagina"] = str(pagina)
    respuesta.headers["X-Limite"] = str(limite)
    return respuesta


@cuentas_pagar_bp.get("/api/cuentas-por-pagar/resumen")
@requiere_token
@requiere_rol(*ROLES)
def resumen_cuentas_por_pagar():
    hoy = ahora_lima().date()
    limite = hoy + timedelta(days=DIAS_ALERTA_PAGO_PROVEEDOR)
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    COALESCE(SUM(saldo) FILTER (WHERE estado = 'PENDIENTE' AND saldo > 0), 0),
                    COALESCE(SUM(saldo) FILTER (
                        WHERE estado = 'PENDIENTE' AND saldo > 0 AND fecha_vencimiento < %s
                    ), 0),
                    COALESCE(SUM(saldo) FILTER (
                        WHERE estado = 'PENDIENTE' AND saldo > 0
                          AND fecha_vencimiento >= %s AND fecha_vencimiento <= %s
                    ), 0),
                    COUNT(*) FILTER (WHERE estado = 'PENDIENTE' AND saldo > 0),
                    COUNT(*) FILTER (
                        WHERE estado = 'PENDIENTE' AND saldo > 0 AND fecha_vencimiento < %s
                    ),
                    COUNT(*) FILTER (
                        WHERE estado = 'PENDIENTE' AND saldo > 0
                          AND fecha_vencimiento >= %s AND fecha_vencimiento <= %s
                    )
                FROM cuentas_por_pagar
                """,
                (hoy, hoy, limite, hoy, hoy, limite),
            )
            fila = cursor.fetchone()
    except (ConnectionError, psycopg2.Error):
        return _error_bd("Error al calcular resumen de cuentas por pagar")
    finally:
        if conexion is not None:
            conexion.close()
    return jsonify({
        "total_pendiente": _importe(fila[0]),
        "total_vencido": _importe(fila[1]),
        "total_por_vencer": _importe(fila[2]),
        "cuentas_pendientes": int(fila[3] or 0),
        "cuentas_vencidas": int(fila[4] or 0),
        "cuentas_por_vencer": int(fila[5] or 0),
    })


@cuentas_pagar_bp.get("/api/cuentas-por-pagar/<int:cuenta_id>")
@requiere_token
@requiere_rol(*ROLES)
def obtener_cuenta_por_pagar(cuenta_id):
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            detalle = _obtener_detalle(cursor, cuenta_id)
    except (ConnectionError, psycopg2.Error):
        return _error_bd("Error al obtener cuenta por pagar")
    finally:
        if conexion is not None:
            conexion.close()
    if detalle is None:
        return jsonify({"mensaje": "Cuenta por pagar no encontrada"}), 404
    return jsonify(detalle)


@cuentas_pagar_bp.post("/api/cuentas-por-pagar/<int:cuenta_id>/pagos")
@requiere_token
@requiere_rol(*ROLES)
def registrar_pago_proveedor(cuenta_id):
    es_multipart = request.mimetype.startswith("multipart/")
    cuerpo = request.form if es_multipart else (request.get_json(silent=True) or {})
    if not es_multipart and not isinstance(cuerpo, dict):
        return jsonify({"mensaje": "El cuerpo debe ser un objeto JSON"}), 400
    archivo = request.files.get("comprobante") if es_multipart else None
    try:
        monto = _dinero(cuerpo.get("monto"))
        metodo = _texto(cuerpo.get("metodo_pago"), "metodo_pago", 20, True).upper()
        if metodo not in METODOS_PAGO:
            raise ErrorValidacionPagoProveedor("El método de pago no es válido")
        referencia = _texto(cuerpo.get("referencia_comprobante"), "referencia_comprobante", 255)
        if metodo != "EFECTIVO" and (archivo is None or not archivo.filename):
            raise ErrorValidacionPagoProveedor("El comprobante es obligatorio para este método")
        observaciones = _texto(cuerpo.get("observaciones"), "observaciones", 1000)
    except ErrorValidacionPagoProveedor as error:
        return jsonify({"mensaje": str(error)}), 400
    conexion = None
    archivos = []
    confirmado = False
    try:
        comprobante_url = referencia
        total_archivos = 0
        if archivo is not None and archivo.filename:
            comprobante_url, total_archivos = guardar_imagen(
                archivo, "comprobantes", archivos, total_archivos
            )
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                "SELECT fn_registrar_pago_proveedor(%s,%s,%s,%s,%s,%s)",
                (
                    cuenta_id, monto, metodo, comprobante_url, observaciones,
                    request.usuario_actual["usuario_id"],
                ),
            )
            pago_id = cursor.fetchone()[0]
        conexion.commit()
        confirmado = True
    except ValueError as error:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": str(error)}), 400
    except psycopg2.Error as error:
        if conexion is not None:
            conexion.rollback()
        return _error_funcion(error)
    except ConnectionError:
        if conexion is not None:
            conexion.rollback()
        return _error_bd("Error al registrar pago de proveedor")
    finally:
        if conexion is not None:
            conexion.close()
        if not confirmado and archivos:
            borrar_archivos(archivos)
    return jsonify({"mensaje": "Pago registrado correctamente", "pago_id": pago_id}), 201


@cuentas_pagar_bp.post("/api/pagos-proveedores/<int:pago_id>/anular")
@requiere_token
@requiere_rol(*ROLES)
def anular_pago_proveedor(pago_id):
    cuerpo = request.get_json(silent=True) or {}
    if not isinstance(cuerpo, dict):
        return jsonify({"mensaje": "El cuerpo debe ser un objeto JSON"}), 400
    try:
        motivo = _texto(cuerpo.get("motivo"), "motivo", 1000, True)
    except ErrorValidacionPagoProveedor as error:
        return jsonify({"mensaje": str(error)}), 400
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                "SELECT fn_anular_pago_proveedor(%s,%s,%s)",
                (pago_id, motivo, request.usuario_actual["usuario_id"]),
            )
            pago_anulado = cursor.fetchone()[0]
        conexion.commit()
    except psycopg2.Error as error:
        if conexion is not None:
            conexion.rollback()
        return _error_funcion(error)
    except ConnectionError:
        if conexion is not None:
            conexion.rollback()
        return _error_bd("Error al anular pago de proveedor")
    finally:
        if conexion is not None:
            conexion.close()
    return jsonify({"mensaje": "Pago anulado correctamente", "pago_id": pago_anulado})


@cuentas_pagar_bp.get("/api/pagos-proveedores/<int:pago_id>/comprobante")
@requiere_token
@requiere_rol(*ROLES)
def comprobante_pago_proveedor(pago_id):
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                "SELECT referencia_comprobante FROM pagos_proveedores WHERE id = %s",
                (pago_id,),
            )
            fila = cursor.fetchone()
    except (ConnectionError, psycopg2.Error):
        return _error_bd("Error al obtener comprobante de proveedor")
    finally:
        if conexion is not None:
            conexion.close()
    if fila is None or not fila[0]:
        return jsonify({"mensaje": "Comprobante no encontrado"}), 404
    return enviar_archivo_privado(
        fila[0], "comprobantes", "Comprobante no encontrado"
    )
