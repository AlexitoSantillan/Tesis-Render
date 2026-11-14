"""Rutas para compras a proveedores y su recepción de mercadería."""

from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import psycopg2
from flask import Blueprint, current_app, jsonify, request
from psycopg2.extras import Json

from database import get_connection
from utils.decorators import requiere_rol, requiere_token
from utils.tiempo import ahora_lima


compras_bp = Blueprint("compras", __name__)
ROLES_GESTION = ("GERENTE", "ADMIN", "SECRETARIA")
ROLES_CANCELAR = ("GERENTE", "ADMIN")
TIPOS_DOCUMENTO = {"FACTURA", "BOLETA", "GUIA", "OTRO"}
CONDICIONES_PAGO = {"CONTADO", "CREDITO"}
ESTADOS_COMPRA = {"PENDIENTE_RECEPCION", "RECIBIDA", "CANCELADA"}
DECIMAL_2 = Decimal("0.01")
DECIMAL_4 = Decimal("0.0001")


class ErrorValidacionCompra(ValueError):
    """Error de entrada que se devuelve como HTTP 400."""


def _codigo_error_validacion(error):
    return 409 if str(error) == "El proveedor está inactivo" else 400


def _error_bd(mensaje_log):
    current_app.logger.exception(mensaje_log)
    return jsonify({"mensaje": "Error interno del servidor"}), 500


def _texto(datos, nombre, maximo, obligatorio=False):
    valor = datos.get(nombre)
    if valor is None:
        if obligatorio:
            raise ErrorValidacionCompra(f"{nombre} es obligatorio")
        return None
    if not isinstance(valor, str):
        raise ErrorValidacionCompra(f"{nombre} debe ser texto")
    valor = " ".join(valor.strip().upper().split())
    if obligatorio and not valor:
        raise ErrorValidacionCompra(f"{nombre} es obligatorio")
    if len(valor) > maximo:
        raise ErrorValidacionCompra(f"{nombre} no puede superar los {maximo} caracteres")
    return valor or None


def _entero(valor, nombre, minimo=1, maximo=None):
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ErrorValidacionCompra(f"{nombre} debe ser un entero")
    if valor < minimo or (maximo is not None and valor > maximo):
        limite = f" y menor o igual que {maximo}" if maximo is not None else ""
        raise ErrorValidacionCompra(f"{nombre} debe ser mayor o igual que {minimo}{limite}")
    return valor


def _decimal(valor, nombre, max_decimales, minimo=Decimal("0")):
    if isinstance(valor, bool) or valor is None:
        raise ErrorValidacionCompra(f"{nombre} debe ser un número válido")
    try:
        resultado = Decimal(str(valor))
    except (InvalidOperation, ValueError) as error:
        raise ErrorValidacionCompra(f"{nombre} debe ser un número válido") from error
    if not resultado.is_finite() or resultado < minimo:
        raise ErrorValidacionCompra(f"{nombre} debe ser mayor o igual que {minimo}")
    if abs(resultado.as_tuple().exponent) > max_decimales:
        raise ErrorValidacionCompra(
            f"{nombre} no puede tener más de {max_decimales} decimales"
        )
    cuantizador = DECIMAL_4 if max_decimales == 4 else DECIMAL_2
    return resultado.quantize(cuantizador, rounding=ROUND_HALF_UP)


def _fecha(valor, nombre, obligatoria=True):
    if valor is None or valor == "":
        if obligatoria:
            raise ErrorValidacionCompra(f"{nombre} es obligatoria")
        return None
    if not isinstance(valor, str):
        raise ErrorValidacionCompra(f"{nombre} debe tener formato YYYY-MM-DD")
    try:
        return date.fromisoformat(valor)
    except ValueError as error:
        raise ErrorValidacionCompra(
            f"{nombre} debe tener formato YYYY-MM-DD"
        ) from error


