"""API para abrir y administrar la ventana diaria de asistencia."""

from datetime import timedelta
import os
from pathlib import Path
from threading import Lock
from uuid import uuid4

import cv2
import numpy as np
import psycopg2
from flask import Blueprint, current_app, jsonify, request, send_file

from database import get_connection
from utils.decorators import requiere_rol, requiere_token
from utils.tiempo import ahora_lima
from services import rostro_service


asistencia_bp = Blueprint("asistencia", __name__)
ROLES_ASISTENCIA = ("GERENTE", "ADMIN", "SECRETARIA")
ROLES_TRABAJADORES = ("VENDEDOR", "REPARTIDOR")
_REGISTRO_INTENTOS = {}
_REGISTRO_INTENTOS_LOCK = Lock()


def _fecha_hora(valor):
    return valor.isoformat() if valor is not None else None


def _estado_ventana(fila, ahora):
    if fila is None:
        return "SIN_ABRIR"
    cerrada_en = fila[4]
    if cerrada_en is not None:
        return "CERRADA"
    if ahora >= fila[3]:
        return "VENCIDA"
    return "ABIERTA"


def _serializar_ventana(fila, ahora):
    estado = _estado_ventana(fila, ahora)
    if fila is None:
        return {
            "estado": estado,
            "hora_actual": _fecha_hora(ahora),
            "abierta_en": None,
            "cierra_en": None,
            "cerrada_en": None,
            "segundos_restantes": 0,
            "abierta_por": None,
        }

    segundos = 0
    if estado == "ABIERTA":
        segundos = max(0, int((fila[3] - ahora).total_seconds()))
    return {
        "estado": estado,
        "hora_actual": _fecha_hora(ahora),
        "abierta_en": _fecha_hora(fila[2]),
        "cierra_en": _fecha_hora(fila[3]),
        "cerrada_en": _fecha_hora(fila[4]),
        "segundos_restantes": segundos,
        "abierta_por": fila[5],
    }


def _leer_ventana(cursor, fecha):
    cursor.execute(
        """
        SELECT av.id, av.fecha, av.abierta_en, av.cierra_en, av.cerrada_en,
               u.nombre
        FROM asistencia_ventanas av
        JOIN usuarios u ON u.id = av.abierta_por
        WHERE av.fecha = %s
        """,
        (fecha,),
    )
    return cursor.fetchone()


def _error_interno(mensaje_log):
    current_app.logger.exception(mensaje_log)
    return jsonify({"mensaje": "Error interno del servidor"}), 500


def _mensaje_trabajador(estado, ya_marco):
    if estado == "SIN_ABRIR":
        return "Aún no se abre la asistencia"
    if estado == "CERRADA":
        return "La asistencia ya se cerró"
    if estado == "VENCIDA":
        return "La asistencia ya venció"
    return "Ya marcaste tu entrada" if ya_marco else "Asistencia abierta"


def _hora_marcacion(fila):
    if fila is None:
        return None
    fecha, registrado_en, hora = fila
    if registrado_en is not None:
        return _fecha_hora(registrado_en)
    if hora is None:
        return None
    return f"{fecha.isoformat()}T{hora.isoformat()}-05:00"


def _estado_trabajador(cursor, usuario_id, ahora, bloquear_ventana=False):
    consulta_ventana = """
        SELECT av.id, av.fecha, av.abierta_en, av.cierra_en, av.cerrada_en,
               u.nombre
        FROM asistencia_ventanas av
        JOIN usuarios u ON u.id = av.abierta_por
        WHERE av.fecha = %s
    """
    if bloquear_ventana:
        consulta_ventana += " FOR UPDATE"
    cursor.execute(consulta_ventana, (ahora.date(),))
    ventana = cursor.fetchone()
    cursor.execute(
        """
        SELECT fecha, registrado_en, hora
        FROM asistencias
        WHERE usuario_id = %s AND fecha = %s AND tipo = 'ENTRADA'
        ORDER BY id DESC
        LIMIT 1
        """ + (" FOR UPDATE" if bloquear_ventana else ""),
        (usuario_id, ahora.date()),
    )
    marcacion = cursor.fetchone()
    estado = _estado_ventana(ventana, ahora)
    segundos = 0
    if estado == "ABIERTA":
        segundos = max(0, int((ventana[3] - ahora).total_seconds()))
    ya_marco = marcacion is not None
    return {
        "estado_ventana": estado,
        "segundos_restantes": segundos,
        "ya_marco": ya_marco,
        "hora_marcacion": _hora_marcacion(marcacion),
        "mensaje": _mensaje_trabajador(estado, ya_marco),
    }, ventana


