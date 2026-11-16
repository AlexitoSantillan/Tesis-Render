r"""Mide similitud facial contra las muestras activas de un usuario de prueba.

Solo lee datos y solo acepta la base albeyro_test.

Uso:
    $env:DB_NAME = "albeyro_test"
    python scripts/calibrar_marcacion_facial_test.py --usuario-id 2 --foto C:\Temp\foto.jpg
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import cv2
import numpy as np
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=False)
if os.getenv("DB_NAME") != "albeyro_test":
    raise SystemExit("Por seguridad, define DB_NAME=albeyro_test.")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from database import get_connection  # noqa: E402
from services import rostro_service  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--usuario-id", type=int, required=True)
    parser.add_argument("--foto", type=Path, required=True)
    args = parser.parse_args()
    if not args.foto.is_file():
        raise SystemExit("La foto indicada no existe.")

    contenido = args.foto.read_bytes()
    if rostro_service.detectar_formato_imagen(contenido) is None:
        raise SystemExit("La foto debe ser JPEG, PNG o WEBP real.")
    imagen = cv2.imdecode(np.frombuffer(contenido, dtype=np.uint8), cv2.IMREAD_COLOR)
    if imagen is None:
        raise SystemExit("No se pudo leer la foto.")
    deteccion, calidad = rostro_service.detectar_rostro_unico(imagen)
    embedding = rostro_service.generar_embedding_desde_deteccion(imagen, deteccion)

    conexion = get_connection()
    try:
        with conexion.cursor() as cursor:
            cursor.execute("SELECT current_database()")
            base = cursor.fetchone()[0]
            if base != "albeyro_test":
                raise RuntimeError("La conexion no apunta a albeyro_test.")
            cursor.execute(
                """
                SELECT m.pose, m.embedding_cifrado
                FROM usuarios_rostros r
                JOIN usuarios_rostro_muestras m ON m.rostro_id = r.id
                WHERE r.usuario_id = %s AND r.estado = 'ACTIVO'
                ORDER BY m.pose
                """,
                (args.usuario_id,),
            )
            muestras = cursor.fetchall()
        if not muestras:
            raise SystemExit("El usuario no tiene un rostro activo registrado.")
        resultados = []
        for pose, cifrado in muestras:
            referencia = rostro_service.descifrar_embedding(cifrado)
            resultados.append(
                (pose, rostro_service.comparar(embedding, referencia))
            )
        print({
            "base": base,
            "usuario_id": args.usuario_id,
            "foto": str(args.foto),
            "resolucion": f"{imagen.shape[1]}x{imagen.shape[0]}",
            "nitidez": round(calidad, 4),
            "umbral_aceptar": rostro_service.umbral_aceptar(),
            "similitudes": {pose: round(valor, 6) for pose, valor in resultados},
            "mejor_similitud": round(max(valor for _, valor in resultados), 6),
        })
    finally:
        conexion.rollback()
        conexion.close()


if __name__ == "__main__":
    main()
