"""API de cuentas por cobrar y verificación de pagos."""

from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

import psycopg2
from flask import Blueprint, current_app, jsonify, request, send_file

from database import get_connection
from routes.entregas_routes import borrar_archivos, detectar_imagen, guardar_imagen
from utils.decorators import requiere_rol, requiere_token
from utils.entrega import fecha_lima_iso
from utils.privacidad import enmascarar_dni
from utils.sql_errors import estado_error_sql
from utils.tiempo import ahora_lima


cobranzas_bp = Blueprint("cobranzas", __name__)
ROLES_COBRANZA = ("VENDEDOR", "GERENTE", "ADMIN")
ROLES_GESTION = ("GERENTE", "ADMIN")
METODOS = {"EFECTIVO", "YAPE", "PLIN", "TRANSFERENCIA", "OTRO"}
ESTADOS_VERIFICACION = {"PENDIENTE", "OBSERVADO", "VERIFICADO"}


def error_bd(mensaje):
    current_app.logger.exception(mensaje)
    return jsonify({"mensaje": "Error interno del servidor"}), 500


def pagina_params():
    try:
        limite = int(request.args.get("limite", "20"))
        pagina = int(request.args.get("pagina", "1"))
        if not 1 <= limite <= 100 or pagina < 1:
            raise ValueError
        return limite, pagina
    except ValueError:
        raise ValueError("La paginación no es válida")


def vendedor_scope(rol, usuario_id, argumento=None):
    if rol == "VENDEDOR":
        return usuario_id
    if argumento in (None, ""):
        return None
    try:
        valor = int(argumento)
        if valor <= 0:
            raise ValueError
        return valor
    except ValueError as error:
        raise ValueError("vendedor_id no es válido") from error


def serializar_cuenta(row):
    (
        cuenta_id, cliente_id, nombre_negocio, pedido_id, fecha_pedido,
        monto_original, saldo, fecha_emision, fecha_vencimiento, estado,
        vendedor_id, vendedor_nombre, adelanto, cobrado,
    ) = row
    # America/Lima mantiene UTC-05:00; PostgreSQL usa explícitamente esa zona
    # en los filtros SQL de vencimiento.
    hoy_lima = ahora_lima().date()
    return {
        "id": cuenta_id,
        "cliente": {"id": cliente_id, "nombre_negocio": nombre_negocio},
        "pedido_id": pedido_id,
        "fecha_pedido": fecha_pedido.isoformat() if fecha_pedido else None,
        "monto_original": float(monto_original),
        "saldo": float(saldo),
        "adelanto": float(adelanto or 0),
        "cobrado": float(cobrado or 0),
        "fecha_emision": fecha_emision.isoformat(),
        "fecha_vencimiento": fecha_vencimiento.isoformat(),
        "dias_atraso": max((hoy_lima - fecha_vencimiento).days, 0),
        "vencida": estado == "PENDIENTE" and fecha_vencimiento < hoy_lima,
        "estado": estado,
        "vendedor": {"id": vendedor_id, "nombre": vendedor_nombre},
    }


def cuenta_filtro_sql(rol, usuario_id, vendedor_id):
    if rol == "VENDEDOR":
        return "cxc.vendedor_id = %s", [usuario_id]
    if vendedor_id is not None:
        return "cxc.vendedor_id = %s", [vendedor_id]
    return "TRUE", []


def pago_publico(row):
    (
        pago_id, monto, metodo, contexto, registrado_id, registrado_nombre,
        registrado_en, estado, observacion, tiene_comprobante, verificado_id,
        verificado_en,
    ) = row
    return {
        "id": pago_id,
        "monto": float(monto),
        "metodo": metodo,
        "contexto": contexto,
        "registrado_por": {"id": registrado_id, "nombre": registrado_nombre},
        "registrado_en": registrado_en.isoformat() if registrado_en else None,
        "estado_verificacion": estado,
        "observacion_verificacion": observacion,
        "tiene_comprobante": bool(tiene_comprobante),
        "verificado_por": {"id": verificado_id} if verificado_id else None,
        "verificado_en": verificado_en.isoformat() if verificado_en else None,
    }