def _validar_lineas(lineas):
    if not isinstance(lineas, list) or not lineas:
        raise ErrorValidacionCompra("Debe enviar al menos una línea de compra")
    resultado = []
    vistos = set()
    for indice, linea in enumerate(lineas, start=1):
        if not isinstance(linea, dict):
            raise ErrorValidacionCompra(f"La línea {indice} no es válida")
        campos = {
            "producto_id", "presentacion_id", "cantidad", "costo_unitario",
            "fecha_vencimiento", "codigo_lote",
        }
        if set(linea) - campos:
            raise ErrorValidacionCompra(f"La línea {indice} contiene campos no permitidos")
        producto_id = _entero(linea.get("producto_id"), "producto_id")
        presentacion_id = _entero(linea.get("presentacion_id"), "presentacion_id")
        cantidad = _entero(linea.get("cantidad"), "cantidad")
        clave = (producto_id, presentacion_id)
        if clave in vistos:
            raise ErrorValidacionCompra(
                "No se puede repetir producto y presentación en una compra"
            )
        vistos.add(clave)
        costo = _decimal(linea.get("costo_unitario"), "costo_unitario", 4)
        fecha_vencimiento = _fecha(
            linea.get("fecha_vencimiento"), "fecha_vencimiento", False
        )
        codigo_lote = _texto(linea, "codigo_lote", 40)
        subtotal_linea = (costo * cantidad).quantize(
            DECIMAL_2, rounding=ROUND_HALF_UP
        )
        resultado.append({
            "producto_id": producto_id,
            "presentacion_id": presentacion_id,
            "cantidad": cantidad,
            "costo_unitario": costo,
            "subtotal_linea": subtotal_linea,
            "fecha_vencimiento": fecha_vencimiento,
            "codigo_lote": codigo_lote,
        })
    return resultado


def _validar_cabecera(cuerpo, proveedor_plazo=None, actual=None):
    parcial = actual is not None
    if not isinstance(cuerpo, dict):
        raise ErrorValidacionCompra("El cuerpo debe ser un objeto JSON")
    campos = {
        "proveedor_id", "tipo_documento", "serie", "numero", "fecha_documento",
        "condicion_pago", "plazo_credito_dias", "igv_monto", "observaciones",
        "detalles",
    }
    if set(cuerpo) - campos:
        raise ErrorValidacionCompra("El cuerpo contiene campos no permitidos")

    base = dict(actual or {})
    if "proveedor_id" in cuerpo or not parcial:
        base["proveedor_id"] = _entero(cuerpo.get("proveedor_id"), "proveedor_id")
    if "tipo_documento" in cuerpo or not parcial:
        tipo = _texto(cuerpo, "tipo_documento", 10, True)
        if tipo not in TIPOS_DOCUMENTO:
            raise ErrorValidacionCompra(
                "tipo_documento debe ser FACTURA, BOLETA, GUIA u OTRO"
            )
        base["tipo_documento"] = tipo
    if "serie" in cuerpo or not parcial:
        base["serie"] = _texto(cuerpo, "serie", 20, True)
    if "numero" in cuerpo or not parcial:
        base["numero"] = _texto(cuerpo, "numero", 30, True)
    if "fecha_documento" in cuerpo or not parcial:
        base["fecha_documento"] = _fecha(cuerpo.get("fecha_documento"), "fecha_documento")
    if "condicion_pago" in cuerpo or not parcial:
        condicion = _texto(cuerpo, "condicion_pago", 10, True)
        if condicion not in CONDICIONES_PAGO:
            raise ErrorValidacionCompra("condicion_pago debe ser CONTADO o CREDITO")
        base["condicion_pago"] = condicion
    if "plazo_credito_dias" in cuerpo:
        base["plazo_credito_dias"] = _entero(
            cuerpo["plazo_credito_dias"], "plazo_credito_dias", 0, 365
        )
    elif not parcial:
        base["plazo_credito_dias"] = proveedor_plazo or 0
    if "igv_monto" in cuerpo or not parcial:
        base["igv_monto"] = _decimal(cuerpo.get("igv_monto", 0), "igv_monto", 2)
    if "observaciones" in cuerpo or not parcial:
        base["observaciones"] = _texto(cuerpo, "observaciones", 2000)

    if base["condicion_pago"] == "CONTADO":
        if base.get("plazo_credito_dias", 0) != 0:
            raise ErrorValidacionCompra(
                "Una compra CONTADO debe tener plazo_credito_dias igual a 0"
            )
        base["plazo_credito_dias"] = 0
    elif base.get("plazo_credito_dias", 0) <= 0:
        raise ErrorValidacionCompra(
            "Una compra CREDITO debe tener plazo_credito_dias mayor que 0"
        )
    return base


