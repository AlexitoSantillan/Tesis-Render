"""Visitas, ubicaciones de vendedores y monitoreo protegido."""

from datetime import date, datetime, time, timedelta, timezone
from functools import wraps
import json
import re

import jwt
import psycopg2
from flask import Blueprint, current_app, jsonify, request

from config import Config
from database import get_connection
from services.verificacion_visitas import (
    distancia_haversine_m,
    segundos_permanencia,
)
from utils.auth_utils import bcrypt, verificar_password
from utils.decorators import requiere_rol, requiere_token
from utils.tiempo import ahora_lima


visitas_bp = Blueprint("visitas", __name__)
ROLES_GESTION = ("GERENTE", "ADMIN")
DIAS = ("LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES", "SABADO", "DOMINGO")
MOTIVOS = {
    "CLIENTE_AUSENTE", "TIENDA_CERRADA", "SIN_DINERO",
    "TIENE_STOCK", "SIN_INTERES", "OTRO",
}


def _error_bd(mensaje):
    current_app.logger.exception(mensaje)
    return jsonify({"mensaje": "Error interno del servidor"}), 500


def _mensaje_pg(error):
    return str(error).splitlines()[0].removeprefix("ERROR: ").strip()


def _parametros(cursor):
    cursor.execute(
        """SELECT radio_pedido_m,radio_permanencia_m,minutos_permanencia,
                   precision_max_m,hora_inicio,hora_fin,dias_activos,
                   retencion_dias,gap_max_segundos
            FROM parametros_monitoreo WHERE id=1"""
    )
    fila = cursor.fetchone()
    if fila is None:
        raise RuntimeError("No existe la configuración de monitoreo")
    return {
        "radio_pedido_m": float(fila[0]),
        "radio_permanencia_m": float(fila[1]),
        "minutos_permanencia": int(fila[2]),
        "precision_max_m": float(fila[3]),
        "hora_inicio": fila[4],
        "hora_fin": fila[5],
        "dias_activos": list(fila[6]),
        "retencion_dias": int(fila[7]),
        "gap_max_segundos": int(fila[8]),
    }


def _parametros_json(parametros):
    """Convierte las horas SQL a texto ISO para respuestas JSON."""
    salida = dict(parametros)
    salida["hora_inicio"] = salida["hora_inicio"].isoformat()
    salida["hora_fin"] = salida["hora_fin"].isoformat()
    return salida


def _en_ventana(hora, parametros):
    dia = DIAS[hora.weekday()]
    hora_local = hora.time().replace(tzinfo=None)
    return dia in parametros["dias_activos"] and (
        parametros["hora_inicio"] <= hora_local <= parametros["hora_fin"]
    )


def _validar_ubicacion(datos):
    if datos is None:
        return None, None
    if not isinstance(datos, dict):
        return None, "La ubicación debe ser un objeto"
    try:
        latitud = float(datos.get("latitud"))
        longitud = float(datos.get("longitud"))
        precision = float(datos.get("precision_metros"))
    except (TypeError, ValueError):
        return None, "latitud, longitud y precision_metros son obligatorios y numéricos"
    if not -90 <= latitud <= 90 or not -180 <= longitud <= 180:
        return None, "Las coordenadas están fuera de rango"
    if precision < 0:
        return None, "precision_metros no puede ser negativa"
    simulada = datos.get("simulada", False)
    if not isinstance(simulada, bool):
        return None, "simulada debe ser booleano"
    return {
        "latitud": latitud,
        "longitud": longitud,
        "precision_metros": precision,
        "simulada": simulada,
    }, None


def _fecha_parametro(valor, nombre):
    if not valor:
        return ahora_lima().date(), None
    try:
        return date.fromisoformat(valor), None
    except (TypeError, ValueError):
        return None, f"{nombre} debe tener formato YYYY-MM-DD"


def _respuesta_sin_verificacion(fila):
    return {
        "visita_id": fila[0],
        "cliente_id": fila[1],
        "nombre_negocio": fila[2],
        "fecha": fila[3].isoformat() if fila[3] else None,
        "hora_inicio": fila[4].isoformat() if fila[4] else None,
        "hora_fin": fila[5].isoformat() if fila[5] else None,
        "resultado": fila[6],
        "estado": fila[7],
    }


def _monitor_token(payload):
    return jwt.encode(payload, Config.SECRET_KEY, algorithm="HS256")


def _politica_clave(clave):
    if (
        not isinstance(clave, str)
        or len(clave) < 12
        or not re.search(r"[A-Z]", clave)
        or not re.search(r"[a-z]", clave)
        or not re.search(r"[0-9]", clave)
        or not re.search(r"[^A-Za-z0-9]", clave)
    ):
        return False
    return True


def _hash_clave(clave):
    return bcrypt.generate_password_hash(clave, rounds=13).decode("utf-8")


def _mensaje_ventana():
    return {
        "mensaje": "El monitoreo solo está disponible de 7:30 a. m. a 5:30 p. m., de lunes a sábado."
    }


