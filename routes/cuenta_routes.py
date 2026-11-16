"""Perfil y seguridad de la cuenta autenticada."""

import re
from datetime import timedelta
from pathlib import Path
from threading import Lock
from uuid import uuid4

import psycopg2
from flask import Blueprint, current_app, jsonify, request, send_file

from config import DESARROLLADOR_SISTEMA, VERSION_SISTEMA
from database import get_connection
from utils.auth_utils import hash_password, verificar_password
from utils.decorators import requiere_rol, requiere_token
from utils.entrega import fecha_lima_iso
from utils.tiempo import ahora_lima


cuenta_bp = Blueprint("cuenta", __name__)
ROLES_GESTION_FOTOS = ("GERENTE", "ADMIN")
MAX_FOTO_BYTES = 2 * 1024 * 1024
TELEFONO_RE = re.compile(r"^[0-9+ ]{6,20}$")
PASSWORD_LETRA_RE = re.compile(r"[A-Za-z]")
PASSWORD_NUMERO_RE = re.compile(r"[0-9]")
PASSWORD_MAX_INTENTOS = 5
PASSWORD_VENTANA_MINUTOS = 15
PASSWORD_BLOQUEO_MINUTOS = 15
_intentos_password = {}
_intentos_lock = Lock()


def _error_bd(mensaje):
    current_app.logger.exception(mensaje)
    return jsonify({"mensaje": "Error interno del servidor"}), 500


def _detectar_imagen(contenido):
    """Detecta el formato por bytes mágicos, nunca por el nombre del archivo."""
    if contenido.startswith(b"\xff\xd8\xff"):
        return "jpeg", "image/jpeg"
    if contenido.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image/png"
    if contenido.startswith(b"RIFF") and contenido[8:12] == b"WEBP":
        return "webp", "image/webp"
    return None, None


def _carpeta_fotos(crear=True):
    carpeta = (Path(current_app.root_path) / "uploads" / "perfiles").resolve()
    if crear:
        carpeta.mkdir(parents=True, exist_ok=True)
    return carpeta


def _guardar_foto(contenido, formato):
    extension = {"jpeg": ".jpg", "png": ".png", "webp": ".webp"}[formato]
    destino = _carpeta_fotos() / f"{uuid4().hex}{extension}"
    destino.write_bytes(contenido)
    return f"uploads/perfiles/{destino.name}", destino


def _resolver_foto(ruta_relativa):
    if not ruta_relativa:
        return None
    carpeta = _carpeta_fotos(crear=False)
    candidato = (Path(current_app.root_path) / ruta_relativa).resolve()
    try:
        candidato.relative_to(carpeta)
    except ValueError:
        return None
    if not candidato.is_file():
        return None
    with candidato.open("rb") as archivo:
        formato, mime = _detectar_imagen(archivo.read(12))
    return (candidato, mime) if formato else None


def _borrar_foto(ruta_relativa):
    foto = _resolver_foto(ruta_relativa)
    if foto is not None:
        try:
            foto[0].unlink(missing_ok=True)
        except OSError:
            current_app.logger.warning("No se pudo borrar la foto privada anterior")


def _servir_foto_usuario(usuario_id):
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT foto_perfil_ruta FROM usuarios WHERE id = %s", (usuario_id,))
            fila = cursor.fetchone()
    except (ConnectionError, psycopg2.Error):
        return _error_bd("No se pudo consultar la foto de perfil")
    finally:
        if conexion is not None:
            conexion.close()

    if fila is None or not fila[0]:
        return jsonify({"mensaje": "No hay foto de perfil"}), 404
    archivo = _resolver_foto(fila[0])
    if archivo is None:
        return jsonify({"mensaje": "La foto de perfil no existe"}), 404
    respuesta = send_file(archivo[0], mimetype=archivo[1], conditional=False, max_age=0)
    respuesta.headers["Cache-Control"] = "private, no-store"
    respuesta.headers["X-Content-Type-Options"] = "nosniff"
    return respuesta


def _validar_telefono(valor):
    if valor in (None, ""):
        return None
    if not isinstance(valor, str):
        raise ValueError("El teléfono debe ser texto")
    telefono = valor.strip()
    if not TELEFONO_RE.fullmatch(telefono) or not re.search(r"[0-9]", telefono):
        raise ValueError("El teléfono debe tener entre 6 y 20 caracteres y solo usar dígitos, + o espacios")
    return telefono


