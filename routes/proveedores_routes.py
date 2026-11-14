"""CRUD del catálogo de proveedores."""

import re

import psycopg2
from flask import Blueprint, current_app, jsonify, request

from database import get_connection
from utils.decorators import requiere_rol, requiere_token
from utils.documentos import normalizar_documento, validar_ruc
from utils.tiempo import ahora_lima


proveedores_bp = Blueprint("proveedores", __name__)
ROLES_GESTION = ("GERENTE", "ADMIN", "SECRETARIA")
ROLES_ESTADO = ("GERENTE", "ADMIN")
ESTADOS_VALIDOS = {"activos", "inactivos", "todos"}
CORREO_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
TELEFONO_RE = re.compile(r"^[0-9+()\-\s]{7,20}$")


class ErrorValidacionProveedor(ValueError):
    """Error de entrada que se devuelve como HTTP 400."""


def _error_bd(mensaje_log):
    current_app.logger.exception(mensaje_log)
    return jsonify({"mensaje": "Error interno del servidor"}), 500


def _texto(datos, nombre, maximo, obligatorio=False):
    valor = datos.get(nombre)
    if valor is None:
        if obligatorio:
            raise ErrorValidacionProveedor(f"{nombre} es obligatorio")
        return None
    if not isinstance(valor, str):
        raise ErrorValidacionProveedor(f"{nombre} debe ser texto")
    valor = " ".join(valor.strip().upper().split())
    if obligatorio and not valor:
        raise ErrorValidacionProveedor(f"{nombre} es obligatorio")
    if len(valor) > maximo:
        raise ErrorValidacionProveedor(f"{nombre} no puede superar los {maximo} caracteres")
    return valor or None


def _normalizar_ruc(valor):
    if not isinstance(valor, str):
        raise ErrorValidacionProveedor("ruc debe ser texto")
    ruc = normalizar_documento(valor)
    if not validar_ruc(ruc):
        raise ErrorValidacionProveedor("El RUC no es válido: revisa el número")
    return ruc


def _numero(datos, nombre, minimo, maximo, defecto=None):
    valor = datos.get(nombre, defecto)
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ErrorValidacionProveedor(f"{nombre} debe ser un entero")
    if not minimo <= valor <= maximo:
        raise ErrorValidacionProveedor(f"{nombre} debe estar entre {minimo} y {maximo}")
    return valor


def _validar_payload(datos, parcial=False, actual=None):
    if not isinstance(datos, dict):
        raise ErrorValidacionProveedor("El cuerpo debe ser un objeto JSON")

    campos = {
        "ruc", "razon_social", "nombre_comercial", "contacto_nombre",
        "telefono", "correo", "direccion", "plazo_credito_dias",
        "dias_entrega", "observaciones",
    }
    desconocidos = set(datos) - campos
    if desconocidos:
        raise ErrorValidacionProveedor("El cuerpo contiene campos no permitidos")

    if parcial:
        resultado = dict(actual or {})
        if "ruc" in datos:
            resultado["ruc"] = _normalizar_ruc(datos["ruc"])
        for nombre, maximo in (
            ("razon_social", 150), ("nombre_comercial", 150),
            ("contacto_nombre", 100), ("direccion", 200),
            ("observaciones", 500),
        ):
            if nombre in datos:
                resultado[nombre] = _texto(datos, nombre, maximo, nombre == "razon_social")
        if "telefono" in datos:
            resultado["telefono"] = _texto(datos, "telefono", 20)
            if resultado["telefono"] and (
                not TELEFONO_RE.fullmatch(resultado["telefono"])
                or len(re.sub(r"\D", "", resultado["telefono"])) < 7
            ):
                raise ErrorValidacionProveedor("telefono no tiene un formato válido")
        if "correo" in datos:
            resultado["correo"] = _texto(datos, "correo", 120)
            if resultado["correo"] and not CORREO_RE.fullmatch(resultado["correo"].lower()):
                raise ErrorValidacionProveedor("correo no tiene un formato válido")
        if "plazo_credito_dias" in datos:
            resultado["plazo_credito_dias"] = _numero(datos, "plazo_credito_dias", 0, 365)
        if "dias_entrega" in datos:
            resultado["dias_entrega"] = _numero(datos, "dias_entrega", 0, 90)
        return resultado

    resultado = {
        "ruc": _normalizar_ruc(datos.get("ruc")),
        "razon_social": _texto(datos, "razon_social", 150, True),
        "nombre_comercial": _texto(datos, "nombre_comercial", 150),
        "contacto_nombre": _texto(datos, "contacto_nombre", 100),
        "telefono": _texto(datos, "telefono", 20),
        "correo": _texto(datos, "correo", 120),
        "direccion": _texto(datos, "direccion", 200),
        "plazo_credito_dias": _numero(datos, "plazo_credito_dias", 0, 365, 0),
        "dias_entrega": _numero(datos, "dias_entrega", 0, 90, 6),
        "observaciones": _texto(datos, "observaciones", 500),
    }
    if resultado["telefono"] and (
        not TELEFONO_RE.fullmatch(resultado["telefono"])
        or len(re.sub(r"\D", "", resultado["telefono"])) < 7
    ):
        raise ErrorValidacionProveedor("telefono no tiene un formato válido")
    if resultado["correo"] and not CORREO_RE.fullmatch(resultado["correo"].lower()):
        raise ErrorValidacionProveedor("correo no tiene un formato válido")
    return resultado