def _requiere_monitor(funcion=None, *, permitir_pasado=False):
    def decorador(funcion_real):
        @wraps(funcion_real)
        def protegida(*args, **kwargs):
            encabezado = request.headers.get("Authorization", "")
            esquema, separador, token = encabezado.partition(" ")
            if esquema != "Bearer" or not separador or not token:
                return jsonify({"mensaje": "No autorizado"}), 401
            try:
                payload = jwt.decode(token, Config.SECRET_KEY, algorithms=["HS256"])
            except jwt.InvalidTokenError:
                return jsonify({"mensaje": "No autorizado"}), 401
            if payload.get("tipo_token") != "MONITOREO":
                return jsonify({"mensaje": "Se requiere un token de monitoreo"}), 401
            if payload.get("rol") not in ROLES_GESTION:
                return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403
            conexion = None
            try:
                conexion = get_connection()
                with conexion.cursor() as cursor:
                    cursor.execute("SELECT version FROM clave_monitoreo WHERE id=1")
                    fila_clave = cursor.fetchone()
                    parametros = _parametros(cursor)
            except (ConnectionError, psycopg2.Error, RuntimeError):
                return _error_bd("No se pudo validar el token de monitoreo")
            finally:
                if conexion is not None:
                    conexion.close()
            if fila_clave is None or payload.get("clave_version") != fila_clave[0]:
                return jsonify({"mensaje": "El token de monitoreo ya no es válido"}), 401
            hora = ahora_lima()
            if permitir_pasado:
                fecha_texto = request.args.get("fecha")
                if fecha_texto:
                    try:
                        fecha_consulta = date.fromisoformat(fecha_texto)
                    except ValueError:
                        return jsonify({"mensaje": "fecha debe tener formato YYYY-MM-DD"}), 400
                else:
                    fecha_consulta = hora.date()
                if fecha_consulta == hora.date() and not _en_ventana(hora, parametros):
                    return jsonify(_mensaje_ventana()), 403
            elif not _en_ventana(hora, parametros):
                return jsonify(_mensaje_ventana()), 403
            request.usuario_actual = payload
            return funcion_real(*args, **kwargs)
        return protegida
    return decorador(funcion) if funcion is not None else decorador


@visitas_bp.post("/api/ubicaciones")
@requiere_token
@requiere_rol("VENDEDOR")
def registrar_ubicacion():
    datos = request.get_json(silent=True) or {}
    if not datos:
        return jsonify({"mensaje": "latitud, longitud y precision_metros son obligatorios"}), 400
    ubicacion, error = _validar_ubicacion(datos)
    if error:
        return jsonify({"mensaje": error}), 400
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            parametros = _parametros(cursor)
            ahora = ahora_lima()
            if not _en_ventana(ahora, parametros):
                return jsonify({"registrado": False})
            cursor.execute(
                """SELECT registrado_en FROM ubicaciones_vendedor
                   WHERE vendedor_id=%s ORDER BY registrado_en DESC LIMIT 1""",
                (request.usuario_actual["usuario_id"],),
            )
            anterior = cursor.fetchone()
            if anterior and (ahora - anterior[0].astimezone(ahora.tzinfo)).total_seconds() < 20:
                return jsonify({"registrado": False})
            if (
                ubicacion["precision_metros"] > parametros["precision_max_m"]
                and not ubicacion["simulada"]
            ):
                return jsonify({"registrado": False})
            cursor.execute(
                """INSERT INTO ubicaciones_vendedor
                   (vendedor_id,latitud,longitud,precision_metros,simulada,registrado_en)
                   VALUES (%s,%s,%s,%s,%s,%s)""",
                (
                    request.usuario_actual["usuario_id"], ubicacion["latitud"],
                    ubicacion["longitud"], ubicacion["precision_metros"],
                    ubicacion["simulada"], ahora,
                ),
            )
        conexion.commit()
        return jsonify({"registrado": True})
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_bd("No se pudo registrar la ubicación")
    finally:
        if conexion is not None:
            conexion.close()