def _verificar_filtros():
    estado = request.args.get("estado", "todos").strip().upper()
    if estado != "TODOS" and estado not in ESTADOS_COMPRA:
        raise ErrorValidacionCompra(
            "estado debe ser PENDIENTE_RECEPCION, RECIBIDA, CANCELADA o todos"
        )
    condicion = request.args.get("condicion_pago", "").strip().upper() or None
    if condicion is not None and condicion not in CONDICIONES_PAGO:
        raise ErrorValidacionCompra("condicion_pago debe ser CONTADO o CREDITO")
    proveedor_id = request.args.get("proveedor_id")
    if proveedor_id is not None:
        try:
            proveedor_id = _entero(int(proveedor_id), "proveedor_id")
        except ValueError as error:
            raise ErrorValidacionCompra("proveedor_id debe ser un entero positivo") from error
    desde = _fecha(request.args.get("desde"), "desde", False)
    hasta = _fecha(request.args.get("hasta"), "hasta", False)
    if desde and hasta and desde > hasta:
        raise ErrorValidacionCompra("desde no puede ser posterior a hasta")
    q = request.args.get("q", "").strip()
    if len(q) > 100:
        raise ErrorValidacionCompra("q no puede superar los 100 caracteres")
    try:
        pagina = int(request.args.get("pagina", "1"))
        limite = int(request.args.get("limite", "20"))
    except ValueError as error:
        raise ErrorValidacionCompra("pagina y limite deben ser números válidos") from error
    if pagina < 1 or not 1 <= limite <= 100:
        raise ErrorValidacionCompra("pagina debe ser mayor o igual que 1 y limite entre 1 y 100")
    return estado, condicion, proveedor_id, desde, hasta, q, pagina, limite


def _iso(valor):
    return valor.isoformat() if valor is not None else None


def _importe(valor):
    return float(Decimal(str(valor)).quantize(DECIMAL_2, rounding=ROUND_HALF_UP))


def _resumen_fila(fila):
    return {
        "id": fila[0],
        "proveedor": {"id": fila[1], "razon_social": fila[2]},
        "tipo_documento": fila[3],
        "serie": fila[4],
        "numero": fila[5],
        "fecha_documento": _iso(fila[6]),
        "condicion_pago": fila[7],
        "plazo_credito_dias": fila[8],
        "subtotal": _importe(fila[9]),
        "igv_monto": _importe(fila[10]),
        "total": _importe(fila[11]),
        "estado": fila[12],
        "fecha_vencimiento_pago": _iso(fila[13]),
        "ingreso_id": fila[14],
        "observaciones": fila[15],
        "creado_en": _iso(fila[16]),
        "actualizado_en": _iso(fila[17]),
        "cantidad_lineas": int(fila[18]),
    }


