"""API operativa de reparto; las reglas críticas viven en funciones SQL."""

from datetime import date, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
import json

import psycopg2
from flask import Blueprint, current_app, jsonify, request, send_file

from database import get_connection
from utils.entrega import fecha_lima_iso, usuario_puede_ver_entrega
from utils.privacidad import enmascarar_dni
from utils.decorators import requiere_rol, requiere_token


entregas_bp = Blueprint("entregas", __name__)
ROLES_GESTION = {"GERENTE", "ADMIN"}
TIPOS_IMAGEN = {"jpeg": ".jpg", "png": ".png", "webp": ".webp"}
MIMES_IMAGEN = {"jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
MAX_ARCHIVO = 5 * 1024 * 1024
MAX_TOTAL = 12 * 1024 * 1024


def mensaje_pg(error):
    """Devuelve el primer mensaje de PostgreSQL sin el prefijo técnico."""
    return str(error).splitlines()[0].removeprefix("ERROR: ").strip()


def error_bd(mensaje):
    current_app.logger.exception(mensaje)
    return jsonify({"mensaje": "Error interno del servidor"}), 500


def ruta_upload(tipo):
    """Obtiene una carpeta privada bajo uploads, fuera de static."""
    carpeta = Path(current_app.root_path) / "uploads" / tipo
    carpeta.mkdir(parents=True, exist_ok=True)
    return carpeta


def detectar_imagen(contenido):
    """Reconoce cabeceras binarias de los formatos permitidos sin depender del nombre."""
    if contenido.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if contenido.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if contenido.startswith(b"RIFF") and contenido[8:12] == b"WEBP":
        return "webp"
    return None


def guardar_imagen(archivo, tipo, archivos_guardados, total_actual):
    """Valida bytes reales de imagen y guarda un nombre no predecible."""
    if archivo is None or not archivo.filename:
        return None, total_actual
    contenido = archivo.read()
    if len(contenido) > MAX_ARCHIVO:
        raise ValueError("Cada archivo puede pesar como máximo 5 MB")
    total_actual += len(contenido)
    if total_actual > MAX_TOTAL:
        raise ValueError("El total de archivos puede pesar como máximo 12 MB")
    formato = detectar_imagen(contenido)
    if formato not in TIPOS_IMAGEN:
        raise ValueError("Los archivos deben ser imágenes JPEG, PNG o WEBP reales")
    nombre = f"{uuid4().hex}{TIPOS_IMAGEN[formato]}"
    destino = ruta_upload(tipo) / nombre
    destino.write_bytes(contenido)
    archivos_guardados.append(destino)
    return f"uploads/{tipo}/{nombre}", total_actual


def borrar_archivos(archivos):
    """Elimina solo archivos nuevos que no llegaron a formar parte de una entrega."""
    for archivo in archivos:
        try:
            archivo.unlink(missing_ok=True)
        except OSError:
            current_app.logger.warning("No se pudo eliminar el archivo temporal %s", archivo)


def serializar_entrega(fila):
    return {
        "id": fila[0], "pedido_id": fila[1], "repartidor_id": fila[2],
        "estado": fila[3], "motivo_codigo": fila[4],
        "inicio_reparto_en": fecha_lima_iso(fila[5]),
        "fecha_hora_entrega": fecha_lima_iso(fila[6]),
        "saldo_al_firmar": float(fila[7] or 0),
    }


def deuda_cliente(cursor, cliente_id, pedido_id):
    cursor.execute(
        """
        SELECT COALESCE(SUM(saldo), 0), COUNT(*) FILTER (
            WHERE fecha_vencimiento < (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date
        )
        FROM cuentas_por_cobrar
        WHERE cliente_id = %s AND pedido_id <> %s
          AND estado = 'PENDIENTE' AND saldo > 0
        """,
        (cliente_id, pedido_id),
    )
    saldo, vencidas = cursor.fetchone()
    return float(saldo), vencidas


def presentaciones_rechazables(cursor, producto_id, cache=None):
    """Presentaciones comerciales disponibles para rechazar un producto."""
    if cache is not None and producto_id in cache:
        return cache[producto_id]
    cursor.execute(
        """
        SELECT pr.id, pr.codigo, pr.nombre, pp.equivalencia
        FROM producto_presentaciones pp
        JOIN presentaciones pr ON pr.id = pp.presentacion_id
        WHERE pp.producto_id = %s
          AND pp.activo = TRUE
          AND pp.vendible = TRUE
          AND pr.activo = TRUE
        ORDER BY pp.equivalencia DESC, pp.id
        """,
        (producto_id,),
    )
    datos = [
        {
            "id": fila[0],
            "codigo": fila[1],
            "nombre": fila[2],
            "equivalencia": fila[3],
        }
        for fila in cursor.fetchall()
    ]
    if cache is not None:
        cache[producto_id] = datos
    return datos


def lineas_pedido(cursor, pedido_id, cache=None):
    """Devuelve las líneas originales y sus presentaciones comerciales."""
    cursor.execute(
        """
        SELECT dp.id, dp.producto_id, dp.presentacion_id, p.nombre, pr.nombre,
               dp.cantidad, dp.cantidad_base, dp.precio_unitario, dp.subtotal
        FROM detalle_pedidos dp
        JOIN productos p ON p.id = dp.producto_id
        JOIN presentaciones pr ON pr.id = dp.presentacion_id
        WHERE dp.pedido_id = %s
        ORDER BY dp.id
        """,
        (pedido_id,),
    )
    datos = []
    for fila in cursor.fetchall():
        datos.append(
            {
                "detalle_pedido_id": fila[0],
                "producto_id": fila[1],
                "presentacion_id": fila[2],
                "producto": fila[3],
                "presentacion": fila[4],
                "cantidad": fila[5],
                "cantidad_base": fila[6],
                "precio_unitario": float(fila[7]),
                "subtotal": float(fila[8]),
                "presentaciones_rechazables": presentaciones_rechazables(cursor, fila[1], cache),
            }
        )
    return datos


def cliente_entrega(fila):
    """Normaliza los datos del cliente expuestos a la app del repartidor."""
    return {
        "nombre_negocio": fila[0],
        "representante": fila[1],
        "telefono": fila[2],
        "direccion": fila[3],
        "latitud": fila[4],
        "longitud": fila[5],
        "ruta": fila[6],
    }


@entregas_bp.get("/api/entregas/por-repartir")
@requiere_token
@requiere_rol("REPARTIDOR")
def pedidos_por_repartir():
    repartidor_id = request.usuario_actual["usuario_id"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT p.id, p.cliente_id, p.fecha_creacion, p.total, p.condicion_pago,
                       p.vendedor_id, v.nombre, c.nombre_negocio, c.representante,
                       c.telefono, c.direccion, c.latitud, c.longitud, c.ruta,
                       COUNT(dp.id), intento.motivo_codigo, intento.hora
                FROM pedidos p
                JOIN repartidor_vendedores rv ON rv.vendedor_id = p.vendedor_id
                    AND rv.repartidor_id = %s AND rv.activo = TRUE
                JOIN usuarios v ON v.id = p.vendedor_id
                JOIN clientes c ON c.id = p.cliente_id
                LEFT JOIN detalle_pedidos dp ON dp.pedido_id = p.id
                LEFT JOIN LATERAL (
                    SELECT e.motivo_codigo,
                           COALESCE(e.fecha_hora_entrega, e.inicio_reparto_en) AS hora
                    FROM entregas e
                    WHERE e.pedido_id = p.id
                      AND e.estado = 'NO_ENTREGADO'
                      AND e.motivo_codigo IN ('TIENDA_CERRADA', 'CLIENTE_AUSENTE')
                      AND COALESCE(e.fecha_hora_entrega, e.inicio_reparto_en)
                          AT TIME ZONE 'America/Lima' >= date_trunc(
                              'day', CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima'
                          )
                      AND COALESCE(e.fecha_hora_entrega, e.inicio_reparto_en)
                          AT TIME ZONE 'America/Lima' < date_trunc(
                              'day', CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima'
                          ) + INTERVAL '1 day'
                    ORDER BY COALESCE(e.fecha_hora_entrega, e.inicio_reparto_en) DESC, e.id DESC
                    LIMIT 1
                ) intento ON TRUE
                WHERE p.estado = 'CONFIRMADO'
                GROUP BY p.id, v.nombre, c.id, intento.motivo_codigo, intento.hora
                ORDER BY p.fecha_creacion, p.id
                """,
                (repartidor_id,),
            )
            respuesta = []
            cache_presentaciones = {}
            for fila in cursor.fetchall():
                (
                    pedido_id, cliente_id, fecha, total, condicion, vendedor_id,
                    vendedor, negocio, representante, telefono, direccion, latitud,
                    longitud, ruta, cantidad_lineas, motivo_intento, hora_intento,
                ) = fila
                saldo, vencidas = deuda_cliente(cursor, cliente_id, pedido_id)
                respuesta.append({
                    "id": pedido_id,
                    "fecha": fecha.isoformat() if fecha else None,
                    "total": float(total),
                    "condicion_pago": condicion,
                    "vendedor_id": vendedor_id,
                    "vendedor": vendedor,
                    "cliente": cliente_entrega((negocio, representante, telefono, direccion, latitud, longitud, ruta)),
                    "cantidad_lineas": cantidad_lineas,
                    "lineas": lineas_pedido(cursor, pedido_id, cache_presentaciones),
                    "ultimo_intento_hoy": (
                        {"motivo": motivo_intento, "hora": hora_intento.isoformat()}
                        if motivo_intento else None
                    ),
                    "bloqueado": saldo > 0,
                    "saldo_pendiente_cliente": saldo, "cuentas_vencidas": vencidas,
                })
    except (ConnectionError, psycopg2.Error):
        return error_bd("Error al listar pedidos por repartir")
    finally:
        if conexion: conexion.close()
    return jsonify(respuesta)


@entregas_bp.post("/api/entregas/iniciar")
@requiere_token
@requiere_rol("REPARTIDOR")
def iniciar_entregas():
    datos = request.get_json(silent=True) or {}
    pedido_ids = datos.get("pedido_ids")
    if not isinstance(pedido_ids, list) or not pedido_ids or any(not isinstance(x, int) or isinstance(x, bool) or x <= 0 for x in pedido_ids):
        return jsonify({"mensaje": "pedido_ids debe ser una lista no vacía de identificadores enteros positivos"}), 400
    repartidor_id = request.usuario_actual["usuario_id"]
    conexion = None
    resultados = []
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            for indice, pedido_id in enumerate(pedido_ids):
                punto = f"inicio_{indice}"
                cursor.execute(f"SAVEPOINT {punto}")
                try:
                    cursor.execute("SELECT fn_iniciar_reparto(%s, %s)", (pedido_id, repartidor_id))
                    entrega_id = cursor.fetchone()[0]
                    cursor.execute(f"RELEASE SAVEPOINT {punto}")
                    resultados.append({"pedido_id": pedido_id, "ok": True, "entrega_id": entrega_id})
                except psycopg2.Error as error:
                    cursor.execute(f"ROLLBACK TO SAVEPOINT {punto}")
                    cursor.execute(f"RELEASE SAVEPOINT {punto}")
                    resultados.append({"pedido_id": pedido_id, "ok": False, "mensaje": mensaje_pg(error)})
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion: conexion.rollback()
        return error_bd("Error al iniciar entregas")
    finally:
        if conexion: conexion.close()
    return jsonify({"resultados": resultados})


def consultar_en_curso(cursor, repartidor_id):
    cursor.execute(
        """
        SELECT e.id, e.pedido_id, e.repartidor_id, e.estado, e.motivo_codigo,
               e.inicio_reparto_en, e.fecha_hora_entrega, e.saldo_al_firmar,
               p.condicion_pago, p.total, p.vendedor_id, v.nombre,
               c.nombre_negocio, c.representante, c.telefono, c.direccion,
               c.latitud, c.longitud, c.ruta
        FROM entregas e
        JOIN pedidos p ON p.id = e.pedido_id
        JOIN usuarios v ON v.id = p.vendedor_id
        JOIN clientes c ON c.id = p.cliente_id
        WHERE e.repartidor_id = %s AND e.estado = 'PENDIENTE'
        ORDER BY e.inicio_reparto_en, e.id
        """, (repartidor_id,)
    )
    entregas=[]
    cache_presentaciones = {}
    for fila in cursor.fetchall():
        item = serializar_entrega(fila[:8])
        item.update({
            "condicion_pago": fila[8],
            "total": float(fila[9]),
            "vendedor_id": fila[10],
            "vendedor": fila[11],
            "cliente": cliente_entrega(fila[12:19]),
            "lineas": lineas_pedido(cursor, item["pedido_id"], cache_presentaciones),
        })
        entregas.append(item)
    return entregas


@entregas_bp.get("/api/entregas/en-curso")
@requiere_token
@requiere_rol("REPARTIDOR")
def entregas_en_curso():
    conexion=None
    try:
        conexion=get_connection()
        with conexion.cursor() as cursor: datos=consultar_en_curso(cursor,request.usuario_actual["usuario_id"])
        return jsonify(datos)
    except (ConnectionError,psycopg2.Error): return error_bd("Error al listar entregas en curso")
    finally:
        if conexion: conexion.close()


def item_ruta(cursor, pedido_id, tipo, entrega_id=None, ultimo_intento_hoy=None, cache=None):
    """Arma un elemento de ruta conservando el mismo detalle comercial por pedido."""
    cursor.execute(
        """
        SELECT p.id, p.cliente_id, p.vendedor_id, p.total, p.condicion_pago,
               v.nombre, c.nombre_negocio, c.representante, c.telefono,
               c.direccion, c.latitud, c.longitud, c.ruta
        FROM pedidos p
        JOIN usuarios v ON v.id = p.vendedor_id
        JOIN clientes c ON c.id = p.cliente_id
        WHERE p.id = %s
        """,
        (pedido_id,),
    )
    fila = cursor.fetchone()
    saldo, vencidas = deuda_cliente(cursor, fila[1], pedido_id)
    return {
        "tipo": tipo,
        "pedido_id": fila[0],
        "entrega_id": entrega_id,
        "vendedor_id": fila[2],
        "vendedor": fila[5],
        "total": float(fila[3]),
        "condicion_pago": fila[4],
        "cliente": cliente_entrega(fila[6:13]),
        "lineas": lineas_pedido(cursor, pedido_id, cache),
        "bloqueado": saldo > 0,
        "saldo_pendiente_cliente": saldo,
        "cuentas_vencidas": vencidas,
        "ultimo_intento_hoy": ultimo_intento_hoy,
    }


@entregas_bp.get("/api/entregas/ruta")
@requiere_token
@requiere_rol("REPARTIDOR")
def ruta_repartidor():
    """Entrega al repartidor sus pendientes, reintentos del día y entregas terminadas."""
    repartidor_id = request.usuario_actual["usuario_id"]
    vendedor_texto = request.args.get("vendedor_id")
    vendedor_id = None
    if vendedor_texto is not None:
        try:
            vendedor_id = int(vendedor_texto)
            if vendedor_id <= 0:
                raise ValueError
        except ValueError:
            return jsonify({"mensaje": "vendedor_id debe ser un entero positivo"}), 400

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cache_presentaciones = {}
            if vendedor_id is not None:
                cursor.execute(
                    """
                    SELECT 1 FROM repartidor_vendedores
                    WHERE repartidor_id = %s AND vendedor_id = %s AND activo = TRUE
                    """,
                    (repartidor_id, vendedor_id),
                )
                if cursor.fetchone() is None:
                    return jsonify({"mensaje": "El vendedor indicado no está asignado a este repartidor"}), 403

            filtro_vendedor = " AND p.vendedor_id = %s" if vendedor_id is not None else ""
            parametros = [repartidor_id]
            if vendedor_id is not None:
                parametros.append(vendedor_id)

            cursor.execute(
                """
                SELECT e.id, e.pedido_id
                FROM entregas e
                JOIN pedidos p ON p.id = e.pedido_id
                WHERE e.repartidor_id = %s AND e.estado = 'PENDIENTE'
                """ + filtro_vendedor + " ORDER BY e.inicio_reparto_en, e.id",
                parametros,
            )
            pendientes = [
                item_ruta(cursor, pedido_id, "PENDIENTE", entrega_id=entrega_id, cache=cache_presentaciones)
                for entrega_id, pedido_id in cursor.fetchall()
            ]

            parametros_reintento = [repartidor_id]
            if vendedor_id is not None:
                parametros_reintento.append(vendedor_id)
            cursor.execute(
                """
                SELECT p.id, intento.motivo_codigo, intento.hora
                FROM pedidos p
                JOIN repartidor_vendedores rv
                  ON rv.vendedor_id = p.vendedor_id
                 AND rv.repartidor_id = %s
                 AND rv.activo = TRUE
                JOIN LATERAL (
                    SELECT e.motivo_codigo,
                           COALESCE(e.fecha_hora_entrega, e.inicio_reparto_en) AS hora
                    FROM entregas e
                    WHERE e.pedido_id = p.id
                      AND e.estado = 'NO_ENTREGADO'
                      AND e.motivo_codigo IN ('TIENDA_CERRADA', 'CLIENTE_AUSENTE')
                      AND (COALESCE(e.fecha_hora_entrega, e.inicio_reparto_en)
                           AT TIME ZONE 'America/Lima')::date =
                          (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date
                    ORDER BY COALESCE(e.fecha_hora_entrega, e.inicio_reparto_en) DESC, e.id DESC
                    LIMIT 1
                ) intento ON TRUE
                WHERE p.estado = 'CONFIRMADO'
                """ + filtro_vendedor + " ORDER BY intento.hora, p.id",
                parametros_reintento,
            )
            reintentar = [
                item_ruta(
                    cursor,
                    pedido_id,
                    "REINTENTAR",
                    ultimo_intento_hoy={"motivo": motivo, "hora": hora.isoformat()},
                    cache=cache_presentaciones,
                )
                for pedido_id, motivo, hora in cursor.fetchall()
            ]

            parametros_entregadas = [repartidor_id]
            if vendedor_id is not None:
                parametros_entregadas.append(vendedor_id)
            cursor.execute(
                """
                SELECT e.id, e.pedido_id, e.fecha_hora_entrega, e.saldo_al_firmar
                FROM entregas e
                JOIN pedidos p ON p.id = e.pedido_id
                WHERE e.repartidor_id = %s
                  AND e.estado = 'ENTREGADO'
                  AND (e.fecha_hora_entrega AT TIME ZONE 'America/Lima')::date =
                      (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date
                """ + filtro_vendedor + " ORDER BY e.fecha_hora_entrega DESC, e.id DESC",
                parametros_entregadas,
            )
            entregadas_hoy = []
            for entrega_id, pedido_id, fecha_hora, saldo_al_firmar in cursor.fetchall():
                item = item_ruta(cursor, pedido_id, "ENTREGADO", entrega_id=entrega_id, cache=cache_presentaciones)
                item["hora"] = fecha_hora.isoformat() if fecha_hora else None
                item["saldo"] = float(saldo_al_firmar or 0)
                entregadas_hoy.append(item)

            parametros_rechazadas = [repartidor_id]
            if vendedor_id is not None:
                parametros_rechazadas.append(vendedor_id)
            cursor.execute(
                """
                SELECT e.id, e.pedido_id, e.motivo_codigo,
                       COALESCE(e.fecha_hora_entrega, e.inicio_reparto_en)
                FROM entregas e
                JOIN pedidos p ON p.id = e.pedido_id
                WHERE e.repartidor_id = %s
                  AND e.estado = 'NO_ENTREGADO'
                  AND e.motivo_codigo IN ('RECHAZO_TOTAL', 'OTRO')
                  AND (COALESCE(e.fecha_hora_entrega, e.inicio_reparto_en)
                       AT TIME ZONE 'America/Lima')::date =
                      (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date
                """ + filtro_vendedor + " ORDER BY COALESCE(e.fecha_hora_entrega, e.inicio_reparto_en) DESC, e.id DESC",
                parametros_rechazadas,
            )
            rechazadas_hoy = []
            for entrega_id, pedido_id, motivo, hora in cursor.fetchall():
                item = item_ruta(cursor, pedido_id, "RECHAZADO", entrega_id=entrega_id, cache=cache_presentaciones)
                item["motivo"] = motivo
                item["hora"] = hora.isoformat() if hora else None
                rechazadas_hoy.append(item)
    except (ConnectionError, psycopg2.Error):
        return error_bd("Error al consultar la ruta del repartidor")
    finally:
        if conexion:
            conexion.close()

    return jsonify({
        "pendientes": pendientes,
        "reintentar": reintentar,
        "entregadas_hoy": entregadas_hoy,
        "rechazadas_hoy": rechazadas_hoy,
    })


def puede_ver_entrega(cursor, entrega_id, usuario_id, rol):
    cursor.execute("SELECT e.repartidor_id,p.vendedor_id FROM entregas e JOIN pedidos p ON p.id=e.pedido_id WHERE e.id=%s",(entrega_id,))
    fila=cursor.fetchone()
    if not fila: return None
    if usuario_puede_ver_entrega(rol, usuario_id, fila[1], fila[0]): return fila
    return False


def resolver_archivo_privado(ruta_relativa, carpeta_esperada):
    """Resuelve un archivo registrado en BD sin aceptar rutas del cliente."""
    if not ruta_relativa:
        return None
    raiz = (Path(current_app.root_path) / "uploads").resolve()
    carpeta = (raiz / carpeta_esperada).resolve()
    candidato = (Path(current_app.root_path) / ruta_relativa).resolve()
    try:
        candidato.relative_to(carpeta)
    except ValueError:
        return None
    if not candidato.is_file():
        return None
    with candidato.open("rb") as archivo:
        formato = detectar_imagen(archivo.read(12))
    if formato not in MIMES_IMAGEN:
        return None
    return candidato, MIMES_IMAGEN[formato]


def enviar_archivo_privado(ruta_relativa, carpeta_esperada, mensaje_no_encontrado):
    """Envía una imagen privada con tipo detectado por cabecera y sin caché."""
    archivo = resolver_archivo_privado(ruta_relativa, carpeta_esperada)
    if archivo is None:
        return jsonify({"mensaje": mensaje_no_encontrado}), 404
    ruta, mime = archivo
    respuesta = send_file(ruta, mimetype=mime, conditional=False, max_age=0)
    respuesta.headers["Cache-Control"] = "private, no-store"
    respuesta.headers["X-Content-Type-Options"] = "nosniff"
    return respuesta


@entregas_bp.get("/api/entregas/<int:entrega_id>")
@requiere_token
def obtener_entrega(entrega_id):
    usuario_id=request.usuario_actual["usuario_id"]; rol=request.usuario_actual["rol"]; conexion=None
    try:
        conexion=get_connection()
        with conexion.cursor() as cursor:
            cache_presentaciones = {}
            acceso=puede_ver_entrega(cursor,entrega_id,usuario_id,rol)
            if acceso is None: return jsonify({"mensaje":"Entrega no encontrada"}),404
            if acceso is False: return jsonify({"mensaje":"No tienes permisos para esta acción"}),403
            cursor.execute(
                """
                SELECT e.id, e.pedido_id, e.repartidor_id, e.estado, e.motivo_codigo,
                       e.inicio_reparto_en, e.fecha_hora_entrega, e.saldo_al_firmar,
                       e.foto_url, e.firma_url, e.firma_hash, e.receptor_es_cliente,
                       e.receptor_nombre, e.receptor_dni, e.receptor_relacion,
                       p.condicion_pago, p.total, p.vendedor_id, v.nombre,
                       c.nombre_negocio, c.representante, c.telefono, c.direccion,
                       c.latitud, c.longitud, c.ruta, r.nombre
                FROM entregas e
                JOIN pedidos p ON p.id = e.pedido_id
                JOIN usuarios v ON v.id = p.vendedor_id
                LEFT JOIN usuarios r ON r.id = e.repartidor_id
                JOIN clientes c ON c.id = p.cliente_id
                WHERE e.id = %s
                """,
                (entrega_id,),
            )
            fila = cursor.fetchone()
            respuesta = serializar_entrega(fila[:8])
            dni = None if fila[11] else (fila[13] if rol in ROLES_GESTION else enmascarar_dni(fila[13]))
            respuesta.update({
                "tiene_foto": bool(fila[8]),
                "tiene_firma": bool(fila[9]),
                "firma_hash_corto": fila[10][:12] if fila[10] else None,
                "receptor": {"es_cliente": fila[11], "nombre": None if fila[11] else fila[12], "dni": dni, "relacion": None if fila[11] else fila[14]},
                "repartidor": {"id": fila[2], "nombre": fila[26]},
                "condicion_pago": fila[15],
                "total": float(fila[16]),
                "vendedor_id": fila[17],
                "vendedor": fila[18],
                # Se conserva cliente como texto para no romper el contrato actual.
                "cliente": fila[19],
                "cliente_detalle": cliente_entrega(fila[19:26]),
            })
            if fila[3] == "PENDIENTE":
                respuesta["lineas"] = [
                    {
                        "id": None,
                        "detalle_pedido_id": linea["detalle_pedido_id"],
                        "producto_id": linea["producto_id"],
                        "presentacion_id": linea["presentacion_id"],
                        "producto": linea["producto"],
                        "presentacion": linea["presentacion"],
                        "cantidad": linea["cantidad"],
                        "cantidad_pedida_base": linea["cantidad_base"],
                        "cantidad_entregada_base": None,
                        "cantidad_rechazada_base": None,
                        "motivo_rechazo": None,
                        "observacion": None,
                        "precio_unitario": linea["precio_unitario"],
                        "subtotal": linea["subtotal"],
                        "subtotal_entregado": None,
                        "presentaciones_rechazables": linea["presentaciones_rechazables"],
                    }
                    for linea in lineas_pedido(cursor, fila[1], cache_presentaciones)
                ]
            else:
                cursor.execute(
                    """
                    SELECT ed.id, dp.id, dp.producto_id, dp.presentacion_id, p.nombre,
                           pr.nombre, ed.cantidad_pedida_base, ed.cantidad_entregada_base,
                           ed.cantidad_rechazada_base, ed.motivo_rechazo, ed.observacion,
                           ed.subtotal_entregado, dp.cantidad, dp.precio_unitario, dp.subtotal
                    FROM entrega_detalles ed
                    JOIN detalle_pedidos dp ON dp.id = ed.detalle_pedido_id
                    JOIN productos p ON p.id = dp.producto_id
                    JOIN presentaciones pr ON pr.id = dp.presentacion_id
                    WHERE ed.entrega_id = %s
                    ORDER BY ed.id
                    """,
                    (entrega_id,),
                )
                respuesta["lineas"] = []
                for linea in cursor.fetchall():
                    respuesta["lineas"].append({
                        "id": linea[0], "detalle_pedido_id": linea[1],
                        "producto_id": linea[2], "presentacion_id": linea[3],
                        "producto": linea[4], "presentacion": linea[5],
                        "cantidad_pedida_base": linea[6], "cantidad_entregada_base": linea[7],
                        "cantidad_rechazada_base": linea[8], "motivo_rechazo": linea[9],
                        "observacion": linea[10], "subtotal_entregado": float(linea[11]),
                        "cantidad": linea[12], "precio_unitario": float(linea[13]),
                        "subtotal": float(linea[14]),
                        "presentaciones_rechazables": presentaciones_rechazables(cursor, linea[2], cache_presentaciones),
                    })
            cursor.execute("SELECT id,monto,metodo,comprobante_url,estado_verificacion,contexto,registrado_en FROM pagos WHERE entrega_id=%s ORDER BY id",(entrega_id,)); respuesta["pagos"]=[{"id":x[0],"monto":float(x[1]),"metodo":x[2],"tiene_comprobante":bool(x[3]),"estado_verificacion":x[4],"contexto":x[5],"registrado_en":fecha_lima_iso(x[6])} for x in cursor.fetchall()]
            cursor.execute("SELECT id,monto_original,saldo,fecha_vencimiento,estado FROM cuentas_por_cobrar WHERE entrega_id=%s",(entrega_id,)); cxc=cursor.fetchone(); respuesta["cuenta_por_cobrar"]={"id":cxc[0],"monto_original":float(cxc[1]),"saldo":float(cxc[2]),"fecha_vencimiento":cxc[3].isoformat(),"estado":cxc[4]} if cxc else None
    except (ConnectionError,psycopg2.Error): return error_bd("Error al consultar la entrega")
    finally:
        if conexion: conexion.close()
    return jsonify(respuesta)


@entregas_bp.get("/api/entregas/<int:entrega_id>/archivos/<tipo>")
@requiere_token
def descargar_archivo_entrega(entrega_id, tipo):
    """Sirve evidencia o firma solo a participantes autorizados de la entrega."""
    if tipo not in {"firma", "foto"}:
        return jsonify({"mensaje": "El tipo de archivo no es válido"}), 404
    usuario_id = request.usuario_actual["usuario_id"]
    rol = request.usuario_actual["rol"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            acceso = puede_ver_entrega(cursor, entrega_id, usuario_id, rol)
            if acceso is None:
                return jsonify({"mensaje": "Entrega no encontrada"}), 404
            if acceso is False:
                return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403
            columna = "firma_url" if tipo == "firma" else "foto_url"
            carpeta = "firmas" if tipo == "firma" else "evidencias"
            cursor.execute(f"SELECT {columna} FROM entregas WHERE id=%s", (entrega_id,))
            ruta_relativa = cursor.fetchone()[0]
    except (ConnectionError, psycopg2.Error):
        return error_bd("Error al obtener el archivo de la entrega")
    finally:
        if conexion:
            conexion.close()
    return enviar_archivo_privado(ruta_relativa, carpeta, "El archivo solicitado no existe")


@entregas_bp.get("/api/entregas/<int:entrega_id>/pagos/<int:pago_id>/comprobante")
@requiere_token
def descargar_comprobante_pago(entrega_id, pago_id):
    """Sirve el comprobante de un pago sin recibir rutas desde la petición."""
    usuario_id = request.usuario_actual["usuario_id"]
    rol = request.usuario_actual["rol"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            acceso = puede_ver_entrega(cursor, entrega_id, usuario_id, rol)
            if acceso is None:
                return jsonify({"mensaje": "Entrega no encontrada"}), 404
            if acceso is False:
                return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403
            cursor.execute(
                "SELECT comprobante_url FROM pagos WHERE id=%s AND entrega_id=%s",
                (pago_id, entrega_id),
            )
            fila = cursor.fetchone()
            if fila is None:
                return jsonify({"mensaje": "Comprobante no encontrado"}), 404
            ruta_relativa = fila[0]
    except (ConnectionError, psycopg2.Error):
        return error_bd("Error al obtener el comprobante del pago")
    finally:
        if conexion:
            conexion.close()
    return enviar_archivo_privado(ruta_relativa, "comprobantes", "El comprobante no existe")


@entregas_bp.get("/api/entregas/historial")
@requiere_token
def historial_entregas():
    rol=request.usuario_actual["rol"]; usuario_id=request.usuario_actual["usuario_id"]; repartidor=request.args.get("repartidor_id"); estado=request.args.get("estado"); desde=request.args.get("desde"); hasta=request.args.get("hasta")
    if rol == "REPARTIDOR": repartidor_id=usuario_id
    elif rol in ROLES_GESTION:
        try: repartidor_id=int(repartidor) if repartidor else None
        except ValueError: return jsonify({"mensaje":"repartidor_id no es válido"}),400
    else: return jsonify({"mensaje":"No tienes permisos para esta acción"}),403
    try: fecha_desde=date.fromisoformat(desde) if desde else None; fecha_hasta=date.fromisoformat(hasta) if hasta else None
    except ValueError: return jsonify({"mensaje":"El rango de fechas no es válido"}),400
    if estado and estado not in {"PENDIENTE","ENTREGADO","NO_ENTREGADO","REPROGRAMADO"}: return jsonify({"mensaje":"El estado de entrega no es válido"}),400
    condiciones=[]; parametros=[]
    if repartidor_id: condiciones.append("e.repartidor_id=%s"); parametros.append(repartidor_id)
    if estado: condiciones.append("e.estado=%s"); parametros.append(estado)
    if fecha_desde: condiciones.append("COALESCE(e.fecha_hora_entrega,e.inicio_reparto_en)::date >= %s"); parametros.append(fecha_desde)
    if fecha_hasta: condiciones.append("COALESCE(e.fecha_hora_entrega,e.inicio_reparto_en)::date <= %s"); parametros.append(fecha_hasta)
    where=" WHERE "+" AND ".join(condiciones) if condiciones else ""
    conexion=None
    try:
        conexion=get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT e.id,e.pedido_id,e.repartidor_id,e.estado,e.motivo_codigo,e.inicio_reparto_en,e.fecha_hora_entrega,e.saldo_al_firmar,c.nombre_negocio FROM entregas e JOIN pedidos p ON p.id=e.pedido_id JOIN clientes c ON c.id=p.cliente_id"+where+" ORDER BY COALESCE(e.fecha_hora_entrega,e.inicio_reparto_en) DESC,e.id DESC",parametros)
            datos=[]
            for fila in cursor.fetchall():
                item=serializar_entrega(fila[:8]); item["cliente"]=fila[8]; datos.append(item)
    except (ConnectionError,psycopg2.Error): return error_bd("Error al listar el historial de entregas")
    finally:
        if conexion: conexion.close()
    return jsonify(datos)


@entregas_bp.post("/api/entregas/<int:entrega_id>/resultado")
@requiere_token
@requiere_rol("REPARTIDOR")
def registrar_resultado(entrega_id):
    """Registra el resultado y vincula únicamente archivos guardados por el servidor.

    La huella canónica es SHA-256 de: bytes de firma +
    ``|entrega|pedido|cliente|receptor|total_entregado_2_decimales|
    saldo_2_decimales|fecha_hora_entrega_utc_iso``. El total se obtiene de
    ``entrega_detalles`` y no de datos enviados por el cliente.
    """
    if (
        request.content_length is not None
        and request.content_length > MAX_TOTAL + 1024 * 1024
    ):
        return jsonify({"mensaje": "La solicitud excede el límite permitido de archivos"}), 413

    bruto=request.form.get("datos")
    try:
        datos=json.loads(bruto) if bruto else None
        if not isinstance(datos,dict): raise ValueError
    except (ValueError,TypeError,json.JSONDecodeError): return jsonify({"mensaje":"El campo datos debe contener un objeto JSON válido"}),400

    # Las rutas y la huella nunca pueden ser proporcionadas por el cliente.
    for campo in ("foto_url", "firma_url", "firma_hash"):
        datos.pop(campo, None)
    pagos=datos.get("pagos",[])
    if not isinstance(pagos,list):
        return jsonify({"mensaje":"pagos debe ser una lista"}),400
    for pago in pagos:
        if not isinstance(pago,dict):
            return jsonify({"mensaje":"Cada pago debe ser un objeto"}),400
        pago.pop("comprobante_url", None)

    resultado = str(datos.get("resultado", "")).upper()
    if resultado != "ENTREGADO" and request.files.get("firma"):
        return jsonify({"mensaje":"La firma solo aplica a entregas realizadas"}),400

    archivos=[]; total=0; conexion=None; confirmado=False
    try:
        conexion=get_connection()
        with conexion.cursor() as cursor:
            acceso=puede_ver_entrega(cursor,entrega_id,request.usuario_actual["usuario_id"],"REPARTIDOR")
            if acceso is None:
                return jsonify({"mensaje":"Entrega no encontrada"}),404
            if acceso is False:
                return jsonify({"mensaje":"No tienes permisos para esta acción"}),403

            foto,total=guardar_imagen(request.files.get("foto"),"evidencias",archivos,total)
            if foto: datos["foto_url"] = foto
            firma,total=guardar_imagen(request.files.get("firma"),"firmas",archivos,total)
            if firma:
                datos["firma_url"]=firma
                # Huella provisional para satisfacer el CHECK; se reemplaza abajo.
                datos["firma_hash"]=sha256(Path(current_app.root_path, firma).read_bytes()).hexdigest()
            for indice,pago in enumerate(pagos):
                archivo,total=guardar_imagen(request.files.get(f"comprobante_{indice}"),"comprobantes",archivos,total)
                if archivo: pago["comprobante_url"]=archivo
            try:
                cursor.execute("SELECT fn_registrar_entrega(%s,%s,%s::jsonb)",(entrega_id,request.usuario_actual["usuario_id"],json.dumps(datos)))
                resumen=cursor.fetchone()[0]
            except psycopg2.DataError as error:
                conexion.rollback(); return jsonify({"mensaje":mensaje_pg(error)}),400
            except psycopg2.Error as error:
                conexion.rollback()
                mensaje = mensaje_pg(error)
                # La cantidad de rechazo mal formada es un error de entrada, no un conflicto de estado.
                codigo = 400 if mensaje.startswith("Solo se puede rechazar en múltiplos de") else 409
                return jsonify({"mensaje": mensaje}), codigo
            if firma and resumen.get("resultado") == "ENTREGADO":
                cursor.execute("""
                    SELECT e.pedido_id,p.cliente_id,e.receptor_es_cliente,
                           e.receptor_nombre,e.receptor_dni,e.receptor_relacion,
                           e.saldo_al_firmar,e.fecha_hora_entrega,
                           COALESCE(SUM(ed.subtotal_entregado),0)
                    FROM entregas e
                    JOIN pedidos p ON p.id=e.pedido_id
                    LEFT JOIN entrega_detalles ed ON ed.entrega_id=e.id
                    WHERE e.id=%s
                    GROUP BY e.id,p.cliente_id
                """,(entrega_id,))
                pedido_id,cliente_id,es_cliente,nombre,dni,relacion,saldo,fecha,total_entregado=cursor.fetchone()
                if fecha is None:
                    raise ValueError("No se pudo obtener la fecha de una entrega realizada")
                cadena=(f"|{entrega_id}|{pedido_id}|{cliente_id}|{es_cliente}|{nombre or ''}|{dni or ''}|{relacion or ''}|{float(total_entregado):.2f}|{float(saldo):.2f}|{fecha.astimezone(timezone.utc).isoformat()}")
                huella=sha256(Path(current_app.root_path,firma).read_bytes()+cadena.encode()).hexdigest()
                cursor.execute("UPDATE entregas SET firma_hash=%s WHERE id=%s",(huella,entrega_id))
        conexion.commit()
        confirmado=True
    except ValueError as error:
        if conexion: conexion.rollback()
        borrar_archivos(archivos); return jsonify({"mensaje":str(error)}),400
    except (ConnectionError,psycopg2.Error):
        if conexion: conexion.rollback()
        return error_bd("Error al registrar el resultado de la entrega")
    finally:
        if conexion: conexion.close()
        if not confirmado:
            borrar_archivos(archivos)
    return jsonify(resumen)