@cobranzas_bp.get("/api/cobranzas/resumen")
@requiere_token
@requiere_rol(*ROLES_COBRANZA)
def resumen_cobranzas():
    rol = request.usuario_actual["rol"]
    usuario_id = request.usuario_actual["usuario_id"]
    try:
        vendedor_id = vendedor_scope(rol, usuario_id, request.args.get("vendedor_id"))
    except ValueError as error:
        return jsonify({"mensaje": str(error)}), 400
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            where, params = cuenta_filtro_sql(rol, usuario_id, vendedor_id)
            if vendedor_id is not None:
                cobrado_scope = "COALESCE(ca.vendedor_id,p2.vendedor_id) = %s"
                cobrado_params = [vendedor_id]
            else:
                cobrado_scope = "TRUE"
                cobrado_params = []
            cursor.execute(
                f"""
                SELECT COALESCE(SUM(CASE WHEN cxc.estado='PENDIENTE' AND cxc.saldo>0 THEN cxc.saldo ELSE 0 END),0),
                       COALESCE(SUM(CASE WHEN cxc.estado='PENDIENTE' AND cxc.saldo>0
                                              AND cxc.fecha_vencimiento < (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date
                                         THEN cxc.saldo ELSE 0 END),0),
                       COUNT(DISTINCT cxc.cliente_id) FILTER (WHERE cxc.estado='PENDIENTE' AND cxc.saldo>0),
                       COUNT(*) FILTER (WHERE cxc.estado='PENDIENTE' AND cxc.saldo>0
                                             AND cxc.fecha_vencimiento < (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date),
                       COALESCE((
                           SELECT SUM(pa.monto)
                           FROM pagos pa
                           LEFT JOIN cuentas_por_cobrar ca ON ca.id=pa.cuenta_id
                           LEFT JOIN pedidos p2 ON p2.id=pa.pedido_id
                           WHERE pa.estado_verificacion <> 'OBSERVADO'
                             AND pa.registrado_en AT TIME ZONE 'America/Lima' >= date_trunc('month', CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')
                              AND (
                                  pa.contexto = 'COBRANZA'
                                  OR (
                                      pa.contexto = 'ENTREGA'
                                      AND p2.condicion_pago = 'CREDITO'
                                  )
                              )
                              AND {cobrado_scope}
                       ),0)
                FROM cuentas_por_cobrar cxc
                WHERE {where}
                """,
                params + cobrado_params,
            )
            pendiente, vencido, clientes, cuentas_vencidas, cobrado = cursor.fetchone()
    except (ConnectionError, psycopg2.Error):
        return error_bd("Error al obtener resumen de cobranzas")
    finally:
        if conexion is not None:
            conexion.close()
    return jsonify({
        "total_pendiente": float(pendiente),
        "total_vencido": float(vencido),
        "clientes_con_deuda": clientes,
        "cuentas_vencidas": cuentas_vencidas,
        "cobrado_mes": float(cobrado or 0),
    })