def _obtener_detalle(cursor, compra_id):
    cursor.execute(
        """
        SELECT c.id, c.proveedor_id, p.ruc, p.razon_social, p.nombre_comercial,
               c.tipo_documento, c.serie, c.numero, c.fecha_documento,
               c.condicion_pago, c.plazo_credito_dias, c.subtotal, c.igv_monto,
               c.total, c.estado, c.fecha_vencimiento_pago, c.ingreso_id,
               c.observaciones, c.motivo_cancelacion, c.creado_por, c.creado_en,
               c.actualizado_en, c.recibida_por, c.recibida_en,
               c.cancelada_por, c.cancelada_en
          FROM compras AS c
          INNER JOIN proveedores AS p ON p.id = c.proveedor_id
         WHERE c.id = %s
        """,
        (compra_id,),
    )
    fila = cursor.fetchone()
    if fila is None:
        return None
    cursor.execute(
        """
        SELECT d.id, d.producto_id, pr.codigo, pr.nombre,
               d.presentacion_id, ps.codigo, ps.nombre, d.cantidad,
               d.costo_unitario, d.subtotal_linea, d.fecha_vencimiento,
               d.codigo_lote
          FROM compra_detalles AS d
          INNER JOIN productos AS pr ON pr.id = d.producto_id
          INNER JOIN presentaciones AS ps ON ps.id = d.presentacion_id
         WHERE d.compra_id = %s
         ORDER BY d.id
        """,
        (compra_id,),
    )
    detalles = []
    for linea in cursor.fetchall():
        detalles.append({
            "id": linea[0],
            "producto": {"id": linea[1], "codigo": linea[2], "nombre": linea[3]},
            "presentacion": {"id": linea[4], "codigo": linea[5], "nombre": linea[6]},
            "cantidad": linea[7],
            "costo_unitario": float(linea[8]),
            "subtotal_linea": _importe(linea[9]),
            "fecha_vencimiento": _iso(linea[10]),
            "codigo_lote": linea[11],
        })
    cursor.execute(
        """
        SELECT id, estado, monto_original, saldo, fecha_emision,
               fecha_vencimiento
          FROM cuentas_por_pagar
         WHERE compra_id = %s
        """,
        (compra_id,),
    )
    cuenta = cursor.fetchone()
    cuenta_json = None
    if cuenta is not None:
        cuenta_json = {
            "id": cuenta[0],
            "estado": cuenta[1],
            "monto_original": float(cuenta[2]),
            "saldo": float(cuenta[3]),
            "fecha_emision": _iso(cuenta[4]),
            "fecha_vencimiento": _iso(cuenta[5]),
        }
    return {
        "id": fila[0],
        "proveedor": {
            "id": fila[1],
            "ruc": fila[2],
            "razon_social": fila[3],
            "nombre_comercial": fila[4],
        },
        "tipo_documento": fila[5],
        "serie": fila[6],
        "numero": fila[7],
        "fecha_documento": _iso(fila[8]),
        "condicion_pago": fila[9],
        "plazo_credito_dias": fila[10],
        "subtotal": _importe(fila[11]),
        "igv_monto": _importe(fila[12]),
        "total": _importe(fila[13]),
        "estado": fila[14],
        "fecha_vencimiento_pago": _iso(fila[15]),
        "ingreso_id": fila[16],
        "observaciones": fila[17],
        "motivo_cancelacion": fila[18],
        "creado_por": fila[19],
        "creado_en": _iso(fila[20]),
        "actualizado_en": _iso(fila[21]),
        "recibida_por": fila[22],
        "recibida_en": _iso(fila[23]),
        "cancelada_por": fila[24],
        "cancelada_en": _iso(fila[25]),
        "cuenta_por_pagar": cuenta_json,
        "detalles": detalles,
    }


def _obtener_proveedor(cursor, proveedor_id, exigir_activo=True):
    cursor.execute(
        "SELECT id, razon_social, plazo_credito_dias, activo FROM proveedores WHERE id = %s",
        (proveedor_id,),
    )
    fila = cursor.fetchone()
    if fila is None:
        raise ErrorValidacionCompra("El proveedor no existe")
    if exigir_activo and not fila[3]:
        raise ErrorValidacionCompra("El proveedor está inactivo")
    return fila


def _validar_productos(cursor, lineas):
    for linea in lineas:
        cursor.execute(
            """
            SELECT p.activo, pp.activo
              FROM productos AS p
              INNER JOIN producto_presentaciones AS pp
                      ON pp.producto_id = p.id
                     AND pp.presentacion_id = %s
             WHERE p.id = %s
            """,
            (linea["presentacion_id"], linea["producto_id"]),
        )
        fila = cursor.fetchone()
        if fila is None:
            raise ErrorValidacionCompra(
                "El producto o la presentación no existe o no están vinculados"
            )
        if not fila[0]:
            raise ErrorValidacionCompra("El producto está inactivo")
        if not fila[1]:
            raise ErrorValidacionCompra("La presentación está inactiva")