@asistencia_bp.get("/api/asistencia/mi-estado")
@requiere_token
@requiere_rol(*ROLES_TRABAJADORES)
def mi_estado():
    ahora = ahora_lima()
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            estado, _ = _estado_trabajador(
                cursor, request.usuario_actual["usuario_id"], ahora
            )
        return jsonify(estado)
    except (ConnectionError, psycopg2.Error):
        return _error_interno("No se pudo consultar el estado de asistencia")
    finally:
        if conexion is not None:
            conexion.close()


@asistencia_bp.post("/api/asistencia/marcar")
@requiere_token
@requiere_rol(*ROLES_TRABAJADORES)
def marcar_entrada():
    ahora = ahora_lima()
    conexion = None
    usuario_id = request.usuario_actual["usuario_id"]
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            estado, ventana = _estado_trabajador(
                cursor, usuario_id, ahora, bloquear_ventana=True
            )
            if estado["ya_marco"]:
                conexion.rollback()
                return jsonify(estado)
            if ventana is None:
                conexion.rollback()
                return jsonify({"mensaje": "La asistencia todavía no se abre"}), 409
            if estado["estado_ventana"] == "CERRADA":
                conexion.rollback()
                return jsonify({"mensaje": "La asistencia ya se cerró"}), 409
            if estado["estado_ventana"] == "VENCIDA":
                conexion.rollback()
                return jsonify({"mensaje": "La asistencia ya venció"}), 409
            cursor.execute(
                """
                INSERT INTO asistencias
                    (usuario_id, tipo, fecha, hora, metodo, ventana_id, registrado_en)
                VALUES (%s, 'ENTRADA', %s, %s, 'MANUAL', %s, %s)
                """,
                (
                    usuario_id,
                    ahora.date(),
                    ahora.time().replace(tzinfo=None),
                    ventana[0],
                    ahora,
                ),
            )
            conexion.commit()
            estado["ya_marco"] = True
            estado["hora_marcacion"] = _fecha_hora(ahora)
            estado["mensaje"] = "Entrada marcada correctamente"
            estado["segundos_restantes"] = max(
                0, int((ventana[3] - ahora).total_seconds())
            )
        return jsonify(estado), 201
    except psycopg2.errors.UniqueViolation:
        if conexion is not None:
            conexion.rollback()
        conexion = None
        try:
            conexion = get_connection()
            with conexion.cursor() as cursor:
                estado, _ = _estado_trabajador(cursor, usuario_id, ahora)
            return jsonify(estado)
        except (ConnectionError, psycopg2.Error):
            return _error_interno("No se pudo recuperar la marcación existente")
        finally:
            if conexion is not None:
                conexion.close()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_interno("No se pudo registrar la entrada")
    finally:
        if conexion is not None:
            conexion.close()


@asistencia_bp.get("/api/asistencia/ventana/hoy")
@requiere_token
@requiere_rol(*ROLES_ASISTENCIA)
def ventana_hoy():
    ahora = ahora_lima()
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            fila = _leer_ventana(cursor, ahora.date())
        return jsonify(_serializar_ventana(fila, ahora))
    except (ConnectionError, psycopg2.Error):
        return _error_interno("No se pudo consultar la ventana de asistencia")
    finally:
        if conexion is not None:
            conexion.close()