def _iso(valor):
    return valor.isoformat() if valor is not None else None


def _serializar(fila, productos_vinculados=None):
    resultado = {
        "id": fila[0],
        "ruc": fila[1],
        "razon_social": fila[2],
        "nombre_comercial": fila[3],
        "contacto_nombre": fila[4],
        "telefono": fila[5],
        "correo": fila[6],
        "direccion": fila[7],
        "plazo_credito_dias": fila[8],
        "dias_entrega": fila[9],
        "observaciones": fila[10],
        "activo": bool(fila[11]),
        "creado_en": _iso(fila[12]),
        "actualizado_en": _iso(fila[13]),
    }
    if productos_vinculados is not None:
        resultado["productos_vinculados"] = int(productos_vinculados)
    return resultado


SELECT_BASE = """
    SELECT id, ruc, razon_social, nombre_comercial, contacto_nombre,
           telefono, correo, direccion, plazo_credito_dias, dias_entrega,
           observaciones, activo, creado_en, actualizado_en
    FROM proveedores
"""


def _duplicado(cursor, ruc, excluir_id=None):
    consulta = "SELECT id, razon_social, activo FROM proveedores WHERE ruc = %s"
    parametros = [ruc]
    if excluir_id is not None:
        consulta += " AND id <> %s"
        parametros.append(excluir_id)
    cursor.execute(consulta, parametros)
    return cursor.fetchone()


def _respuesta_duplicado(fila):
    return jsonify({
        "mensaje": f"Ya existe un proveedor con el RUC {fila[0]}: {fila[1]}",
        "codigo": "RUC_DUPLICADO",
        "proveedor_existente": {
            "id": fila[0],
            "razon_social": fila[1],
            "activo": bool(fila[2]),
        },
    }), 409