def _duplicado(cursor, datos, excluir_id=None):
    sql = """
        SELECT id, estado
          FROM compras
         WHERE proveedor_id = %s AND tipo_documento = %s
           AND serie = %s AND numero = %s AND estado <> 'CANCELADA'
    """
    parametros = [datos["proveedor_id"], datos["tipo_documento"], datos["serie"], datos["numero"]]
    if excluir_id is not None:
        sql += " AND id <> %s"
        parametros.append(excluir_id)
    cursor.execute(sql, parametros)
    return cursor.fetchone()


def _respuesta_duplicado(fila):
    return jsonify({
        "mensaje": "Ya existe una compra no cancelada con ese documento",
        "codigo": "COMPRA_DUPLICADA",
        "compra_existente": {"id": fila[0], "estado": fila[1]},
    }), 409


def _insertar_detalles(cursor, compra_id, lineas):
    for linea in lineas:
        cursor.execute(
            """
            INSERT INTO compra_detalles (
                compra_id, producto_id, presentacion_id, cantidad,
                costo_unitario, subtotal_linea, fecha_vencimiento, codigo_lote
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                compra_id, linea["producto_id"], linea["presentacion_id"],
                linea["cantidad"], linea["costo_unitario"],
                linea["subtotal_linea"], linea["fecha_vencimiento"],
                linea["codigo_lote"],
            ),
        )


def _preparar_compra(cuerpo, proveedor_plazo=None, actual=None):
    cabecera = _validar_cabecera(cuerpo, proveedor_plazo, actual)
    lineas = None
    if "detalles" in cuerpo:
        lineas = _validar_lineas(cuerpo["detalles"])
    elif actual is None:
        raise ErrorValidacionCompra("Debe enviar detalles")
    if lineas is not None:
        subtotal = sum((linea["subtotal_linea"] for linea in lineas), Decimal("0"))
        subtotal = subtotal.quantize(DECIMAL_2, rounding=ROUND_HALF_UP)
        cabecera["subtotal"] = subtotal
        cabecera["total"] = (subtotal + cabecera["igv_monto"]).quantize(
            DECIMAL_2, rounding=ROUND_HALF_UP
        )
    elif actual is not None:
        cabecera["subtotal"] = actual["subtotal"]
        cabecera["total"] = (actual["subtotal"] + cabecera["igv_monto"]).quantize(
            DECIMAL_2, rounding=ROUND_HALF_UP
        )
    return cabecera, lineas


@compras_bp.post("/api/compras")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def crear_compra():
    cuerpo = request.get_json(silent=True) or {}
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            proveedor_id = cuerpo.get("proveedor_id") if isinstance(cuerpo, dict) else None
            proveedor_id = _entero(proveedor_id, "proveedor_id")
            proveedor = _obtener_proveedor(cursor, proveedor_id)
            cabecera, lineas = _preparar_compra(cuerpo, proveedor[2])
            duplicado = _duplicado(cursor, cabecera)
            if duplicado:
                conexion.rollback()
                return _respuesta_duplicado(duplicado)
            _validar_productos(cursor, lineas)
            ahora = ahora_lima()
            cursor.execute(
                """
                INSERT INTO compras (
                    proveedor_id, tipo_documento, serie, numero, fecha_documento,
                    condicion_pago, plazo_credito_dias, subtotal, igv_monto, total,
                    observaciones, creado_por, creado_en, actualizado_en
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    cabecera["proveedor_id"], cabecera["tipo_documento"],
                    cabecera["serie"], cabecera["numero"], cabecera["fecha_documento"],
                    cabecera["condicion_pago"], cabecera["plazo_credito_dias"],
                    cabecera["subtotal"], cabecera["igv_monto"], cabecera["total"],
                    cabecera["observaciones"], request.usuario_actual["usuario_id"],
                    ahora, ahora,
                ),
            )
            compra_id = cursor.fetchone()[0]
            _insertar_detalles(cursor, compra_id, lineas)
        conexion.commit()
    except ErrorValidacionCompra as error:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": str(error)}), _codigo_error_validacion(error)
    except psycopg2.errors.UniqueViolation:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": "Ya existe una compra no cancelada con ese documento", "codigo": "COMPRA_DUPLICADA"}), 409
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_bd("Error al crear compra")
    finally:
        if conexion is not None:
            conexion.close()
    return jsonify({"mensaje": "Compra creada correctamente", "id": compra_id}), 201