@asistencia_bp.post("/api/asistencia/ventana/abrir")
@requiere_token
@requiere_rol(*ROLES_ASISTENCIA)
def abrir_ventana():
    ahora = ahora_lima()
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            existente = _leer_ventana(cursor, ahora.date())
            if existente is not None:
                hora = existente[2].astimezone(ahora.tzinfo).strftime("%H:%M")
                conexion.rollback()
                return jsonify({"mensaje": f"Hoy la asistencia ya se abrió a las {hora}"}), 409
            cursor.execute(
                """
                INSERT INTO asistencia_ventanas
                    (fecha, abierta_en, cierra_en, abierta_por)
                VALUES (%s, %s, %s, %s)
                RETURNING id
                """,
                (
                    ahora.date(),
                    ahora,
                    ahora + timedelta(minutes=30),
                    request.usuario_actual["usuario_id"],
                ),
            )
            cursor.fetchone()
            conexion.commit()
            fila = _leer_ventana(cursor, ahora.date())
        return jsonify(_serializar_ventana(fila, ahora)), 201
    except psycopg2.errors.UniqueViolation:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": "Hoy la asistencia ya se abrió en otra sesión."}), 409
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_interno("No se pudo abrir la ventana de asistencia")
    finally:
        if conexion is not None:
            conexion.close()


@asistencia_bp.post("/api/asistencia/ventana/cerrar")
@requiere_token
@requiere_rol(*ROLES_ASISTENCIA)
def cerrar_ventana():
    ahora = ahora_lima()
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            fila = _leer_ventana(cursor, ahora.date())
            if fila is None or fila[4] is not None:
                conexion.rollback()
                return jsonify({"mensaje": "No hay una ventana de asistencia abierta hoy."}), 409
            if ahora >= fila[3]:
                conexion.rollback()
                return jsonify({"mensaje": "La ventana de asistencia ya venció."}), 409
            cursor.execute(
                """
                UPDATE asistencia_ventanas
                SET cerrada_en = %s, cerrada_por = %s
                WHERE id = %s
                """,
                (ahora, request.usuario_actual["usuario_id"], fila[0]),
            )
            conexion.commit()
            fila = _leer_ventana(cursor, ahora.date())
        return jsonify(_serializar_ventana(fila, ahora))
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_interno("No se pudo cerrar la ventana de asistencia")
    finally:
        if conexion is not None:
            conexion.close()