@cobranzas_bp.get("/api/cobranzas/clientes")
@requiere_token
@requiere_rol(*ROLES_COBRANZA)
def clientes_con_deuda():
    rol = request.usuario_actual["rol"]
    usuario_id = request.usuario_actual["usuario_id"]
    incluir = request.args.get("incluir_saldados") in {"1", "true", "TRUE"}
    q = request.args.get("q", "").strip()
    try:
        vendedor_id = vendedor_scope(rol, usuario_id, request.args.get("vendedor_id"))
    except ValueError as error:
        return jsonify({"mensaje": str(error)}), 400
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            where, params = cuenta_filtro_sql(rol, usuario_id, vendedor_id)
            if q:
                where += " AND c.nombre_negocio ILIKE %s"
                params.append(f"%{q}%")
            cursor.execute(
                f"""
                SELECT c.id, c.nombre_negocio,
                       COALESCE(SUM(CASE WHEN cxc.estado='PENDIENTE' AND cxc.saldo>0 THEN cxc.saldo ELSE 0 END),0),
                       COUNT(*) FILTER (WHERE cxc.estado='PENDIENTE' AND cxc.saldo>0),
                       COUNT(*) FILTER (WHERE cxc.estado='PENDIENTE' AND cxc.saldo>0
                                             AND cxc.fecha_vencimiento < (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date),
                       MIN(cxc.fecha_vencimiento) FILTER (WHERE cxc.estado='PENDIENTE' AND cxc.saldo>0)
                FROM clientes c
                JOIN cuentas_por_cobrar cxc ON cxc.cliente_id=c.id
                WHERE {where}
                GROUP BY c.id,c.nombre_negocio
                HAVING %s OR COALESCE(SUM(CASE WHEN cxc.estado='PENDIENTE' AND cxc.saldo>0 THEN cxc.saldo ELSE 0 END),0)>0
                ORDER BY MIN(cxc.fecha_vencimiento) FILTER (WHERE cxc.estado='PENDIENTE' AND cxc.saldo>0) ASC NULLS LAST, c.nombre_negocio
                """,
                params + [incluir],
            )
            filas = cursor.fetchall()
    except (ConnectionError, psycopg2.Error):
        return error_bd("Error al listar clientes con deuda")
    finally:
        if conexion is not None:
            conexion.close()
    return jsonify([
        {
            "cliente": {"id": fila[0], "nombre_negocio": fila[1]},
            "saldo_pendiente": float(fila[2]),
            "cuentas_pendientes": fila[3],
            "cuentas_vencidas": fila[4],
            "proxima_fecha_vencimiento": fila[5].isoformat() if fila[5] else None,
            "bloqueado": float(fila[2]) > 0,
        }
        for fila in filas
    ])


@cobranzas_bp.get("/api/cobranzas/deudas")
@requiere_token
@requiere_rol(*ROLES_COBRANZA)
def listar_deudas():
    rol = request.usuario_actual["rol"]
    usuario_id = request.usuario_actual["usuario_id"]
    estado = request.args.get("estado", "PENDIENTE").upper()
    if estado not in {"PENDIENTE", "PAGADA", "TODAS"}:
        return jsonify({"mensaje": "estado debe ser PENDIENTE, PAGADA o TODAS"}), 400
    try:
        vendedor_id = vendedor_scope(rol, usuario_id, request.args.get("vendedor_id"))
        limite, pagina = pagina_params()
        cliente_id = request.args.get("cliente_id")
        if cliente_id is not None:
            cliente_id = int(cliente_id)
            if cliente_id <= 0:
                raise ValueError
    except (ValueError, TypeError):
        return jsonify({"mensaje": "Los filtros de deuda o paginación no son válidos"}), 400
    q = request.args.get("q", "").strip()
    vencidas = request.args.get("vencidas") in {"1", "true", "TRUE"}
    where, params = cuenta_filtro_sql(rol, usuario_id, vendedor_id)
    if estado != "TODAS":
        where += " AND cxc.estado = %s"; params.append(estado)
    if cliente_id is not None:
        where += " AND cxc.cliente_id = %s"; params.append(cliente_id)
    if q:
        where += " AND c.nombre_negocio ILIKE %s"; params.append(f"%{q}%")
    if vencidas:
        where += " AND cxc.estado='PENDIENTE' AND cxc.fecha_vencimiento < (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date"
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                f"""SELECT COUNT(*) FROM cuentas_por_cobrar cxc JOIN clientes c ON c.id=cxc.cliente_id WHERE {where}""",
                params,
            )
            total = cursor.fetchone()[0]
            cursor.execute(
                f"""
                SELECT cxc.id,cxc.cliente_id,c.nombre_negocio,cxc.pedido_id,p.fecha_creacion,
                       cxc.monto_original,cxc.saldo,cxc.fecha_emision,cxc.fecha_vencimiento,
                       cxc.estado,cxc.vendedor_id,u.nombre,
                       COALESCE((
                           SELECT SUM(pa.monto)
                           FROM pagos pa
                           WHERE pa.pedido_id = cxc.pedido_id
                             AND pa.contexto = 'ENTREGA'
                             AND pa.estado_verificacion <> 'OBSERVADO'
                       ),0),
                       COALESCE((
                           SELECT SUM(pa.monto)
                           FROM pagos pa
                           WHERE pa.cuenta_id = cxc.id
                             AND pa.contexto = 'COBRANZA'
                             AND pa.estado_verificacion <> 'OBSERVADO'
                       ),0)
                FROM cuentas_por_cobrar cxc
                JOIN clientes c ON c.id=cxc.cliente_id
                JOIN pedidos p ON p.id=cxc.pedido_id
                JOIN usuarios u ON u.id=cxc.vendedor_id
                WHERE {where}
                ORDER BY cxc.fecha_vencimiento ASC,cxc.id DESC
                LIMIT %s OFFSET %s
                """,
                params + [limite, (pagina - 1) * limite],
            )
            filas = cursor.fetchall()
    except (ConnectionError, psycopg2.Error):
        return error_bd("Error al listar cuentas por cobrar")
    finally:
        if conexion is not None:
            conexion.close()
    respuesta = jsonify([serializar_cuenta(fila) for fila in filas])
    respuesta.headers["X-Total-Resultados"] = str(total)
    respuesta.headers["X-Pagina"] = str(pagina)
    respuesta.headers["X-Limite"] = str(limite)
    return respuesta