@proveedores_bp.post("/api/proveedores")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def crear_proveedor():
    try:
        datos = _validar_payload(request.get_json(silent=True) or {})
    except ErrorValidacionProveedor as error:
        return jsonify({"mensaje": str(error)}), 400

    conexion = None
    try:
        ahora = ahora_lima()
        conexion = get_connection()
        with conexion.cursor() as cursor:
            duplicado = _duplicado(cursor, datos["ruc"])
            if duplicado:
                conexion.rollback()
                return _respuesta_duplicado(duplicado)
            cursor.execute(
                """
                INSERT INTO proveedores (
                    ruc, razon_social, nombre_comercial, contacto_nombre,
                    telefono, correo, direccion, plazo_credito_dias,
                    dias_entrega, observaciones, creado_por, creado_en,
                    actualizado_en
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    datos["ruc"], datos["razon_social"], datos["nombre_comercial"],
                    datos["contacto_nombre"], datos["telefono"], datos["correo"],
                    datos["direccion"], datos["plazo_credito_dias"],
                    datos["dias_entrega"], datos["observaciones"],
                    request.usuario_actual["usuario_id"], ahora, ahora,
                ),
            )
            proveedor_id = cursor.fetchone()[0]
        conexion.commit()
    except psycopg2.errors.UniqueViolation:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": "Ya existe un proveedor con ese RUC", "codigo": "RUC_DUPLICADO"}), 409
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_bd("Error al crear proveedor")
    finally:
        if conexion is not None:
            conexion.close()
    return jsonify({"id": proveedor_id, **datos}), 201


@proveedores_bp.get("/api/proveedores")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def listar_proveedores():
    rol = request.usuario_actual["rol"]
    estado = request.args.get("estado", "activos").strip().lower()
    if estado not in ESTADOS_VALIDOS:
        return jsonify({"mensaje": "estado debe ser activos, inactivos o todos"}), 400
    q = request.args.get("q", "").strip()
    if len(q) > 100:
        return jsonify({"mensaje": "q no puede superar los 100 caracteres"}), 400
    try:
        pagina = int(request.args.get("pagina", "1"))
        limite = int(request.args.get("limite", "20"))
    except (TypeError, ValueError):
        return jsonify({"mensaje": "pagina y limite deben ser números válidos"}), 400
    if pagina < 1 or not 1 <= limite <= 100:
        return jsonify({"mensaje": "pagina debe ser mayor o igual que 1 y limite debe estar entre 1 y 100"}), 400

    condiciones, parametros = [], []
    if estado != "todos":
        condiciones.append("activo = %s")
        parametros.append(estado == "activos")
    if q:
        condiciones.append("(ruc ILIKE %s OR razon_social ILIKE %s OR COALESCE(nombre_comercial, '') ILIKE %s)")
        patron = f"%{q}%"
        parametros.extend((patron, patron, patron))
    where = f" WHERE {' AND '.join(condiciones)}" if condiciones else ""
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(f"SELECT COUNT(*) FROM proveedores{where}", parametros)
            total = cursor.fetchone()[0]
            cursor.execute(
                SELECT_BASE + where + " ORDER BY razon_social, id LIMIT %s OFFSET %s",
                parametros + [limite, (pagina - 1) * limite],
            )
            filas = cursor.fetchall()
    except (ConnectionError, psycopg2.Error):
        return _error_bd("Error al listar proveedores")
    finally:
        if conexion is not None:
            conexion.close()
    elementos = [_serializar(fila) for fila in filas]
    if rol in {"GERENTE", "ADMIN"} and filas:
        ids = [fila[0] for fila in filas]
        conexion = None
        try:
            conexion = get_connection()
            with conexion.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT proveedor_id, COALESCE(SUM(saldo), 0), COUNT(*)
                      FROM cuentas_por_pagar
                     WHERE proveedor_id = ANY(%s)
                       AND estado = 'PENDIENTE' AND saldo > 0
                     GROUP BY proveedor_id
                    """,
                    (ids,),
                )
                saldos = {fila[0]: (fila[1], fila[2]) for fila in cursor.fetchall()}
            for elemento in elementos:
                saldo, cuentas = saldos.get(elemento["id"], (0, 0))
                elemento["saldo_pendiente"] = float(saldo or 0)
                elemento["cuentas_pendientes"] = int(cuentas or 0)
        except (ConnectionError, psycopg2.Error):
            return _error_bd("Error al calcular saldos de proveedores")
        finally:
            if conexion is not None:
                conexion.close()
    respuesta = jsonify(elementos)
    respuesta.headers["X-Total-Resultados"] = str(total)
    respuesta.headers["X-Pagina"] = str(pagina)
    respuesta.headers["X-Limite"] = str(limite)
    return respuesta