def _estado_bloqueo_password(usuario_id, ahora):
    limite = ahora - timedelta(minutes=PASSWORD_VENTANA_MINUTOS)
    with _intentos_lock:
        intentos = [momento for momento in _intentos_password.get(usuario_id, []) if momento >= limite]
        _intentos_password[usuario_id] = intentos
        if len(intentos) < PASSWORD_MAX_INTENTOS:
            return None
        desbloqueo = intentos[-1] + timedelta(minutes=PASSWORD_BLOQUEO_MINUTOS)
        if ahora < desbloqueo:
            return max(1, int((desbloqueo - ahora).total_seconds()))
        _intentos_password[usuario_id] = []
        return None


def _registrar_fallo_password(usuario_id, ahora):
    limite = ahora - timedelta(minutes=PASSWORD_VENTANA_MINUTOS)
    with _intentos_lock:
        intentos = [momento for momento in _intentos_password.get(usuario_id, []) if momento >= limite]
        intentos.append(ahora)
        _intentos_password[usuario_id] = intentos


def _limpiar_fallos_password(usuario_id):
    with _intentos_lock:
        _intentos_password.pop(usuario_id, None)


@cuenta_bp.get("/api/cuenta/perfil")
@requiere_token
def obtener_perfil():
    usuario_id = request.usuario_actual["usuario_id"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, nombre, usuario, rol, telefono,
                       foto_perfil_ruta IS NOT NULL,
                       ultimo_login_en, password_cambiado_en
                FROM usuarios WHERE id = %s
                """,
                (usuario_id,),
            )
            fila = cursor.fetchone()
    except (ConnectionError, psycopg2.Error):
        return _error_bd("No se pudo consultar el perfil")
    finally:
        if conexion is not None:
            conexion.close()
    if fila is None:
        return jsonify({"mensaje": "Usuario no encontrado"}), 404
    return jsonify({
        "id": fila[0],
        "nombre": fila[1],
        "usuario": fila[2],
        "rol": fila[3],
        "telefono": fila[4],
        "tiene_foto": bool(fila[5]),
        "ultimo_login_en": fecha_lima_iso(fila[6]),
        "password_cambiado_en": fecha_lima_iso(fila[7]),
    })


@cuenta_bp.put("/api/cuenta/perfil")
@requiere_token
def actualizar_perfil():
    datos = request.get_json(silent=True) or {}
    if set(datos) - {"telefono"}:
        return jsonify({"mensaje": "Solo se puede actualizar el teléfono"}), 400
    try:
        telefono = _validar_telefono(datos.get("telefono"))
    except ValueError as error:
        return jsonify({"mensaje": str(error)}), 400
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                "UPDATE usuarios SET telefono = %s WHERE id = %s",
                (telefono, request.usuario_actual["usuario_id"]),
            )
            if cursor.rowcount == 0:
                conexion.rollback()
                return jsonify({"mensaje": "Usuario no encontrado"}), 404
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_bd("No se pudo actualizar el perfil")
    finally:
        if conexion is not None:
            conexion.close()
    return jsonify({"mensaje": "Perfil actualizado correctamente", "telefono": telefono})


@cuenta_bp.post("/api/cuenta/foto")
@requiere_token
def subir_foto():
    archivo = request.files.get("foto")
    if archivo is None or not archivo.filename:
        return jsonify({"mensaje": "Debes adjuntar una foto"}), 400
    contenido = archivo.read(MAX_FOTO_BYTES + 1)
    if len(contenido) > MAX_FOTO_BYTES:
        return jsonify({"mensaje": "La foto no puede superar los 2 MB"}), 400
    formato, _ = _detectar_imagen(contenido)
    if formato is None:
        return jsonify({"mensaje": "La foto debe ser JPEG, PNG o WEBP válida"}), 400

    conexion = None
    ruta_nueva = None
    archivo_nuevo = None
    ruta_anterior = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                "SELECT foto_perfil_ruta FROM usuarios WHERE id = %s FOR UPDATE",
                (request.usuario_actual["usuario_id"],),
            )
            fila = cursor.fetchone()
            if fila is None:
                conexion.rollback()
                return jsonify({"mensaje": "Usuario no encontrado"}), 404
            ruta_anterior = fila[0]
            ruta_nueva, archivo_nuevo = _guardar_foto(contenido, formato)
            cursor.execute(
                "UPDATE usuarios SET foto_perfil_ruta = %s WHERE id = %s",
                (ruta_nueva, request.usuario_actual["usuario_id"]),
            )
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        if archivo_nuevo is not None:
            archivo_nuevo.unlink(missing_ok=True)
        return _error_bd("No se pudo guardar la foto de perfil")
    except OSError:
        if conexion is not None:
            conexion.rollback()
        if archivo_nuevo is not None:
            archivo_nuevo.unlink(missing_ok=True)
        return _error_bd("No se pudo escribir la foto de perfil")
    finally:
        if conexion is not None:
            conexion.close()
    if ruta_anterior:
        _borrar_foto(ruta_anterior)
    return jsonify({"mensaje": "Foto de perfil actualizada", "tiene_foto": True})


@cuenta_bp.get("/api/cuenta/foto")
@requiere_token
def foto_propia():
    return _servir_foto_usuario(request.usuario_actual["usuario_id"])


@cuenta_bp.get("/api/usuarios/<int:usuario_id>/foto")
@requiere_token
@requiere_rol(*ROLES_GESTION_FOTOS)
def foto_de_usuario(usuario_id):
    return _servir_foto_usuario(usuario_id)


@cuenta_bp.delete("/api/cuenta/foto")
@requiere_token
def eliminar_foto():
    usuario_id = request.usuario_actual["usuario_id"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT foto_perfil_ruta FROM usuarios WHERE id = %s FOR UPDATE", (usuario_id,))
            fila = cursor.fetchone()
            if fila is None:
                conexion.rollback()
                return jsonify({"mensaje": "Usuario no encontrado"}), 404
            if not fila[0]:
                conexion.rollback()
                return jsonify({"mensaje": "No hay foto de perfil"}), 404
            cursor.execute("UPDATE usuarios SET foto_perfil_ruta = NULL WHERE id = %s", (usuario_id,))
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_bd("No se pudo eliminar la foto de perfil")
    finally:
        if conexion is not None:
            conexion.close()
    _borrar_foto(fila[0])
    return jsonify({"mensaje": "Foto de perfil eliminada", "tiene_foto": False})


@cuenta_bp.put("/api/cuenta/password")
@requiere_token
def cambiar_password():
    datos = request.get_json(silent=True) or {}
    actual = datos.get("password_actual")
    nueva = datos.get("password_nueva")
    confirmacion = datos.get("confirmacion")
    if not all(isinstance(valor, str) for valor in (actual, nueva, confirmacion)):
        return jsonify({"mensaje": "Completa los campos de contraseña"}), 400
    if nueva != confirmacion:
        return jsonify({"mensaje": "La confirmación no coincide"}), 400
    if len(nueva) < 8 or not PASSWORD_LETRA_RE.search(nueva) or not PASSWORD_NUMERO_RE.search(nueva):
        return jsonify({"mensaje": "La nueva contraseña debe tener al menos 8 caracteres, una letra y un número"}), 400

    usuario_id = request.usuario_actual["usuario_id"]
    ahora = ahora_lima()
    segundos = _estado_bloqueo_password(usuario_id, ahora)
    if segundos is not None:
        return jsonify({"mensaje": "Demasiados intentos fallidos. Intenta nuevamente más tarde", "reintentar_en_segundos": segundos}), 429

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT password_hash FROM usuarios WHERE id = %s", (usuario_id,))
            fila = cursor.fetchone()
            if fila is None or not verificar_password(actual, fila[0]):
                _registrar_fallo_password(usuario_id, ahora)
                conexion.rollback()
                return jsonify({"mensaje": "La contraseña actual es incorrecta"}), 400
            if verificar_password(nueva, fila[0]):
                conexion.rollback()
                return jsonify({"mensaje": "La nueva contraseña debe ser diferente a la actual"}), 400
            cursor.execute(
                """
                UPDATE usuarios
                SET password_hash = %s, password_cambiado_en = %s
                WHERE id = %s
                """,
                (hash_password(nueva), ahora, usuario_id),
            )
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_bd("No se pudo cambiar la contraseña")
    finally:
        if conexion is not None:
            conexion.close()
    _limpiar_fallos_password(usuario_id)
    return jsonify({"mensaje": "Contraseña actualizada correctamente"})


@cuenta_bp.get("/api/sistema/info")
@requiere_token
def informacion_sistema():
    estado_bd = "operativa"
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except (ConnectionError, psycopg2.Error):
        estado_bd = "no_disponible"
        current_app.logger.exception("No se pudo comprobar la base de datos")
    finally:
        if conexion is not None:
            conexion.close()
    ahora = ahora_lima()
    return jsonify({
        "version": VERSION_SISTEMA,
        "desarrollador": DESARROLLADOR_SISTEMA,
        "nombre_sistema": "Sistema Inteligente Albeyro",
        "empresa": "Confitería Albeyro",
        "hora_servidor": ahora.isoformat(),
        "zona_horaria": "America/Lima",
        "base_datos": estado_bd,
    })