@asistencia_bp.post("/api/asistencia/ventana/reabrir")
@requiere_token
@requiere_rol(*ROLES_ASISTENCIA)
def reabrir_ventana():
    ahora = ahora_lima()
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT av.id, av.fecha, av.abierta_en, av.cierra_en, av.cerrada_en,
                       u.nombre
                FROM asistencia_ventanas av
                JOIN usuarios u ON u.id = av.abierta_por
                WHERE av.fecha = %s
                FOR UPDATE
                """,
                (ahora.date(),),
            )
            fila = cursor.fetchone()
            if fila is None or fila[4] is None:
                conexion.rollback()
                return jsonify({"mensaje": "La ventana no está cerrada manualmente."}), 409
            if ahora >= fila[3]:
                conexion.rollback()
                return jsonify({"mensaje": "La ventana ya venció, no se puede reabrir"}), 409
            cursor.execute(
                """
                UPDATE asistencia_ventanas
                SET cerrada_en = NULL, cerrada_por = NULL
                WHERE id = %s
                """,
                (fila[0],),
            )
            conexion.commit()
            fila = _leer_ventana(cursor, ahora.date())
        return jsonify(_serializar_ventana(fila, ahora))
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_interno("No se pudo reabrir la ventana de asistencia")
    finally:
        if conexion is not None:
            conexion.close()


def _rostro_activo(cursor, usuario_id):
    cursor.execute(
        """
        SELECT id, registrado_en, foto_perfil_ruta
        FROM usuarios_rostros
        WHERE usuario_id = %s AND estado = 'ACTIVO'
        ORDER BY id DESC
        LIMIT 1
        """,
        (usuario_id,),
    )
    return cursor.fetchone()


def _intentos_fallidos_rostro(usuario_id, ahora):
    """Devuelve los fallos de validación conservados en este proceso."""
    limite = ahora - timedelta(hours=1)
    with _REGISTRO_INTENTOS_LOCK:
        anteriores = [
            momento
            for momento in _REGISTRO_INTENTOS.get(usuario_id, [])
            if momento >= limite
        ]
        _REGISTRO_INTENTOS[usuario_id] = anteriores
        return len(anteriores)


def _registrar_fallo_rostro(usuario_id, ahora):
    """Cuenta solo un envío que llegó y falló la validación de imágenes."""
    limite = ahora - timedelta(hours=1)
    with _REGISTRO_INTENTOS_LOCK:
        anteriores = [
            momento
            for momento in _REGISTRO_INTENTOS.get(usuario_id, [])
            if momento >= limite
        ]
        anteriores.append(ahora)
        _REGISTRO_INTENTOS[usuario_id] = anteriores


def _leer_imagen_rostro(campo):
    archivo = request.files.get(campo)
    if archivo is None or not archivo.filename:
        raise ValueError(f"Falta la imagen {campo.replace('_', ' ')}")
    contenido = archivo.read()
    if len(contenido) > rostro_service.MAX_FOTO_BYTES:
        raise ValueError("Cada foto puede pesar como máximo 5 MB")
    if rostro_service.detectar_formato_imagen(contenido) is None:
        raise ValueError(f"La imagen {campo.replace('_', ' ')} debe ser JPEG, PNG o WEBP real")
    imagen = cv2.imdecode(np.frombuffer(contenido, dtype=np.uint8), cv2.IMREAD_COLOR)
    if imagen is None:
        raise ValueError(f"No se pudo leer la imagen {campo.replace('_', ' ')}")
    return contenido, imagen


def _borrar_foto_rostro(ruta_relativa):
    if not ruta_relativa:
        return
    try:
        ruta = rostro_service.ruta_foto_rostro_segura(ruta_relativa)
        ruta.unlink(missing_ok=True)
    except (OSError, ValueError):
        current_app.logger.warning("No se pudo borrar una foto facial temporal")


def _guardar_debug_rechazo(contenido, pose):
    """Guarda una captura rechazada solo si se activa explícitamente en .env."""
    if os.getenv("FACE_DEBUG_GUARDAR", "0") != "1" or not contenido:
        return
    try:
        carpeta = Path(r"C:\Temp\debug_rostro")
        carpeta.mkdir(parents=True, exist_ok=True)
        extension = rostro_service.detectar_formato_imagen(contenido) or "bin"
        destino = carpeta / f"{ahora_lima():%Y%m%d_%H%M%S}_{pose}_{uuid4().hex}.{extension}"
        destino.write_bytes(contenido)
    except OSError:
        current_app.logger.warning(
            "No se pudo guardar la captura de depuración facial: pose=%s",
            pose,
        )


def _mensaje_pose(pose):
    return {
        "FRENTE": "Mira al frente",
        "IZQUIERDA": "Gira un poco más la cabeza a la izquierda",
        "DERECHA": "Gira un poco más la cabeza a la derecha",
    }[pose]


@asistencia_bp.get("/api/asistencia/rostro/estado")
@requiere_token
@requiere_rol(*ROLES_TRABAJADORES)
def estado_rostro():
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            fila = _rostro_activo(cursor, request.usuario_actual["usuario_id"])
        return jsonify(
            {
                "tiene_rostro_activo": fila is not None,
                "registrado_en": _fecha_hora(fila[1]) if fila else None,
                "puede_registrar": fila is None,
            }
        )
    except (ConnectionError, psycopg2.Error):
        return _error_interno("No se pudo consultar el registro facial")
    finally:
        if conexion is not None:
            conexion.close()


@asistencia_bp.post("/api/asistencia/rostro/registrar")
@requiere_token
@requiere_rol(*ROLES_TRABAJADORES)
def registrar_rostro():
    usuario_id = request.usuario_actual["usuario_id"]
    ahora = ahora_lima()
    if request.form.get("consentimiento", "").strip().lower() != "true":
        return jsonify({"mensaje": "Debes aceptar el consentimiento para registrar tu rostro"}), 400

    conexion = None
    foto_ruta = None
    try:
        if _intentos_fallidos_rostro(usuario_id, ahora) >= 10:
            return jsonify({"mensaje": "Has alcanzado el límite de 10 intentos por hora"}), 429

        conexion = get_connection()
        with conexion.cursor() as cursor:
            if _rostro_activo(cursor, usuario_id) is not None:
                conexion.rollback()
                return jsonify(
                    {"mensaje": "Ya tienes un rostro registrado. Para cambiarlo se necesita autorización."}
                ), 409

        campos = (
            ("foto_frente", "FRENTE"),
            ("foto_izquierda", "IZQUIERDA"),
            ("foto_derecha", "DERECHA"),
        )
        fotos = {}
        for campo, pose in campos:
            contenido_actual = None
            try:
                contenido, imagen = _leer_imagen_rostro(campo)
                contenido_actual = contenido
                deteccion, calidad = rostro_service.detectar_rostro_unico(imagen)
                pose_valida, yaw = rostro_service.pose_correcta(deteccion, pose)
                if not pose_valida:
                    current_app.logger.info(
                        "Registro facial rechazado: usuario=%s pose=%s yaw=%s",
                        usuario_id,
                        pose,
                        round(yaw, 4),
                    )
                    if pose == "FRENTE":
                        mensaje = "Mira al frente para registrar la foto de frente"
                    else:
                        mensaje = _mensaje_pose(pose)
                    _, recorte = rostro_service.medir_nitidez(imagen, deteccion)
                    raise rostro_service.RostroError(
                        mensaje,
                        {
                            "resolucion": (imagen.shape[1], imagen.shape[0]),
                            "recorte": recorte,
                            "nitidez": calidad,
                            "umbral": rostro_service.umbral_nitidez(),
                        },
                    )
                embedding = rostro_service.generar_embedding_desde_deteccion(
                    imagen, deteccion
                )
                fotos[pose] = (contenido, embedding, calidad)
            except (rostro_service.RostroError, ValueError) as error:
                detalles = getattr(error, "detalles", {})
                nombre = {
                    "FRENTE": "frente",
                    "IZQUIERDA": "izquierda",
                    "DERECHA": "derecha",
                }[pose]
                current_app.logger.info(
                    "Registro facial rechazado: usuario=%s pose=%s motivo=%s "
                    "resolucion=%sx%s recorte=%sx%s nitidez=%s umbral=%s",
                    usuario_id,
                    pose,
                    error,
                    *(detalles.get("resolucion") or ("-", "-")),
                    *(detalles.get("recorte") or ("-", "-")),
                    detalles.get("nitidez", "-"),
                    detalles.get("umbral", rostro_service.umbral_nitidez()),
                )
                _registrar_fallo_rostro(usuario_id, ahora_lima())
                _guardar_debug_rechazo(contenido_actual, pose)
                return jsonify({"mensaje": f"No se pudo validar la foto de {nombre}: {error}"}), 400

        minimo = float(os.getenv("FACE_REGISTRO_SIMILITUD_MIN", "0.45"))
        frente = fotos["FRENTE"][1]
        for pose in ("IZQUIERDA", "DERECHA"):
            similitud = rostro_service.comparar(frente, fotos[pose][1])
            if similitud < minimo:
                current_app.logger.info(
                    "Registro facial rechazado: usuario=%s pose=%s similitud=%s minimo=%s",
                    usuario_id,
                    pose,
                    round(similitud, 5),
                    minimo,
                )
                _registrar_fallo_rostro(usuario_id, ahora_lima())
                return jsonify(
                    {"mensaje": "Las tres fotos no parecen corresponder a la misma persona"}
                ), 400

        foto_ruta = rostro_service.guardar_foto_rostro(fotos["FRENTE"][0])
        with conexion.cursor() as cursor:
            if _rostro_activo(cursor, usuario_id) is not None:
                conexion.rollback()
                _borrar_foto_rostro(foto_ruta)
                return jsonify(
                    {"mensaje": "Ya tienes un rostro registrado. Para cambiarlo se necesita autorización."}
                ), 409
            cursor.execute(
                """
                INSERT INTO usuarios_rostros (
                    usuario_id, foto_perfil_ruta, modelo_version,
                    registrado_en, registrado_por, consentimiento_en
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id, registrado_en
                """,
                (
                    usuario_id,
                    foto_ruta,
                    rostro_service.MODELO_VERSION,
                    ahora,
                    usuario_id,
                    ahora,
                ),
            )
            rostro_id, registrado_en = cursor.fetchone()
            for pose in ("FRENTE", "IZQUIERDA", "DERECHA"):
                _, embedding, calidad = fotos[pose]
                cursor.execute(
                    """
                    INSERT INTO usuarios_rostro_muestras
                        (rostro_id, pose, embedding_cifrado, calidad)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (
                        rostro_id,
                        pose,
                        rostro_service.cifrar_embedding(embedding),
                        calidad,
                    ),
                )
            cursor.execute(
                "SELECT nombre FROM usuarios WHERE id = %s",
                (usuario_id,),
            )
            nombre_usuario = cursor.fetchone()[0]
            conexion.commit()
        foto_ruta = None
        return jsonify(
            {
                "mensaje": "Rostro registrado correctamente",
                "rostro_id": rostro_id,
                "registrado_en": _fecha_hora(registrado_en),
                "modelo_version": rostro_service.MODELO_VERSION,
                "nombre": nombre_usuario,
            }
        ), 201
    except ValueError as error:
        if conexion is not None:
            conexion.rollback()
        if foto_ruta:
            _borrar_foto_rostro(foto_ruta)
        return jsonify({"mensaje": str(error)}), 400
    except psycopg2.errors.UniqueViolation:
        if conexion is not None:
            conexion.rollback()
        if foto_ruta:
            _borrar_foto_rostro(foto_ruta)
        return jsonify(
            {"mensaje": "Ya tienes un rostro registrado. Para cambiarlo se necesita autorización."}
        ), 409
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        if foto_ruta:
            _borrar_foto_rostro(foto_ruta)
        return _error_interno("No se pudo guardar el registro facial")
    finally:
        if conexion is not None:
            conexion.close()


@asistencia_bp.get("/api/asistencia/rostro/foto")
@requiere_token
@requiere_rol(*ROLES_TRABAJADORES)
def foto_rostro():
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            fila = _rostro_activo(cursor, request.usuario_actual["usuario_id"])
        if fila is None:
            return jsonify({"mensaje": "No tienes un rostro registrado"}), 404
        try:
            ruta = rostro_service.ruta_foto_rostro_segura(fila[2])
        except ValueError:
            current_app.logger.warning(
                "Ruta de foto facial insegura para usuario=%s",
                request.usuario_actual["usuario_id"],
            )
            return jsonify({"mensaje": "La foto de perfil no está disponible"}), 404
        if not ruta.is_file():
            return jsonify({"mensaje": "La foto de perfil no está disponible"}), 404
        respuesta = send_file(ruta, conditional=True, max_age=0)
        respuesta.headers["Cache-Control"] = "no-store"
        respuesta.headers["X-Content-Type-Options"] = "nosniff"
        return respuesta
    except (ConnectionError, psycopg2.Error):
        return _error_interno("No se pudo consultar la foto facial")
    finally:
        if conexion is not None:
            conexion.close()