@compras_bp.get("/api/compras")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def listar_compras():
    try:
        estado, condicion, proveedor_id, desde, hasta, q, pagina, limite = _verificar_filtros()
    except ErrorValidacionCompra as error:
        return jsonify({"mensaje": str(error)}), 400
    condiciones, parametros = [], []
    if estado != "TODOS":
        condiciones.append("c.estado = %s")
        parametros.append(estado)
    if condicion:
        condiciones.append("c.condicion_pago = %s")
        parametros.append(condicion)
    if proveedor_id:
        condiciones.append("c.proveedor_id = %s")
        parametros.append(proveedor_id)
    if desde:
        condiciones.append("c.fecha_documento >= %s")
        parametros.append(desde)
    if hasta:
        condiciones.append("c.fecha_documento <= %s")
        parametros.append(hasta)
    if q:
        condiciones.append("(c.serie ILIKE %s OR c.numero ILIKE %s)")
        patron = f"%{q}%"
        parametros.extend([patron, patron])
    where = f" WHERE {' AND '.join(condiciones)}" if condiciones else ""
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(f"SELECT COUNT(*) FROM compras AS c{where}", parametros)
            total = cursor.fetchone()[0]
            cursor.execute(
                f"""
                SELECT c.id, c.proveedor_id, p.razon_social, c.tipo_documento,
                       c.serie, c.numero, c.fecha_documento, c.condicion_pago,
                       c.plazo_credito_dias, c.subtotal, c.igv_monto, c.total,
                       c.estado, c.fecha_vencimiento_pago, c.ingreso_id,
                       c.observaciones, c.creado_en, c.actualizado_en,
                       COUNT(d.id)
                  FROM compras AS c
                  INNER JOIN proveedores AS p ON p.id = c.proveedor_id
                  LEFT JOIN compra_detalles AS d ON d.compra_id = c.id
                  {where}
                 GROUP BY c.id, p.razon_social
                 ORDER BY c.fecha_documento DESC, c.id DESC
                 LIMIT %s OFFSET %s
                """,
                parametros + [limite, (pagina - 1) * limite],
            )
            filas = cursor.fetchall()
    except (ConnectionError, psycopg2.Error):
        return _error_bd("Error al listar compras")
    finally:
        if conexion is not None:
            conexion.close()
    respuesta = jsonify([_resumen_fila(fila) for fila in filas])
    respuesta.headers["X-Total-Resultados"] = str(total)
    respuesta.headers["X-Pagina"] = str(pagina)
    respuesta.headers["X-Limite"] = str(limite)
    return respuesta


@compras_bp.get("/api/compras/<int:compra_id>")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def obtener_compra(compra_id):
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            detalle = _obtener_detalle(cursor, compra_id)
    except (ConnectionError, psycopg2.Error):
        return _error_bd("Error al obtener compra")
    finally:
        if conexion is not None:
            conexion.close()
    if detalle is None:
        return jsonify({"mensaje": "Compra no encontrada"}), 404
    if request.usuario_actual["rol"] == "SECRETARIA":
        detalle.pop("cuenta_por_pagar", None)
    return jsonify(detalle)