def cuenta_visible(cursor, cuenta_id, rol, usuario_id):
    cursor.execute(
        """
        SELECT cxc.id,cxc.cliente_id,c.nombre_negocio,cxc.pedido_id,p.fecha_creacion,
               cxc.monto_original,cxc.saldo,cxc.fecha_emision,cxc.fecha_vencimiento,
               cxc.estado,cxc.vendedor_id,u.nombre,cxc.entrega_id,
               COALESCE((
                   SELECT SUM(pa.monto)
                   FROM pagos pa
                   WHERE pa.pedido_id = cxc.pedido_id
                     AND pa.contexto = 'ENTREGA'
                     AND pa.estado_verificacion <> 'OBSERVADO'
               ),0),
               COALESCE((
                   SELECT SUM(pa.monto)
                   FROM pagos pa
                   WHERE pa.cuenta_id = cxc.id
                     AND pa.contexto = 'COBRANZA'
                     AND pa.estado_verificacion <> 'OBSERVADO'
               ),0)
        FROM cuentas_por_cobrar cxc
        JOIN clientes c ON c.id=cxc.cliente_id
        JOIN pedidos p ON p.id=cxc.pedido_id
        JOIN usuarios u ON u.id=cxc.vendedor_id
        WHERE cxc.id=%s
        """,
        (cuenta_id,),
    )
    fila = cursor.fetchone()
    if fila is None:
        return None
    if rol == "VENDEDOR" and fila[10] != usuario_id:
        return None
    return fila


