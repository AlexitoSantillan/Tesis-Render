"""Servicio interno de detección, embeddings y almacenamiento de rostros.

No expone rutas HTTP. Las imágenes y los embeddings deben llegar aquí desde una
ruta autenticada en una etapa posterior.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
from pathlib import Path
from threading import Lock
from uuid import uuid4

import cv2
import numpy as np
from cryptography.fernet import Fernet, InvalidToken


MODELO_YUNET = "face_detection_yunet_2023mar.onnx"
MODELO_SFACE = "face_recognition_sface_2021dec.onnx"
MODELO_VERSION = "yunet2023mar+sface2021dec"
MAX_FOTO_BYTES = 5 * 1024 * 1024
_modelos = None
_modelos_lock = Lock()


class RostroError(ValueError):
    """Error de entrada o calidad facial que puede mostrarse al usuario."""

    def __init__(self, mensaje, detalles=None):
        super().__init__(mensaje)
        self.detalles = detalles or {}


def umbral_nitidez(pose=None):
    """Umbral sobre el recorte facial fijo, con tolerancia para perfiles."""
    base = float(os.getenv("FACE_NITIDEZ_MIN", "50"))
    if pose == "FRENTE":
        return float(os.getenv("FACE_NITIDEZ_MIN_FRENTE", "70"))
    if pose in {"IZQUIERDA", "DERECHA"}:
        return float(os.getenv("FACE_NITIDEZ_MIN_LATERAL", "45"))
    return base


def _directorio_modelos():
    configurado = os.getenv("FACE_MODELS_DIR")
    if configurado:
        return Path(configurado).expanduser().resolve()
    return (Path(__file__).resolve().parents[1] / "models" / "faciales").resolve()


def _hashes_desde_versiones(directorio):
    versiones = directorio / "VERSIONES.txt"
    if not versiones.is_file():
        raise RuntimeError(
            f"No se encontró {versiones}. Copia VERSIONES.txt junto a los modelos."
        )
    texto = versiones.read_text(encoding="utf-8")
    hashes = {}
    modelo_actual = None
    for linea in texto.splitlines():
        nombre = linea.strip()
        if nombre in (MODELO_YUNET, MODELO_SFACE):
            modelo_actual = nombre
            continue
        encontrado = re.search(r"SHA-256:\s*([0-9a-fA-F]{64})", linea)
        if encontrado and modelo_actual:
            hashes[modelo_actual] = encontrado.group(1).lower()
            modelo_actual = None
    faltantes = [nombre for nombre in (MODELO_YUNET, MODELO_SFACE) if nombre not in hashes]
    if faltantes:
        raise RuntimeError(
            "VERSIONES.txt no contiene SHA-256 para: " + ", ".join(faltantes)
        )
    return hashes


def _verificar_modelo(ruta, esperado):
    if not ruta.is_file():
        raise RuntimeError(f"No se encontró el modelo facial: {ruta}")
    sha = hashlib.sha256()
    with ruta.open("rb") as archivo:
        for bloque in iter(lambda: archivo.read(1024 * 1024), b""):
            sha.update(bloque)
    actual = sha.hexdigest().lower()
    if actual != esperado:
        raise RuntimeError(
            f"Hash incorrecto para {ruta.name}: se esperaba {esperado}, se obtuvo {actual}"
        )


def _cargar_modelos():
    global _modelos
    if _modelos is not None:
        return _modelos
    with _modelos_lock:
        if _modelos is not None:
            return _modelos
        directorio = _directorio_modelos()
        hashes = _hashes_desde_versiones(directorio)
        yunet = directorio / MODELO_YUNET
        sface = directorio / MODELO_SFACE
        _verificar_modelo(yunet, hashes[MODELO_YUNET])
        _verificar_modelo(sface, hashes[MODELO_SFACE])
        try:
            detector_umbral = float(os.getenv("FACE_DETECTOR_SCORE_MIN", "0.80"))
            detector = cv2.FaceDetectorYN.create(
                str(yunet), "", (320, 320), detector_umbral, 0.3, 5000
            )
            reconocedor = cv2.FaceRecognizerSF.create(str(sface), "")
        except Exception as error:
            raise RuntimeError(f"No se pudieron cargar los modelos faciales: {error}") from error
        _modelos = (detector, reconocedor)
        return _modelos


def _recorte_facial(imagen, deteccion, lado=256, pose=None):
    """Extrae y normaliza el recorte facial para medir nitidez."""
    alto, ancho = imagen.shape[:2]
    x, y, w, h = [float(valor) for valor in deteccion[:4]]
    izquierdo = max(0, int(np.floor(x)))
    superior = max(0, int(np.floor(y)))
    derecho = min(ancho, int(np.ceil(x + w)))
    inferior = min(alto, int(np.ceil(y + h)))
    if derecho <= izquierdo or inferior <= superior:
        raise RostroError(
            "No se pudo recortar el rostro",
            {
                "resolucion": (ancho, alto),
                "recorte": (0, 0),
                "nitidez": None,
                "umbral": umbral_nitidez(pose),
            },
        )
    recorte = imagen[superior:inferior, izquierdo:derecho]
    normalizado = cv2.resize(recorte, (lado, lado), interpolation=cv2.INTER_AREA)
    return normalizado, (derecho - izquierdo, inferior - superior)


def medir_nitidez(imagen, deteccion, pose=None):
    """Mide la varianza Laplaciana en un recorte facial fijo de 256x256."""
    normalizado, tamanio = _recorte_facial(imagen, deteccion, pose=pose)
    gris = cv2.cvtColor(normalizado, cv2.COLOR_BGR2GRAY)
    valor = float(cv2.Laplacian(gris, cv2.CV_64F).var())
    return valor, tamanio


def detectar_rostro_unico(imagen, pose=None):
    """Devuelve ``(deteccion, nitidez)`` y valida cero, varios o baja calidad."""
    if not isinstance(imagen, np.ndarray) or imagen.ndim != 3 or imagen.shape[2] != 3:
        raise RostroError("La imagen no tiene un formato válido")
    alto, ancho = imagen.shape[:2]
    if alto < 80 or ancho < 80:
        raise RostroError(
            "La imagen es demasiado pequeña",
            {"resolucion": (ancho, alto), "recorte": (0, 0), "nitidez": None,
             "umbral": umbral_nitidez(pose)},
        )
    detector, _ = _cargar_modelos()
    detector.setInputSize((ancho, alto))
    _, rostros = detector.detect(imagen)
    cantidad = 0 if rostros is None else len(rostros)
    if cantidad == 0:
        raise RostroError(
            "No se detectó ningún rostro",
            {"resolucion": (ancho, alto), "recorte": (0, 0), "nitidez": None,
             "umbral": umbral_nitidez(pose)},
        )
    if cantidad > 1:
        raise RostroError(
            "La imagen debe contener un solo rostro",
            {"resolucion": (ancho, alto), "recorte": (0, 0), "nitidez": None,
             "umbral": umbral_nitidez(pose)},
        )
    deteccion = rostros[0]
    nitidez, tamanio = medir_nitidez(imagen, deteccion, pose=pose)
    if nitidez < umbral_nitidez(pose):
        raise RostroError(
            "La foto está movida, desenfocada o tiene poca luz",
            {
                "resolucion": (ancho, alto),
                "recorte": tamanio,
                "nitidez": nitidez,
                "umbral": umbral_nitidez(pose),
            },
        )
    return deteccion, nitidez


def generar_embedding(imagen):
    """Detecta, alinea y genera un embedding facial normalizado."""
    deteccion, _ = detectar_rostro_unico(imagen)
    _, reconocedor = _cargar_modelos()
    alineada = reconocedor.alignCrop(imagen, deteccion)
    embedding = np.asarray(reconocedor.feature(alineada), dtype=np.float32).reshape(-1)
    norma = float(np.linalg.norm(embedding))
    if norma == 0:
        raise RostroError("No se pudo generar un embedding facial válido")
    return embedding / norma


def generar_embedding_desde_deteccion(imagen, deteccion):
    """Genera un embedding usando una detección ya validada."""
    if not isinstance(imagen, np.ndarray) or deteccion is None:
        raise RostroError("No hay una detección facial válida")
    _, reconocedor = _cargar_modelos()
    alineada = reconocedor.alignCrop(imagen, deteccion)
    embedding = np.asarray(reconocedor.feature(alineada), dtype=np.float32).reshape(-1)
    norma = float(np.linalg.norm(embedding))
    if norma == 0:
        raise RostroError("No se pudo generar un embedding facial válido")
    return embedding / norma


def estimar_yaw(deteccion):
    """Estima el giro horizontal con nariz y ojos de YuNet."""
    ojo_derecho = np.asarray(deteccion[4:6], dtype=np.float32)
    ojo_izquierdo = np.asarray(deteccion[6:8], dtype=np.float32)
    nariz = np.asarray(deteccion[8:10], dtype=np.float32)
    distancia_ojos = float(np.linalg.norm(ojo_izquierdo - ojo_derecho))
    if distancia_ojos <= 0:
        raise RostroError("No se pudo estimar el giro del rostro")
    centro_ojos = (ojo_derecho + ojo_izquierdo) / 2
    return float((nariz[0] - centro_ojos[0]) / distancia_ojos)


def pose_correcta(deteccion, pose):
    """Valida FRENTE/IZQUIERDA/DERECHA con umbrales configurables."""
    yaw = estimar_yaw(deteccion)
    frente_max = float(os.getenv("FACE_POSE_FRENTE_MAX", "0.20"))
    lado_min = float(os.getenv("FACE_POSE_LADO_MIN", "0.08"))
    izquierda_signo = float(os.getenv("FACE_POSE_IZQUIERDA_SIGNO", "-1"))
    if pose == "FRENTE":
        return abs(yaw) <= frente_max, yaw
    if pose == "IZQUIERDA":
        return yaw * izquierda_signo >= lado_min, yaw
    if pose == "DERECHA":
        return yaw * izquierda_signo <= -lado_min, yaw
    raise ValueError(f"Pose no válida: {pose}")


def umbral_giro(pose):
    """Devuelve el umbral normalizado usado para validar una pose."""
    if pose == "FRENTE":
        return float(os.getenv("FACE_POSE_FRENTE_MAX", "0.20"))
    if pose in {"IZQUIERDA", "DERECHA"}:
        return float(os.getenv("FACE_POSE_LADO_MIN", "0.08"))
    raise ValueError(f"Pose no válida: {pose}")


def comparar(embedding_a, embedding_b):
    """Devuelve la similitud coseno entre dos embeddings."""
    a = np.asarray(embedding_a, dtype=np.float32).reshape(-1)
    b = np.asarray(embedding_b, dtype=np.float32).reshape(-1)
    if a.size == 0 or b.size == 0 or a.size != b.size:
        raise ValueError("Los embeddings no tienen dimensiones compatibles")
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na == 0 or nb == 0:
        raise ValueError("No se puede comparar un embedding vacío")
    return float(np.clip(np.dot(a, b) / (na * nb), -1.0, 1.0))


def promedio_normalizado(lista_embeddings):
    """Promedia embeddings y normaliza el resultado."""
    if not lista_embeddings:
        raise ValueError("Se necesita al menos un embedding")
    vectores = [np.asarray(item, dtype=np.float32).reshape(-1) for item in lista_embeddings]
    dimensiones = {item.size for item in vectores}
    if len(dimensiones) != 1 or 0 in dimensiones:
        raise ValueError("Los embeddings no tienen dimensiones compatibles")
    promedio = np.mean(np.stack(vectores), axis=0)
    norma = float(np.linalg.norm(promedio))
    if norma == 0:
        raise ValueError("El promedio de embeddings no es válido")
    return promedio / norma


def _fernet():
    clave = os.getenv("FACE_ENCRYPTION_KEY")
    if not clave:
        raise RuntimeError("FACE_ENCRYPTION_KEY no está configurada")
    try:
        return Fernet(clave.encode("ascii"))
    except Exception as error:
        raise RuntimeError("FACE_ENCRYPTION_KEY no es una clave Fernet válida") from error


def cifrar_embedding(embedding):
    """Serializa y cifra un embedding con Fernet."""
    vector = np.asarray(embedding, dtype=np.float32).reshape(-1)
    if vector.size == 0:
        raise ValueError("No se puede cifrar un embedding vacío")
    buffer = io.BytesIO()
    np.save(buffer, vector, allow_pickle=False)
    return _fernet().encrypt(buffer.getvalue())


def descifrar_embedding(embedding_cifrado):
    """Descifra un embedding almacenado en BYTEA."""
    try:
        datos = _fernet().decrypt(bytes(embedding_cifrado))
        vector = np.load(io.BytesIO(datos), allow_pickle=False)
    except (InvalidToken, ValueError, OSError) as error:
        raise ValueError("No se pudo descifrar el embedding facial") from error
    vector = np.asarray(vector, dtype=np.float32).reshape(-1)
    if vector.size == 0:
        raise ValueError("El embedding descifrado está vacío")
    return vector


def umbral_aceptar():
    return float(os.getenv("FACE_UMBRAL_ACEPTAR", "0.62"))


def umbral_repetir():
    return float(os.getenv("FACE_UMBRAL_REPETIR", "0.55"))


def frames_minimos():
    return int(os.getenv("FACE_FRAMES_MIN", "3"))


def frames_totales():
    return int(os.getenv("FACE_FRAMES_TOTAL", "5"))


def detectar_formato_imagen(contenido):
    """Reconoce JPEG, PNG o WEBP por bytes mágicos."""
    if contenido.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if contenido.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if contenido.startswith(b"RIFF") and contenido[8:12] == b"WEBP":
        return "webp"
    return None


def guardar_foto_rostro(contenido, raiz=None):
    """Guarda una foto de frente fuera de ``static`` y devuelve ruta relativa."""
    if len(contenido) > MAX_FOTO_BYTES:
        raise ValueError("La foto puede pesar como máximo 5 MB")
    extension = detectar_formato_imagen(contenido)
    if not extension:
        raise ValueError("El archivo debe ser una imagen JPEG, PNG o WEBP real")
    base = Path(raiz or Path(__file__).resolve().parents[1] / "uploads").resolve()
    carpeta = (base / "rostros").resolve()
    if carpeta != base and base not in carpeta.parents:
        raise ValueError("La carpeta de rostros no es segura")
    carpeta.mkdir(parents=True, exist_ok=True)
    destino = (carpeta / f"{uuid4().hex}.{extension}").resolve()
    if base not in destino.parents:
        raise ValueError("La ruta de la foto no es segura")
    destino.write_bytes(contenido)
    return f"uploads/rostros/{destino.name}"


def ruta_foto_rostro_segura(ruta_relativa, raiz=None):
    """Resuelve una ruta guardada y bloquea traversal fuera de uploads."""
    base = Path(raiz or Path(__file__).resolve().parents[1] / "uploads").resolve()
    candidata = (base.parent / ruta_relativa).resolve()
    rostros = (base / "rostros").resolve()
    if candidata == rostros or rostros not in candidata.parents:
        raise ValueError("La ruta de la foto no es segura")
    return candidata


def reiniciar_modelos():
    """Hook exclusivo para pruebas: libera la caché de modelos."""
    global _modelos
    with _modelos_lock:
        _modelos = None