@compras_bp.put("/api/compras/<int:compra_id>")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def actualizar_compra(compra_id):
    cuerpo = request.get_json(silent=True) or {}
    if not isinstance(cuerpo, dict):
        return jsonify({"mensaje": "El cuerpo debe ser un objeto JSON"}), 400
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT * FROM compras WHERE id = %s FOR UPDATE", (compra_id,))
            fila = cursor.fetchone()
            if fila is None:
                conexion.rollback()
                return jsonify({"mensaje": "Compra no encontrada"}), 404
            if fila[11] != "PENDIENTE_RECEPCION":
                conexion.rollback()
                return jsonify({"mensaje": "Solo se puede editar una compra pendiente de recepción"}), 409
            columnas = [
                "id", "proveedor_id", "tipo_documento", "serie", "numero",
                "fecha_documento", "condicion_pago", "plazo_credito_dias",
                "subtotal", "igv_monto", "total", "estado", "fecha_vencimiento_pago",
                "ingreso_id", "observaciones", "motivo_cancelacion", "creado_por",
                "creado_en", "actualizado_en", "recibida_por", "recibida_en",
                "cancelada_por", "cancelada_en",
            ]
            actual = dict(zip(columnas, fila))
            candidato_proveedor_id = cuerpo.get("proveedor_id", actual["proveedor_id"])
            candidato_proveedor_id = _entero(candidato_proveedor_id, "proveedor_id")
            proveedor = _obtener_proveedor(cursor, candidato_proveedor_id)
            cabecera, lineas = _preparar_compra(cuerpo, proveedor[2], actual)
            duplicado = _duplicado(cursor, cabecera, compra_id)
            if duplicado:
                conexion.rollback()
                return _respuesta_duplicado(duplicado)
            if lineas is not None:
                _validar_productos(cursor, lineas)
                cabecera["subtotal"] = sum((x["subtotal_linea"] for x in lineas), Decimal("0")).quantize(DECIMAL_2)
                cabecera["total"] = (cabecera["subtotal"] + cabecera["igv_monto"]).quantize(DECIMAL_2)
                cursor.execute("DELETE FROM compra_detalles WHERE compra_id = %s", (compra_id,))
                _insertar_detalles(cursor, compra_id, lineas)
            ahora = ahora_lima()
            cursor.execute(
                """
                UPDATE compras
                   SET proveedor_id = %s, tipo_documento = %s, serie = %s,
                       numero = %s, fecha_documento = %s, condicion_pago = %s,
                       plazo_credito_dias = %s, subtotal = %s, igv_monto = %s,
                       total = %s, observaciones = %s, actualizado_en = %s
                 WHERE id = %s
                """,
                (
                    cabecera["proveedor_id"], cabecera["tipo_documento"], cabecera["serie"],
                    cabecera["numero"], cabecera["fecha_documento"], cabecera["condicion_pago"],
                    cabecera["plazo_credito_dias"], cabecera["subtotal"], cabecera["igv_monto"],
                    cabecera["total"], cabecera["observaciones"], ahora, compra_id,
                ),
            )
        conexion.commit()
    except ErrorValidacionCompra as error:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": str(error)}), _codigo_error_validacion(error)
    except psycopg2.errors.UniqueViolation:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": "Ya existe una compra no cancelada con ese documento", "codigo": "COMPRA_DUPLICADA"}), 409
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_bd("Error al actualizar compra")
    finally:
        if conexion is not None:
            conexion.close()
    return jsonify({"mensaje": "Compra actualizada correctamente", "id": compra_id})