@visitas_bp.post("/api/visitas")
@requiere_token
@requiere_rol("VENDEDOR")
def registrar_visita():
    datos = request.get_json(silent=True) or {}
    cliente_id = datos.get("cliente_id")
    motivo = str(datos.get("motivo_sin_compra", "")).strip().upper()
    observaciones = datos.get("observaciones")
    if not isinstance(cliente_id, int) or isinstance(cliente_id, bool) or cliente_id <= 0:
        return jsonify({"mensaje": "cliente_id debe ser un entero positivo"}), 400
    if motivo not in MOTIVOS:
        return jsonify({"mensaje": "motivo_sin_compra no es válido"}), 400
    if observaciones is not None and not isinstance(observaciones, str):
        return jsonify({"mensaje": "observaciones debe ser texto"}), 400
    ubicacion, error = _validar_ubicacion(datos.get("ubicacion"))
    if error:
        return jsonify({"mensaje": error}), 400
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            parametros = _parametros(cursor)
            ahora = ahora_lima()
            cursor.execute(
                """SELECT c.latitud,c.longitud,ac.dia_visita
                   FROM clientes c JOIN asignaciones_clientes ac
                     ON ac.cliente_id=c.id AND ac.vendedor_id=%s AND ac.activo=TRUE
                   WHERE c.id=%s AND c.activo=TRUE""",
                (request.usuario_actual["usuario_id"], cliente_id),
            )
            cliente = cursor.fetchone()
            if cliente is None:
                return jsonify({"mensaje": "El cliente no existe o no está asignado"}), 403
            cursor.execute(
                """SELECT 1 FROM visitas
                   WHERE cliente_id=%s AND vendedor_id=%s AND fecha=%s LIMIT 1""",
                (cliente_id, request.usuario_actual["usuario_id"], ahora.date()),
            )
            if cursor.fetchone():
                return jsonify({"mensaje": "Ya registraste una visita a este cliente hoy"}), 409
            distancia = None
            sin_ubicacion = ubicacion is None
            precision_mala = sin_ubicacion or ubicacion["precision_metros"] > parametros["precision_max_m"]
            simulada = bool(ubicacion and ubicacion["simulada"])
            if ubicacion and cliente[0] is not None and cliente[1] is not None:
                distancia = distancia_haversine_m(
                    ubicacion["latitud"], ubicacion["longitud"], cliente[0], cliente[1]
                )
            validada = (
                distancia is not None
                and distancia <= parametros["radio_pedido_m"]
                and not precision_mala
                and not simulada
            )
            fuera = DIAS[ahora.weekday()] != cliente[2]
            cursor.execute(
                """INSERT INTO visitas
                   (cliente_id,vendedor_id,fecha,hora_inicio,hora_fin,latitud,longitud,
                    distancia_metros,estado,observaciones,origen,resultado,motivo_sin_compra,
                    precision_metros,ubicacion_simulada,fuera_de_ruta,pedido_a_distancia,
                    sin_ubicacion,verificacion_gps,registrado_en)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'DECLARADA','SIN_COMPRA',%s,
                           %s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (
                    cliente_id, request.usuario_actual["usuario_id"], ahora.date(),
                    ahora.time(), ahora.time(),
                    ubicacion["latitud"] if ubicacion else None,
                    ubicacion["longitud"] if ubicacion else None,
                    distancia, "VALIDADA" if validada else "NO_VALIDADA", observaciones,
                    motivo, ubicacion["precision_metros"] if ubicacion else None,
                    simulada, fuera, not validada, sin_ubicacion,
                    "PENDIENTE", ahora,
                ),
            )
            visita_id = cursor.fetchone()[0]
        conexion.commit()
        return jsonify({"id": visita_id, "registrada": True}), 201
    except (ConnectionError, psycopg2.Error) as error:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": _mensaje_pg(error)}), 400
    finally:
        if conexion is not None:
            conexion.close()


@visitas_bp.get("/api/visitas/hoy")
@requiere_token
@requiere_rol("VENDEDOR")
def visitas_hoy_vendedor():
    hoy = ahora_lima().date()
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """SELECT c.id,c.nombre_negocio,c.direccion,c.latitud,c.longitud,
                          ac.dia_visita,v.id,v.fecha,v.hora_inicio,v.hora_fin,v.resultado,v.estado
                   FROM clientes c
                   JOIN asignaciones_clientes ac ON ac.cliente_id=c.id
                     AND ac.vendedor_id=%s AND ac.activo=TRUE AND ac.dia_visita=%s
                   LEFT JOIN LATERAL (
                     SELECT id,fecha,hora_inicio,hora_fin,resultado,estado
                     FROM visitas WHERE cliente_id=c.id AND vendedor_id=%s AND fecha=%s
                     ORDER BY id DESC LIMIT 1
                   ) v ON TRUE
                   WHERE c.activo=TRUE ORDER BY c.nombre_negocio,c.id""",
                (request.usuario_actual["usuario_id"], DIAS[hoy.weekday()],
                 request.usuario_actual["usuario_id"], hoy),
            )
            filas = cursor.fetchall()
        return jsonify({
            "fecha": hoy.isoformat(),
            "clientes": [
                {
                    "cliente_id": f[0], "nombre_negocio": f[1], "direccion": f[2],
                    "latitud": float(f[3]) if f[3] is not None else None,
                    "longitud": float(f[4]) if f[4] is not None else None,
                    "dia_visita": f[5],
                    "estado": "VISITADO" if f[6] else "PENDIENTE",
                    "visita_id": f[6],
                    "fecha_visita": f[7].isoformat() if f[7] else None,
                    "hora_inicio": f[8].isoformat() if f[8] else None,
                    "hora_fin": f[9].isoformat() if f[9] else None,
                    "resultado": f[10] if f[6] else None,
                }
                for f in filas
            ],
        })
    except (ConnectionError, psycopg2.Error):
        return _error_bd("No se pudieron consultar las visitas de hoy")
    finally:
        if conexion is not None:
            conexion.close()


@visitas_bp.get("/api/visitas")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def historial_visitas():
    vendedor_id = request.args.get("vendedor_id")
    cliente_id = request.args.get("cliente_id")
    desde, error = _fecha_parametro(request.args.get("desde"), "desde")
    if error:
        return jsonify({"mensaje": error}), 400
    hasta, error = _fecha_parametro(request.args.get("hasta"), "hasta")
    if error:
        return jsonify({"mensaje": error}), 400
    resultado = request.args.get("resultado")
    verificacion = request.args.get("verificacion_gps")
    fuera = request.args.get("fuera_de_ruta")
    try:
        pagina = max(1, int(request.args.get("pagina", "1")))
        limite = min(100, max(1, int(request.args.get("limite", "20"))))
    except ValueError:
        return jsonify({"mensaje": "página y límite deben ser numéricos"}), 400
    condiciones = ["v.fecha BETWEEN %s AND %s"]
    valores = [desde, hasta]
    for valor, columna in ((vendedor_id, "v.vendedor_id"), (cliente_id, "v.cliente_id")):
        if valor:
            try:
                valores.append(int(valor))
            except ValueError:
                return jsonify({"mensaje": "Los ids deben ser enteros"}), 400
            condiciones.append(f"{columna}=%s")
    if resultado:
        if resultado not in {"CON_PEDIDO", "SIN_COMPRA"}:
            return jsonify({"mensaje": "resultado no es válido"}), 400
        condiciones.append("v.resultado=%s"); valores.append(resultado)
    if verificacion:
        if verificacion not in {"PENDIENTE", "VERIFICADA", "SIN_EVIDENCIA"}:
            return jsonify({"mensaje": "verificacion_gps no es válida"}), 400
        condiciones.append("v.verificacion_gps=%s"); valores.append(verificacion)
    if fuera is not None:
        if fuera not in {"0", "1", "true", "false"}:
            return jsonify({"mensaje": "fuera_de_ruta no es válido"}), 400
        condiciones.append("v.fuera_de_ruta=%s"); valores.append(fuera in {"1", "true"})
    where = " AND ".join(condiciones)
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(f"SELECT COUNT(*) FROM visitas v WHERE {where}", valores)
            total = cursor.fetchone()[0]
            cursor.execute(
                f"""SELECT v.id,v.cliente_id,c.nombre_negocio,v.vendedor_id,u.nombre,
                           v.fecha,v.hora_inicio,v.hora_fin,v.latitud,v.longitud,
                           v.distancia_metros,v.estado,v.origen,v.pedido_id,v.resultado,
                           v.motivo_sin_compra,v.precision_metros,v.ubicacion_simulada,
                           v.fuera_de_ruta,v.pedido_a_distancia,v.sin_ubicacion,
                           v.verificacion_gps,v.permanencia_segundos,v.verificada_en
                    FROM visitas v JOIN clientes c ON c.id=v.cliente_id
                    JOIN usuarios u ON u.id=v.vendedor_id
                    WHERE {where} ORDER BY v.fecha DESC,v.hora_inicio DESC NULLS LAST,v.id DESC
                    LIMIT %s OFFSET %s""",
                [*valores, limite, (pagina - 1) * limite],
            )
            filas = cursor.fetchall()
    except (ConnectionError, psycopg2.Error):
        return _error_bd("No se pudo consultar el historial de visitas")
    finally:
        if conexion is not None:
            conexion.close()
    respuesta = jsonify({"visitas": [
        {
            "id": f[0], "cliente_id": f[1], "cliente": f[2], "vendedor_id": f[3],
            "vendedor": f[4], "fecha": f[5].isoformat(),
            "hora_inicio": f[6].isoformat() if f[6] else None,
            "hora_fin": f[7].isoformat() if f[7] else None,
            "latitud": f[8], "longitud": f[9], "distancia_metros": float(f[10]) if f[10] is not None else None,
            "estado": f[11], "origen": f[12], "pedido_id": f[13], "resultado": f[14],
            "motivo_sin_compra": f[15], "precision_metros": float(f[16]) if f[16] is not None else None,
            "ubicacion_simulada": f[17], "fuera_de_ruta": f[18], "pedido_a_distancia": f[19],
            "sin_ubicacion": f[20], "verificacion_gps": f[21],
            "permanencia_segundos": f[22], "verificada_en": f[23].isoformat() if f[23] else None,
        } for f in filas
    ]})
    respuesta.headers["X-Total-Resultados"] = str(total)
    respuesta.headers["X-Pagina"] = str(pagina)
    respuesta.headers["X-Limite"] = str(limite)
    return respuesta


@visitas_bp.get("/api/visitas/estado-clientes")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def estado_clientes():
    fecha, error = _fecha_parametro(request.args.get("fecha"), "fecha")
    if error:
        return jsonify({"mensaje": error}), 400
    vendedor_id = request.args.get("vendedor_id")
    valores = [fecha]
    filtro = ""
    if vendedor_id:
        try:
            valores.append(int(vendedor_id))
        except ValueError:
            return jsonify({"mensaje": "vendedor_id debe ser entero"}), 400
        filtro = " AND ac.vendedor_id=%s"
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                f"""SELECT c.id,c.nombre_negocio,c.latitud,c.longitud,ac.vendedor_id,
                            ac.dia_visita,v.id,v.estado,v.verificacion_gps,v.fuera_de_ruta,
                            v.permanencia_segundos
                    FROM clientes c JOIN asignaciones_clientes ac
                      ON ac.cliente_id=c.id AND ac.activo=TRUE
                    LEFT JOIN LATERAL (
                      SELECT id,estado,verificacion_gps,fuera_de_ruta,permanencia_segundos
                      FROM visitas WHERE cliente_id=c.id AND vendedor_id=ac.vendedor_id AND fecha=%s
                      ORDER BY id DESC LIMIT 1
                    ) v ON TRUE
                    WHERE c.activo=TRUE AND ac.dia_visita=%s {filtro}
                    ORDER BY c.nombre_negocio,c.id""",
                [fecha, DIAS[fecha.weekday()], *valores[1:]],
            )
            filas = cursor.fetchall()
        return jsonify([{
            "cliente_id": f[0], "nombre_negocio": f[1], "latitud": f[2], "longitud": f[3],
            "vendedor_id": f[4], "dia_visita": f[5],
            "estado": (
                "FUERA_DE_RUTA" if f[6] and f[9] else
                "VISITADO" if f[6] else "PENDIENTE"
            ),
            "verificacion_gps": f[8] if f[6] else None,
            "fuera_de_ruta": f[9] if f[6] else False,
            "permanencia_segundos": f[10] if f[6] else None,
        } for f in filas])
    except (ConnectionError, psycopg2.Error):
        return _error_bd("No se pudo consultar el estado de clientes")
    finally:
        if conexion is not None:
            conexion.close()


@visitas_bp.get("/api/visitas/cumplimiento")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def cumplimiento_visitas():
    fecha, error = _fecha_parametro(request.args.get("fecha"), "fecha")
    if error:
        return jsonify({"mensaje": error}), 400
    vendedor_id = request.args.get("vendedor_id")
    filtro = ""
    valores = [DIAS[fecha.weekday()], fecha]
    if vendedor_id:
        try:
            valores.append(int(vendedor_id))
        except ValueError:
            return jsonify({"mensaje": "vendedor_id debe ser entero"}), 400
        filtro = " AND u.id=%s"
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                f"""SELECT u.id,u.nombre,
                   COUNT(DISTINCT ac.cliente_id) AS tocaban,
                   COUNT(DISTINCT v.cliente_id) FILTER (WHERE v.id IS NOT NULL) AS visitados,
                   COUNT(DISTINCT v.cliente_id) FILTER (WHERE v.resultado='CON_PEDIDO') AS pedidos,
                   COUNT(DISTINCT v.cliente_id) FILTER (WHERE v.resultado='SIN_COMPRA') AS sin_compra,
                   COUNT(DISTINCT v.cliente_id) FILTER (WHERE v.verificacion_gps='VERIFICADA') AS verificadas,
                   COUNT(DISTINCT v.cliente_id) FILTER (WHERE v.verificacion_gps='SIN_EVIDENCIA') AS sin_evidencia,
                   COUNT(DISTINCT v.cliente_id) FILTER (WHERE v.fuera_de_ruta) AS fuera_de_ruta,
                   COUNT(DISTINCT v.cliente_id) FILTER (WHERE v.pedido_a_distancia) AS pedidos_a_distancia,
                   COUNT(DISTINCT v.cliente_id) FILTER (WHERE v.motivo_sin_compra='CLIENTE_AUSENTE') AS motivo_cliente_ausente,
                   COUNT(DISTINCT v.cliente_id) FILTER (WHERE v.motivo_sin_compra='TIENDA_CERRADA') AS motivo_tienda_cerrada,
                   COUNT(DISTINCT v.cliente_id) FILTER (WHERE v.motivo_sin_compra='SIN_DINERO') AS motivo_sin_dinero,
                   COUNT(DISTINCT v.cliente_id) FILTER (WHERE v.motivo_sin_compra='TIENE_STOCK') AS motivo_tiene_stock,
                   COUNT(DISTINCT v.cliente_id) FILTER (WHERE v.motivo_sin_compra='SIN_INTERES') AS motivo_sin_interes,
                   COUNT(DISTINCT v.cliente_id) FILTER (WHERE v.motivo_sin_compra='OTRO') AS motivo_otro,
                   MIN(COALESCE(v.hora_inicio, (v.registrado_en AT TIME ZONE 'America/Lima')::time)),
                   MAX(COALESCE(v.hora_fin, (v.registrado_en AT TIME ZONE 'America/Lima')::time)),
                   COUNT(DISTINCT v.id) FILTER (WHERE v.origen='DECLARADA') AS visitas_declaradas,
                   COUNT(DISTINCT v.id) FILTER (WHERE v.verificacion_gps='VERIFICADA') AS visitas_verificadas,
                   COALESCE(SUM(v.permanencia_segundos),0) AS tiempo_total_clientes_segundos
                FROM usuarios u
                LEFT JOIN asignaciones_clientes ac ON ac.vendedor_id=u.id AND ac.activo=TRUE
                  AND ac.dia_visita=%s
                LEFT JOIN clientes c ON c.id=ac.cliente_id AND c.activo=TRUE
                LEFT JOIN visitas v ON v.vendedor_id=u.id AND v.cliente_id=c.id AND v.fecha=%s
                WHERE u.rol='VENDEDOR' AND u.activo=TRUE {filtro}
                GROUP BY u.id,u.nombre ORDER BY u.nombre,u.id""",
                valores,
            )
            filas = cursor.fetchall()
        return jsonify([{
            "vendedor_id": f[0], "vendedor": f[1], "tocaban": f[2], "visitados": f[3],
            "pedidos": f[4], "sin_compra": f[5], "verificadas": f[6],
            "sin_evidencia": f[7], "pendientes": max(0, f[2] - f[3]),
            "fuera_de_ruta": f[8], "pedidos_a_distancia": f[9],
            "motivos_sin_compra": {
                "CLIENTE_AUSENTE": f[10], "TIENDA_CERRADA": f[11],
                "SIN_DINERO": f[12], "TIENE_STOCK": f[13],
                "SIN_INTERES": f[14], "OTRO": f[15],
            },
            "primera_hora": f[16].isoformat() if f[16] else None,
            "ultima_hora": f[17].isoformat() if f[17] else None,
            "visitas_declaradas": f[18],
            "visitas_verificadas": f[19],
            "tiempo_total_clientes_segundos": f[20],
            "cobertura": round(f[3] / f[2], 4) if f[2] else 0,
            "efectividad": round(f[4] / f[3], 4) if f[3] else 0,
        } for f in filas])
    except (ConnectionError, psycopg2.Error):
        return _error_bd("No se pudo calcular el cumplimiento")
    finally:
        if conexion is not None:
            conexion.close()


@visitas_bp.get("/api/monitoreo/clave/estado")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def estado_clave_monitoreo():
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT 1 FROM clave_monitoreo WHERE id=1")
            configurada = cursor.fetchone() is not None
            cursor.execute(
                "SELECT bloqueada_hasta FROM monitoreo_intentos WHERE usuario_id=%s",
                (request.usuario_actual["usuario_id"],),
            )
            fila = cursor.fetchone()
        return jsonify({
            "configurada": configurada,
            "bloqueada_hasta": fila[0].isoformat() if fila and fila[0] else None,
        })
    except (ConnectionError, psycopg2.Error):
        return _error_bd("No se pudo consultar el estado de la clave")
    finally:
        if conexion is not None:
            conexion.close()


def _validar_clave_nueva(clave):
    if not _politica_clave(clave):
        return "La clave debe tener al menos 12 caracteres, mayúscula, minúscula, número y símbolo."
    return None


@visitas_bp.post("/api/monitoreo/clave/configurar")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def configurar_clave_monitoreo():
    datos = request.get_json(silent=True) or {}
    password_login = datos.get("password_login")
    clave_nueva = datos.get("clave_nueva")
    error = _validar_clave_nueva(clave_nueva)
    if error:
        return jsonify({"mensaje": error}), 400
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT 1 FROM clave_monitoreo WHERE id=1")
            if cursor.fetchone() is not None:
                return jsonify({"mensaje": "La clave de monitoreo ya está configurada."}), 409
            cursor.execute(
                "SELECT password_hash FROM usuarios WHERE id=%s AND activo=TRUE",
                (request.usuario_actual["usuario_id"],),
            )
            fila = cursor.fetchone()
            if fila is None or not isinstance(password_login, str) or not verificar_password(password_login, fila[0]):
                return jsonify({"mensaje": "La contraseña de login no es correcta."}), 403
            if verificar_password(clave_nueva, fila[0]):
                return jsonify({"mensaje": "La clave de monitoreo no puede ser igual a la contraseña de login."}), 400
            cursor.execute(
                """INSERT INTO clave_monitoreo(id,hash,version,actualizada_en,actualizada_por)
                   VALUES (1,%s,1,%s,%s)""",
                (_hash_clave(clave_nueva), ahora_lima(), request.usuario_actual["usuario_id"]),
            )
            cursor.execute("DELETE FROM monitoreo_intentos")
            _registrar_acceso(cursor, request.usuario_actual["usuario_id"], "CLAVE_CREADA")
        conexion.commit()
        return jsonify({"configurada": True}), 201
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_bd("No se pudo configurar la clave de monitoreo")
    finally:
        if conexion is not None:
            conexion.close()


@visitas_bp.post("/api/monitoreo/clave/cambiar")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def cambiar_clave_monitoreo():
    datos = request.get_json(silent=True) or {}
    clave_actual = datos.get("clave_actual")
    clave_nueva = datos.get("clave_nueva")
    error = _validar_clave_nueva(clave_nueva)
    if error:
        return jsonify({"mensaje": error}), 400
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT hash,version FROM clave_monitoreo WHERE id=1 FOR UPDATE")
            fila = cursor.fetchone()
            if fila is None:
                return jsonify({"mensaje": "La clave de monitoreo no está configurada."}), 409
            if not isinstance(clave_actual, str) or not verificar_password(clave_actual, fila[0]):
                return jsonify({"mensaje": "La clave actual no es correcta."}), 403
            if clave_actual == clave_nueva:
                return jsonify({"mensaje": "La nueva clave debe ser diferente."}), 400
            cursor.execute(
                """UPDATE clave_monitoreo SET hash=%s,version=version+1,
                          actualizada_en=%s,actualizada_por=%s WHERE id=1""",
                (_hash_clave(clave_nueva), ahora_lima(), request.usuario_actual["usuario_id"]),
            )
            cursor.execute("DELETE FROM monitoreo_intentos")
            _registrar_acceso(cursor, request.usuario_actual["usuario_id"], "CLAVE_CAMBIADA")
        conexion.commit()
        return jsonify({"configurada": True}), 200
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_bd("No se pudo cambiar la clave de monitoreo")
    finally:
        if conexion is not None:
            conexion.close()


@visitas_bp.post("/api/monitoreo/desbloquear")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def desbloquear_monitoreo():
    datos = request.get_json(silent=True) or {}
    clave = datos.get("clave")
    if not isinstance(clave, str) or not clave:
        return jsonify({"mensaje": "clave es obligatoria"}), 400
    usuario_id = request.usuario_actual["usuario_id"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            ahora = ahora_lima()
            cursor.execute("SELECT hash,version FROM clave_monitoreo WHERE id=1")
            clave_fila = cursor.fetchone()
            if clave_fila is None:
                return jsonify({"mensaje": "La clave de monitoreo no está configurada."}), 409
            cursor.execute(
                "SELECT fallos_consecutivos,bloqueada_hasta FROM monitoreo_intentos WHERE usuario_id=%s FOR UPDATE",
                (usuario_id,),
            )
            intento = cursor.fetchone()
            if intento and intento[1] and intento[1] > ahora:
                segundos = max(1, int((intento[1] - ahora).total_seconds()))
                return jsonify({
                    "mensaje": "El desbloqueo está bloqueado temporalmente.",
                    "reintentar_en_segundos": segundos,
                }), 429
            correcto = verificar_password(clave, clave_fila[0])
            if correcto:
                cursor.execute(
                    """INSERT INTO monitoreo_intentos(usuario_id,fallos_consecutivos,bloqueada_hasta)
                       VALUES (%s,0,NULL)
                       ON CONFLICT (usuario_id) DO UPDATE
                       SET fallos_consecutivos=0,bloqueada_hasta=NULL""",
                    (usuario_id,),
                )
                _registrar_acceso(cursor, usuario_id, "DESBLOQUEO")
            else:
                fallos = (intento[0] if intento else 0) + 1
                bloqueada_hasta = ahora + timedelta(minutes=20) if fallos >= 5 else None
                cursor.execute(
                    """INSERT INTO monitoreo_intentos(usuario_id,fallos_consecutivos,bloqueada_hasta)
                       VALUES (%s,%s,%s)
                       ON CONFLICT (usuario_id) DO UPDATE
                       SET fallos_consecutivos=EXCLUDED.fallos_consecutivos,
                           bloqueada_hasta=EXCLUDED.bloqueada_hasta""",
                    (usuario_id, fallos, bloqueada_hasta),
                )
                _registrar_acceso(cursor, usuario_id, "DESBLOQUEO_FALLIDO")
                if bloqueada_hasta:
                    _registrar_acceso(cursor, usuario_id, "BLOQUEADO")
                    conexion.commit()
                    return jsonify({
                        "mensaje": "Demasiados intentos fallidos. El desbloqueo quedó bloqueado por 20 minutos.",
                        "reintentar_en_segundos": 1200,
                    }), 429
        conexion.commit()
        if not correcto:
            return jsonify({"mensaje": "La clave de monitoreo no es correcta."}), 401
        token = _monitor_token({
            "usuario_id": usuario_id,
            "rol": request.usuario_actual["rol"],
            "tipo_token": "MONITOREO",
            "clave_version": clave_fila[1],
            # La expiración es tiempo técnico UTC; la ventana de negocio usa ahora_lima().
            "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
        })
        return jsonify({"token_monitoreo": token, "expira_en_minutos": 15})
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_bd("No se pudo desbloquear el monitoreo")
    finally:
        if conexion is not None:
            conexion.close()


@visitas_bp.get("/api/monitoreo/accesos")
@_requiere_monitor
def listar_accesos_monitoreo():
    try:
        pagina = max(1, int(request.args.get("pagina", "1")))
        limite = min(100, max(1, int(request.args.get("limite", "20"))))
    except ValueError:
        return jsonify({"mensaje": "pagina y limite deben ser numéricos"}), 400
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM accesos_monitoreo")
            total = cursor.fetchone()[0]
            cursor.execute(
                """SELECT a.id,a.usuario_id,u.nombre,a.accion,a.ip,a.creado_en
                   FROM accesos_monitoreo a JOIN usuarios u ON u.id=a.usuario_id
                   ORDER BY a.creado_en DESC,a.id DESC LIMIT %s OFFSET %s""",
                (limite, (pagina - 1) * limite),
            )
            filas = cursor.fetchall()
        respuesta = jsonify({"accesos": [
            {"id": f[0], "usuario_id": f[1], "usuario": f[2], "accion": f[3],
             "ip": f[4], "creado_en": f[5].isoformat() if f[5] else None}
            for f in filas
        ]})
        respuesta.headers["X-Total-Resultados"] = str(total)
        respuesta.headers["X-Pagina"] = str(pagina)
        respuesta.headers["X-Limite"] = str(limite)
        return respuesta
    except (ConnectionError, psycopg2.Error):
        return _error_bd("No se pudieron consultar los accesos de monitoreo")
    finally:
        if conexion is not None:
            conexion.close()


def _registrar_acceso(cursor, usuario_id, accion):
    cursor.execute(
        "INSERT INTO accesos_monitoreo (usuario_id,accion,ip,creado_en) VALUES (%s,%s,%s,%s)",
        (usuario_id, accion, request.remote_addr, ahora_lima()),
    )


@visitas_bp.get("/api/monitoreo/vendedores/en-vivo")
@_requiere_monitor
def vendedores_en_vivo():
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            parametros = _parametros(cursor)
            ahora = ahora_lima()
            cursor.execute(
                """SELECT u.id,u.nombre,uv.latitud,uv.longitud,
                          uv.precision_metros,uv.simulada,uv.registrado_en
                   FROM usuarios u
                   LEFT JOIN LATERAL (
                       SELECT latitud,longitud,precision_metros,simulada,registrado_en
                       FROM ubicaciones_vendedor
                       WHERE vendedor_id=u.id
                         AND (registrado_en AT TIME ZONE 'America/Lima')::date=%s
                       ORDER BY registrado_en DESC LIMIT 1
                   ) uv ON TRUE
                   WHERE u.rol='VENDEDOR' AND u.activo=TRUE
                   ORDER BY u.id""",
                (ahora.date(),),
            )
            filas = cursor.fetchall()
            salida = []
            for fila in filas:
                registrado = fila[6].astimezone(ahora.tzinfo) if fila[6] else None
                estado = (
                    "ACTIVO" if registrado and (ahora - registrado) <= timedelta(minutes=10)
                    else "SIN_SENAL"
                )
                if fila[2] is not None and fila[3] is not None:
                    cursor.execute(
                    """SELECT registrado_en,latitud,longitud
                       FROM ubicaciones_vendedor
                       WHERE vendedor_id=%s
                         AND (registrado_en AT TIME ZONE 'America/Lima')::date=%s
                         AND precision_metros IS NOT NULL
                         AND precision_metros <= %s
                         AND COALESCE(simulada,FALSE)=FALSE
                       ORDER BY registrado_en""",
                        (fila[0], ahora.date(), parametros["precision_max_m"]),
                    )
                    puntos_vendedor = cursor.fetchall()
                else:
                    puntos_vendedor = []
                if fila[2] is not None and fila[3] is not None:
                    cursor.execute(
                    """SELECT c.id,c.nombre_negocio,c.latitud,c.longitud
                       FROM clientes c WHERE c.activo=TRUE AND c.latitud IS NOT NULL AND c.longitud IS NOT NULL
                       ORDER BY ((c.latitud-%s)^2 + (c.longitud-%s)^2) LIMIT 20""",
                        (fila[2], fila[3]),
                    )
                else:
                    cursor.execute("SELECT NULL WHERE FALSE")
                cercano = None
                for cliente in cursor.fetchall():
                    distancia = distancia_haversine_m(fila[2], fila[3], cliente[2], cliente[3])
                    if distancia <= parametros["radio_permanencia_m"]:
                        segundos = segundos_permanencia(
                            puntos_vendedor, cliente[2], cliente[3],
                            parametros["radio_permanencia_m"],
                            parametros["gap_max_segundos"],
                        )
                        cercano = {
                            "cliente_id": cliente[0], "nombre_negocio": cliente[1],
                            "minutos_acumulados": round(segundos / 60, 2),
                        }
                        break
                salida.append({
                    "vendedor_id": fila[0], "vendedor": fila[1], "latitud": fila[2],
                    "longitud": fila[3], "precision_metros": float(fila[4]) if fila[4] is not None else None,
                    "hora": registrado.isoformat() if registrado else None,
                    "simulada": fila[5] if fila[5] is not None else False,
                    "estado": estado,
                    "cliente_cercano": cercano,
                })
            _registrar_acceso(cursor, request.usuario_actual["usuario_id"], "VER_EN_VIVO")
        conexion.commit()
        return jsonify(salida)
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_bd("No se pudo consultar el monitoreo en vivo")
    finally:
        if conexion is not None:
            conexion.close()


@visitas_bp.get("/api/monitoreo/vendedores/<int:vendedor_id>/recorrido")
@_requiere_monitor(permitir_pasado=True)
def recorrido_vendedor(vendedor_id):
    fecha, error = _fecha_parametro(request.args.get("fecha"), "fecha")
    if error:
        return jsonify({"mensaje": error}), 400
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """SELECT registrado_en,latitud,longitud,precision_metros,simulada
                   FROM ubicaciones_vendedor
                   WHERE vendedor_id=%s AND (registrado_en AT TIME ZONE 'America/Lima')::date=%s
                   ORDER BY registrado_en""",
                (vendedor_id, fecha),
            )
            puntos = [{
                "hora": f[0].astimezone(ahora_lima().tzinfo).isoformat(),
                "latitud": f[1], "longitud": f[2],
                "precision_metros": float(f[3]) if f[3] is not None else None,
                "simulada": f[4],
            } for f in cursor.fetchall()]
            cursor.execute(
                """SELECT id,cliente_id,permanencia_segundos,verificacion_gps,
                          resultado,origen
                   FROM visitas
                   WHERE vendedor_id=%s AND fecha=%s
                   ORDER BY hora_inicio NULLS LAST,id""",
                (vendedor_id, fecha),
            )
            visitas = [{
                "id": f[0], "cliente_id": f[1],
                "permanencia_segundos": f[2],
                "verificacion_gps": f[3], "resultado": f[4], "origen": f[5],
            } for f in cursor.fetchall()]
            _registrar_acceso(cursor, request.usuario_actual["usuario_id"], "VER_RECORRIDO")
        conexion.commit()
        return jsonify({
            "vendedor_id": vendedor_id, "fecha": fecha.isoformat(),
            "puntos": puntos, "visitas": visitas,
        })
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_bd("No se pudo consultar el recorrido")
    finally:
        if conexion is not None:
            conexion.close()


@visitas_bp.get("/api/monitoreo/parametros")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def obtener_parametros():
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            parametros = _parametros(cursor)
        return jsonify(_parametros_json(parametros))
    except (ConnectionError, psycopg2.Error, RuntimeError):
        return _error_bd("No se pudieron consultar los parámetros")
    finally:
        if conexion is not None:
            conexion.close()


@visitas_bp.put("/api/monitoreo/parametros")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def actualizar_parametros():
    datos = request.get_json(silent=True) or {}
    requeridos = (
        "radio_pedido_m", "radio_permanencia_m", "minutos_permanencia",
        "precision_max_m", "hora_inicio", "hora_fin", "dias_activos",
        "retencion_dias", "gap_max_segundos",
    )
    if any(clave not in datos for clave in requeridos):
        return jsonify({"mensaje": "Faltan parámetros de monitoreo"}), 400
    try:
        radio_pedido = float(datos["radio_pedido_m"])
        radio_permanencia = float(datos["radio_permanencia_m"])
        minutos = int(datos["minutos_permanencia"])
        precision = float(datos["precision_max_m"])
        retencion = int(datos["retencion_dias"])
        gap = int(datos["gap_max_segundos"])
        hora_inicio = time.fromisoformat(datos["hora_inicio"])
        hora_fin = time.fromisoformat(datos["hora_fin"])
    except (TypeError, ValueError):
        return jsonify({"mensaje": "Los parámetros tienen un formato inválido"}), 400
    dias = datos["dias_activos"]
    if not isinstance(dias, list) or not dias or any(dia not in DIAS for dia in dias):
        return jsonify({"mensaje": "dias_activos no es válido"}), 400
    if min(radio_pedido, radio_permanencia, precision, minutos, retencion, gap) <= 0 or hora_inicio >= hora_fin:
        return jsonify({"mensaje": "Los parámetros deben ser positivos y el horario válido"}), 400
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT to_jsonb(p) FROM parametros_monitoreo p WHERE id=1")
            anterior = cursor.fetchone()[0]
            cursor.execute(
                """INSERT INTO parametros_monitoreo_historial(parametros_id,configuracion,cambiado_por)
                   VALUES (1,%s::jsonb,%s)""",
                (json.dumps(anterior), request.usuario_actual["usuario_id"]),
            )
            cursor.execute(
                """UPDATE parametros_monitoreo SET radio_pedido_m=%s,radio_permanencia_m=%s,
                   minutos_permanencia=%s,precision_max_m=%s,hora_inicio=%s,hora_fin=%s,
                   dias_activos=%s,retencion_dias=%s,gap_max_segundos=%s,
                   actualizado_por=%s,actualizado_en=%s WHERE id=1""",
                (radio_pedido, radio_permanencia, minutos, precision, hora_inicio, hora_fin,
                 dias, retencion, gap, request.usuario_actual["usuario_id"], ahora_lima()),
            )
            actualizados = _parametros(cursor)
        conexion.commit()
        return jsonify(_parametros_json(actualizados))
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_bd("No se pudieron actualizar los parámetros")
    finally:
        if conexion is not None:
            conexion.close()