@cobranzas_bp.get("/api/cobranzas/deudas/<int:cuenta_id>")
@requiere_token
@requiere_rol(*ROLES_COBRANZA)
def detalle_deuda(cuenta_id):
    rol = request.usuario_actual["rol"]
    usuario_id = request.usuario_actual["usuario_id"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cuenta = cuenta_visible(cursor, cuenta_id, rol, usuario_id)
            if cuenta is None:
                return jsonify({"mensaje": "Deuda no encontrada"}), 404
            base = serializar_cuenta(
                tuple(cuenta[:12]) + (cuenta[13], cuenta[14])
            )
            base["cliente"]["telefono"] = None
            cursor.execute("SELECT telefono,direccion,representante FROM clientes WHERE id=%s", (cuenta[1],))
            cliente_extra = cursor.fetchone()
            if cliente_extra:
                base["cliente"].update({"telefono": cliente_extra[0], "direccion": cliente_extra[1], "representante": cliente_extra[2]})
            cursor.execute(
                """
                SELECT p.id,p.fecha_creacion,p.total,p.tipo_precio,p.condicion_pago,
                       dp.id,pr.nombre,prod.nombre,dp.cantidad,dp.precio_unitario,
                       dp.subtotal,dp.es_bonificacion
                FROM pedidos p JOIN detalle_pedidos dp ON dp.pedido_id=p.id
                JOIN productos prod ON prod.id=dp.producto_id
                JOIN presentaciones pr ON pr.id=dp.presentacion_id
                WHERE p.id=%s ORDER BY dp.id
                """,
                (cuenta[3],),
            )
            order_lines = cursor.fetchall()
            cursor.execute(
                """
                SELECT e.id,e.fecha_hora_entrega,e.repartidor_id,u.nombre,
                       COALESCE(SUM(ed.cantidad_rechazada_base),0),
                       e.receptor_es_cliente,e.receptor_nombre,e.receptor_dni,
                       e.receptor_relacion
                FROM entregas e LEFT JOIN usuarios u ON u.id=e.repartidor_id
                LEFT JOIN entrega_detalles ed ON ed.entrega_id=e.id
                WHERE e.id=%s GROUP BY e.id,u.nombre
                """,
                (cuenta[12],),
            ) if cuenta[12] else None
            delivery = cursor.fetchone() if cuenta[12] else None
            cursor.execute(
                """
                SELECT pa.id,pa.monto,pa.metodo,pa.contexto,pa.registrado_por,ru.nombre,
                       pa.registrado_en,pa.estado_verificacion,pa.observacion_verificacion,
                       pa.comprobante_url IS NOT NULL,pa.verificado_por,pa.verificado_en
                FROM pagos pa LEFT JOIN usuarios ru ON ru.id=pa.registrado_por
                WHERE pa.cuenta_id=%s OR pa.pedido_id=%s
                ORDER BY pa.registrado_en,pa.id
                """,
                (cuenta_id, cuenta[3]),
            )
            pagos = [pago_publico(row) for row in cursor.fetchall()]
            base.update({
                "pedido": {
                    "id": cuenta[3],
                    "fecha": cuenta[4].isoformat() if cuenta[4] else None,
                    "total": float(order_lines[0][2]) if order_lines else None,
                    "tipo_precio": order_lines[0][3] if order_lines else None,
                    "condicion_pago": order_lines[0][4] if order_lines else None,
                    "lineas": [
                        {"id": r[5], "producto": r[7], "presentacion": r[6], "cantidad": r[8], "precio": float(r[9]), "subtotal": float(r[10]), "bonificacion": r[11]}
                        for r in order_lines
                    ],
                },
                "entrega": ({
                    "id": delivery[0],
                    "fecha": fecha_lima_iso(delivery[1]),
                    "repartidor": {"id": delivery[2], "nombre": delivery[3]} if delivery[2] else None,
                    "cantidad_rechazada_base": delivery[4],
                    "receptor": {
                        "es_cliente": delivery[5],
                        "nombre": None if delivery[5] else delivery[6],
                        "relacion": None if delivery[5] else delivery[8],
                        "dni": None if delivery[5] else (
                            delivery[7]
                            if rol in ROLES_GESTION
                            else enmascarar_dni(delivery[7])
                        ),
                    },
                } if delivery else None),
                "pagos": pagos,
                    "adelanto": float(cuenta[13] or 0),
                    "cobrado": float(cuenta[14] or 0),
                "saldo": float(cuenta[6]),
            })
    except (ConnectionError, psycopg2.Error):
        return error_bd("Error al consultar la deuda")
    finally:
        if conexion is not None:
            conexion.close()
    return jsonify(base)


@cobranzas_bp.post("/api/cobranzas/deudas/<int:cuenta_id>/pagos")
@requiere_token
@requiere_rol(*ROLES_COBRANZA)
def registrar_cobro(cuenta_id):
    if request.usuario_actual["rol"] != "VENDEDOR":
        return jsonify({"mensaje": "GERENTE y ADMIN pueden verificar cobros, pero no registrarlos."}), 403
    metodo = (request.form.get("metodo") or "").strip().upper()
    if metodo not in METODOS:
        return jsonify({"mensaje": "El método de cobro no es válido."}), 400
    try:
        monto = Decimal((request.form.get("monto") or "").strip())
        if monto <= 0 or monto.as_tuple().exponent < -2:
            raise ValueError
    except (InvalidOperation, ValueError):
        return jsonify({"mensaje": "El monto del cobro debe ser mayor que cero y tener hasta 2 decimales."}), 400
    archivo = request.files.get("comprobante")
    if metodo != "EFECTIVO" and (archivo is None or not archivo.filename):
        return jsonify({"mensaje": "El comprobante es obligatorio para cobros que no son en efectivo."}), 400

    conexion = None
    archivos = []
    confirmado = False

    def limpiar_archivos_si_no_confirmado():
        if not confirmado and archivos:
            borrar_archivos(archivos)

    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cuenta = cuenta_visible(cursor, cuenta_id, "VENDEDOR", request.usuario_actual["usuario_id"])
            if cuenta is None:
                return jsonify({"mensaje": "Deuda no encontrada"}), 404
            comprobante_url = None
            total = 0
            if archivo is not None and archivo.filename:
                comprobante_url, total = guardar_imagen(archivo, "comprobantes", archivos, total)
            cursor.execute(
                "SELECT fn_registrar_cobro(%s,%s,%s,%s,%s)",
                (cuenta_id, request.usuario_actual["usuario_id"], monto, metodo, comprobante_url),
            )
            pago_id = cursor.fetchone()[0]
            cursor.execute(
                "SELECT monto,metodo,estado_verificacion FROM pagos WHERE id=%s",
                (pago_id,),
            )
            pago = cursor.fetchone()
            cursor.execute("SELECT saldo,estado,cliente_id FROM cuentas_por_cobrar WHERE id=%s", (cuenta_id,))
            saldo, estado, cliente_id = cursor.fetchone()
        conexion.commit()
        confirmado = True

        bloqueado = None
        try:
            with conexion.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1
                        FROM cuentas_por_cobrar
                        WHERE cliente_id = %s
                          AND estado = 'PENDIENTE'
                          AND saldo > 0
                    )
                    """,
                    (cliente_id,),
                )
                bloqueado = cursor.fetchone()[0]
        except Exception:
            current_app.logger.exception(
                "No se pudo calcular el bloqueo después del cobro confirmado"
            )

        return jsonify({
            "pago_id": pago_id,
            "monto": float(pago[0]),
            "metodo": pago[1],
            "estado_verificacion": pago[2],
            "saldo_restante": float(saldo),
            "estado_cuenta": estado,
            "cliente_desbloqueado": None if bloqueado is None else not bloqueado,
        }), 201
    except ValueError as error:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": str(error)}), 400
    except psycopg2.Error as error:
        if conexion is not None:
            conexion.rollback()
        mensaje, estado = estado_error_sql(error)
        if estado == 500:
            return error_bd("Error al registrar cobro")
        return jsonify({"mensaje": mensaje}), estado
    except Exception:
        if conexion is not None:
            conexion.rollback()
        return error_bd("Error inesperado al registrar cobro")
    finally:
        if conexion is not None:
            conexion.close()
        limpiar_archivos_si_no_confirmado()


def archivo_privado(path_text):
    if not path_text:
        return None
    base = (Path(current_app.root_path) / "uploads" / "comprobantes").resolve()
    candidate = (Path(current_app.root_path) / path_text).resolve()
    try:
        if candidate.is_relative_to(base):
            return candidate
    except AttributeError:
        if str(candidate).startswith(str(base) + str(Path("/"))):
            return candidate
    return None


@cobranzas_bp.get("/api/cobranzas/pagos/<int:pago_id>/comprobante")
@requiere_token
@requiere_rol("VENDEDOR", "GERENTE", "ADMIN", "REPARTIDOR")
def comprobante_cobranza(pago_id):
    rol = request.usuario_actual["rol"]
    usuario_id = request.usuario_actual["usuario_id"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT pa.comprobante_url,pa.contexto,pa.registrado_por,
                       COALESCE(cxc.vendedor_id,p.vendedor_id),e.repartidor_id
                FROM pagos pa
                LEFT JOIN cuentas_por_cobrar cxc ON cxc.id=pa.cuenta_id
                LEFT JOIN pedidos p ON p.id=pa.pedido_id
                LEFT JOIN entregas e ON e.id=pa.entrega_id
                WHERE pa.id=%s
                """,
                (pago_id,),
            )
            row = cursor.fetchone()
    except (ConnectionError, psycopg2.Error):
        return error_bd("Error al consultar comprobante")
    finally:
        if conexion is not None:
            conexion.close()
    if row is None or not row[0]:
        return jsonify({"mensaje": "El comprobante no existe"}), 404
    permitido = rol in ROLES_GESTION
    if rol == "VENDEDOR":
        permitido = row[3] == usuario_id
    if rol == "REPARTIDOR":
        permitido = row[1] == "ENTREGA" and (row[4] == usuario_id or row[2] == usuario_id)
    if not permitido:
        return jsonify({"mensaje": "No tienes permisos para este comprobante"}), 403
    path = archivo_privado(row[0])
    if path is None or not path.is_file():
        return jsonify({"mensaje": "El comprobante no existe en disco"}), 404
    formato = detectar_imagen(path.read_bytes())
    mime = {"jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}.get(formato)
    if mime is None:
        return jsonify({"mensaje": "El comprobante no es una imagen válida"}), 404
    respuesta = send_file(path, mimetype=mime, conditional=False)
    respuesta.headers["Cache-Control"] = "private, no-store"
    respuesta.headers["X-Content-Type-Options"] = "nosniff"
    return respuesta


@cobranzas_bp.get("/api/cobranzas/pagos/por-verificar")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def pagos_por_verificar():
    estado = request.args.get("estado", "PENDIENTE").upper()
    if estado not in ESTADOS_VERIFICACION:
        return jsonify({"mensaje": "El estado de verificación no es válido"}), 400
    metodo = request.args.get("metodo")
    if metodo and metodo.upper() not in METODOS:
        return jsonify({"mensaje": "El método de pago no es válido"}), 400
    try:
        vendedor_id = int(request.args["vendedor_id"]) if request.args.get("vendedor_id") else None
        limite, pagina = pagina_params()
    except (ValueError, TypeError):
        return jsonify({"mensaje": "Los filtros o la paginación no son válidos"}), 400
    condiciones = ["pa.estado_verificacion=%s"]
    params = [estado]
    if vendedor_id:
        condiciones.append("COALESCE(cxc.vendedor_id,p.vendedor_id)=%s"); params.append(vendedor_id)
    if metodo:
        condiciones.append("pa.metodo=%s"); params.append(metodo.upper())
    desde = request.args.get("desde")
    hasta = request.args.get("hasta")
    for nombre, valor in (("desde", desde), ("hasta", hasta)):
        if valor:
            try:
                date.fromisoformat(valor)
            except ValueError:
                return jsonify({"mensaje": f"{nombre} debe tener formato YYYY-MM-DD"}), 400
    if desde:
        condiciones.append("pa.registrado_en AT TIME ZONE 'America/Lima' >= %s"); params.append(desde)
    if hasta:
        condiciones.append("pa.registrado_en AT TIME ZONE 'America/Lima' < (%s::date + 1)"); params.append(hasta)
    where=" AND ".join(condiciones)
    conexion=None
    try:
        conexion=get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(f"SELECT COUNT(*) FROM pagos pa LEFT JOIN cuentas_por_cobrar cxc ON cxc.id=pa.cuenta_id LEFT JOIN pedidos p ON p.id=pa.pedido_id WHERE {where}",params); total=cursor.fetchone()[0]
            cursor.execute(f"""SELECT pa.id,pa.monto,pa.metodo,pa.contexto,pa.registrado_en,c.id,c.nombre_negocio,p.id,COALESCE(cxc.vendedor_id,p.vendedor_id),v.nombre,pa.registrado_por,ru.nombre,pa.cuenta_id,pa.comprobante_url IS NOT NULL,pa.estado_verificacion,pa.verificado_por,pa.verificado_en FROM pagos pa JOIN clientes c ON c.id=pa.cliente_id LEFT JOIN cuentas_por_cobrar cxc ON cxc.id=pa.cuenta_id LEFT JOIN pedidos p ON p.id=pa.pedido_id JOIN usuarios v ON v.id=COALESCE(cxc.vendedor_id,p.vendedor_id) JOIN usuarios ru ON ru.id=pa.registrado_por WHERE {where} ORDER BY pa.registrado_en DESC,pa.id DESC LIMIT %s OFFSET %s""",params+[limite,(pagina-1)*limite]); rows=cursor.fetchall()
    except (ConnectionError,psycopg2.Error): return error_bd("Error al listar pagos por verificar")
    finally:
        if conexion is not None: conexion.close()
    respuesta=jsonify([{"pago":{"id":r[0],"monto":float(r[1]),"metodo":r[2],"contexto":r[3],"fecha":r[4].isoformat()},"cliente":{"id":r[5],"nombre_negocio":r[6]},"pedido_id":r[7],"vendedor":{"id":r[8],"nombre":r[9]},"registrado_por":{"id":r[10],"nombre":r[11]},"cuenta_id":r[12],"tiene_comprobante":bool(r[13]),"estado_verificacion":r[14],"verificado_por":r[15],"verificado_en":r[16].isoformat() if r[16] else None} for r in rows])
    respuesta.headers["X-Total-Resultados"]=str(total); respuesta.headers["X-Pagina"]=str(pagina); respuesta.headers["X-Limite"]=str(limite); return respuesta


@cobranzas_bp.post("/api/cobranzas/pagos/<int:pago_id>/verificacion")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def verificar_pago(pago_id):
    datos=request.get_json(silent=True) or {}; estado=datos.get("estado"); observacion=datos.get("observacion")
    if estado not in {"VERIFICADO","OBSERVADO"}: return jsonify({"mensaje":"El estado de verificación debe ser VERIFICADO u OBSERVADO."}),400
    if observacion is not None and not isinstance(observacion, str):
        return jsonify({"mensaje":"La observación debe ser texto o null."}),400
    if estado=="OBSERVADO" and (not isinstance(observacion,str) or not observacion.strip()): return jsonify({"mensaje":"La observación es obligatoria cuando el pago queda observado."}),400
    conexion=None
    try:
        conexion=get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT id FROM pagos WHERE id=%s",(pago_id,));
            if cursor.fetchone() is None: return jsonify({"mensaje":"El pago no existe."}),404
            cursor.execute("SELECT fn_verificar_pago(%s,%s,%s,%s)",(pago_id,request.usuario_actual["usuario_id"],estado,observacion)); cursor.fetchone(); conexion.commit()
            cursor.execute("SELECT pa.id,pa.monto,pa.metodo,pa.contexto,pa.estado_verificacion,pa.cuenta_id,pa.pedido_id FROM pagos pa WHERE pa.id=%s",(pago_id,)); p=cursor.fetchone()
            cursor.execute("SELECT id,saldo,estado FROM cuentas_por_cobrar WHERE id=COALESCE(%s,(SELECT cuenta_id FROM pagos WHERE id=%s)) OR pedido_id=%s ORDER BY id DESC LIMIT 1",(p[5],pago_id,p[6])); c=cursor.fetchone()
    except psycopg2.Error as error:
        if conexion is not None: conexion.rollback()
        mensaje,code=estado_error_sql(error); return error_bd("Error al verificar pago") if code==500 else (jsonify({"mensaje":mensaje}),code)
    finally:
        if conexion is not None: conexion.close()
    return jsonify({"pago":{"id":p[0],"monto":float(p[1]),"metodo":p[2],"contexto":p[3],"estado_verificacion":p[4]},"cuenta_por_cobrar":{"id":c[0],"saldo":float(c[1]),"estado":c[2]} if c else None})