@proveedores_bp.get("/api/proveedores/<int:proveedor_id>")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def obtener_proveedor(proveedor_id):
    rol = request.usuario_actual["rol"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(SELECT_BASE + " WHERE id = %s", (proveedor_id,))
            fila = cursor.fetchone()
            if fila is None:
                conexion.rollback()
                return jsonify({"mensaje": "Proveedor no encontrado"}), 404
            cursor.execute("SELECT COUNT(*) FROM productos WHERE proveedor_id = %s", (proveedor_id,))
            productos_vinculados = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM compras WHERE proveedor_id = %s", (proveedor_id,))
            compras_vinculadas = cursor.fetchone()[0]
            cursor.execute(
                """
                SELECT COALESCE(SUM(saldo), 0), COUNT(*)
                  FROM cuentas_por_pagar
                 WHERE proveedor_id = %s AND estado = 'PENDIENTE' AND saldo > 0
                """,
                (proveedor_id,),
            )
            saldo_pendiente, cuentas_pendientes = cursor.fetchone()
    except (ConnectionError, psycopg2.Error):
        return _error_bd("Error al obtener proveedor")
    finally:
        if conexion is not None:
            conexion.close()
    respuesta = _serializar(fila, productos_vinculados)
    respuesta["compras_vinculadas"] = int(compras_vinculadas)
    if rol in {"GERENTE", "ADMIN"}:
        respuesta["saldo_pendiente"] = float(saldo_pendiente or 0)
        respuesta["cuentas_pendientes"] = int(cuentas_pendientes or 0)
    return jsonify(respuesta)


@proveedores_bp.put("/api/proveedores/<int:proveedor_id>")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def actualizar_proveedor(proveedor_id):
    cuerpo = request.get_json(silent=True) or {}
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(SELECT_BASE + " WHERE id = %s FOR UPDATE", (proveedor_id,))
            fila = cursor.fetchone()
            if fila is None:
                conexion.rollback()
                return jsonify({"mensaje": "Proveedor no encontrado"}), 404
            actual = dict(zip((
                "id", "ruc", "razon_social", "nombre_comercial", "contacto_nombre",
                "telefono", "correo", "direccion", "plazo_credito_dias",
                "dias_entrega", "observaciones", "activo", "creado_en", "actualizado_en",
            ), fila))
            datos = _validar_payload(cuerpo, parcial=True, actual=actual)
            if datos["ruc"] != actual["ruc"]:
                duplicado = _duplicado(cursor, datos["ruc"], proveedor_id)
                if duplicado:
                    conexion.rollback()
                    return _respuesta_duplicado(duplicado)
            cambios = {clave: valor for clave, valor in datos.items() if valor != actual.get(clave)}
            if not cambios:
                conexion.rollback()
                return jsonify({"mensaje": "No hay campos para actualizar"}), 400
            cambios["actualizado_en"] = ahora_lima()
            asignaciones = ", ".join(f"{clave} = %s" for clave in cambios)
            cursor.execute(
                f"UPDATE proveedores SET {asignaciones} WHERE id = %s",
                list(cambios.values()) + [proveedor_id],
            )
        conexion.commit()
    except ErrorValidacionProveedor as error:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": str(error)}), 400
    except psycopg2.errors.UniqueViolation:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": "Ya existe un proveedor con ese RUC", "codigo": "RUC_DUPLICADO"}), 409
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_bd("Error al actualizar proveedor")
    finally:
        if conexion is not None:
            conexion.close()
    return jsonify({"mensaje": "Proveedor actualizado correctamente"})


def _cambiar_estado(proveedor_id, activo):
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT id FROM proveedores WHERE id = %s FOR UPDATE", (proveedor_id,))
            if cursor.fetchone() is None:
                conexion.rollback()
                return jsonify({"mensaje": "Proveedor no encontrado"}), 404
            if not activo:
                cursor.execute("SELECT COUNT(*) FROM productos WHERE proveedor_id = %s AND activo = TRUE", (proveedor_id,))
                cantidad = cursor.fetchone()[0]
                if cantidad:
                    conexion.rollback()
                    return jsonify({"mensaje": f"No se puede desactivar: tiene {cantidad} productos activos vinculados", "productos_vinculados": cantidad}), 409
                cursor.execute(
                    "SELECT COUNT(*) FROM compras WHERE proveedor_id = %s AND estado = 'PENDIENTE_RECEPCION'",
                    (proveedor_id,),
                )
                compras_pendientes = cursor.fetchone()[0]
                if compras_pendientes:
                    conexion.rollback()
                    return jsonify({
                        "mensaje": f"No se puede desactivar: tiene {compras_pendientes} compras pendientes de recepción",
                        "compras_pendientes": compras_pendientes,
                    }), 409
                cursor.execute(
                    """
                    SELECT COALESCE(SUM(saldo), 0)
                      FROM cuentas_por_pagar
                     WHERE proveedor_id = %s
                       AND estado = 'PENDIENTE'
                       AND saldo > 0
                    """,
                    (proveedor_id,),
                )
                saldo_pendiente = cursor.fetchone()[0]
                if saldo_pendiente and saldo_pendiente > 0:
                    conexion.rollback()
                    return jsonify({
                        "mensaje": "No se puede desactivar: el proveedor tiene saldo pendiente",
                        "saldo_pendiente": float(saldo_pendiente),
                    }), 409
            cursor.execute(
                "UPDATE proveedores SET activo = %s, actualizado_en = %s WHERE id = %s",
                (activo, ahora_lima(), proveedor_id),
            )
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_bd("Error al cambiar estado del proveedor")
    finally:
        if conexion is not None:
            conexion.close()
    return jsonify({"mensaje": "Proveedor reactivado correctamente" if activo else "Proveedor desactivado correctamente"})


@proveedores_bp.delete("/api/proveedores/<int:proveedor_id>")
@requiere_token
@requiere_rol(*ROLES_ESTADO)
def desactivar_proveedor(proveedor_id):
    return _cambiar_estado(proveedor_id, False)


@proveedores_bp.post("/api/proveedores/<int:proveedor_id>/reactivar")
@requiere_token
@requiere_rol(*ROLES_ESTADO)
def reactivar_proveedor(proveedor_id):
    return _cambiar_estado(proveedor_id, True)