def _lineas_recepcion(cuerpo):
    if cuerpo in ({}, None):
        return []
    if isinstance(cuerpo, list):
        lineas = cuerpo
    elif isinstance(cuerpo, dict):
        lineas = cuerpo.get("lineas", [])
    else:
        raise ErrorValidacionCompra("El cuerpo debe ser un objeto con lineas")
    if not isinstance(lineas, list):
        raise ErrorValidacionCompra("lineas debe ser una lista")
    resultado = []
    vistos = set()
    for linea in lineas:
        if not isinstance(linea, dict):
            raise ErrorValidacionCompra("Las líneas de recepción no son válidas")
        permitidos = {"compra_detalle_id", "fecha_vencimiento", "codigo_lote"}
        if set(linea) - permitidos:
            raise ErrorValidacionCompra("La línea de recepción contiene campos no permitidos")
        detalle_id = _entero(linea.get("compra_detalle_id"), "compra_detalle_id")
        if detalle_id in vistos:
            raise ErrorValidacionCompra("La recepción contiene líneas repetidas")
        vistos.add(detalle_id)
        resultado.append({
            "compra_detalle_id": detalle_id,
            "fecha_vencimiento": (
                _fecha(linea.get("fecha_vencimiento"), "fecha_vencimiento", False).isoformat()
                if linea.get("fecha_vencimiento") not in (None, "") else None
            ),
            "codigo_lote": _texto(linea, "codigo_lote", 40),
        })
    return resultado


def _error_recibir(error):
    mensaje = getattr(getattr(error, "diag", None), "message_primary", None) or str(error)
    if "no existe" in mensaje.lower():
        return jsonify({"mensaje": mensaje}), 404
    if "no está pendiente" in mensaje.lower() or "no esta pendiente" in mensaje.lower():
        return jsonify({"mensaje": mensaje}), 409
    if any(texto in mensaje.lower() for texto in ("fecha de vencimiento", "línea", "linea", "json")):
        return jsonify({"mensaje": mensaje}), 400
    return _error_bd("Error al recibir compra")


@compras_bp.post("/api/compras/<int:compra_id>/recibir")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def recibir_compra(compra_id):
    try:
        lineas = _lineas_recepcion(request.get_json(silent=True))
    except ErrorValidacionCompra as error:
        return jsonify({"mensaje": str(error)}), 400
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                "SELECT fn_recibir_compra(%s, %s, %s)",
                (compra_id, request.usuario_actual["usuario_id"], Json(lineas)),
            )
            ingreso_id = cursor.fetchone()[0]
        conexion.commit()
    except psycopg2.Error as error:
        if conexion is not None:
            conexion.rollback()
        return _error_recibir(error)
    except ConnectionError:
        if conexion is not None:
            conexion.rollback()
        return _error_bd("Error al recibir compra")
    finally:
        if conexion is not None:
            conexion.close()
    return jsonify({"mensaje": "Compra recibida correctamente", "id": compra_id, "ingreso_id": ingreso_id})


@compras_bp.post("/api/compras/<int:compra_id>/cancelar")
@requiere_token
@requiere_rol(*ROLES_CANCELAR)
def cancelar_compra(compra_id):
    cuerpo = request.get_json(silent=True) or {}
    if not isinstance(cuerpo, dict):
        return jsonify({"mensaje": "El cuerpo debe ser un objeto JSON"}), 400
    try:
        motivo = _texto(cuerpo, "motivo", 1000, True)
    except ErrorValidacionCompra as error:
        return jsonify({"mensaje": str(error)}), 400
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT estado FROM compras WHERE id = %s FOR UPDATE", (compra_id,))
            fila = cursor.fetchone()
            if fila is None:
                conexion.rollback()
                return jsonify({"mensaje": "Compra no encontrada"}), 404
            if fila[0] != "PENDIENTE_RECEPCION":
                conexion.rollback()
                return jsonify({"mensaje": "Solo se puede cancelar una compra pendiente de recepción"}), 409
            ahora = ahora_lima()
            cursor.execute(
                """
                UPDATE compras
                   SET estado = 'CANCELADA', motivo_cancelacion = %s,
                       cancelada_por = %s, cancelada_en = %s, actualizado_en = %s
                 WHERE id = %s
                """,
                (motivo, request.usuario_actual["usuario_id"], ahora, ahora, compra_id),
            )
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_bd("Error al cancelar compra")
    finally:
        if conexion is not None:
            conexion.close()
    return jsonify({"mensaje": "Compra cancelada correctamente", "id": compra_id})
