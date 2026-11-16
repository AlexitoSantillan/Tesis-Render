"""Reinicia la marcacion de asistencia de hoy para un usuario de pruebas.

Este script solo puede ejecutarse contra la base ``albeyro_test``.

Uso (PowerShell):
    $env:DB_NAME = "albeyro_test"
    python scripts/reiniciar_asistencia_test.py --usuario-id 2 --confirmo-prueba
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import timedelta

from dotenv import load_dotenv


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(ROOT, ".env"), override=False)

if os.getenv("DB_NAME") != "albeyro_test":
    raise SystemExit(
        "Por seguridad, define DB_NAME=albeyro_test. "
        "El script no se ejecutara contra otra base."
    )

if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from database import get_connection  # noqa: E402
from utils.tiempo import ahora_lima  # noqa: E402


def parsear_argumentos():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--usuario-id", type=int, required=True)
    parser.add_argument("--confirmo-prueba", action="store_true")
    parser.add_argument(
        "--limpiar-intentos",
        action="store_true",
        help="Borra solo auditorias fallidas de reconocimiento de hoy",
    )
    parser.add_argument(
        "--abrir-ventana",
        action="store_true",
        help="Abre o reinicia la ventana de hoy por 30 minutos",
    )
    parser.add_argument(
        "--abierta-por",
        type=int,
        help="ID del usuario que figura como responsable de la ventana",
    )
    return parser.parse_args()


def ejecutar(usuario_id, limpiar_intentos=False, abrir_ventana=False, abierta_por=None):
    conexion = get_connection()
    try:
        with conexion.cursor() as cursor:
            cursor.execute("SELECT current_database()")
            base = cursor.fetchone()[0]
            if base != "albeyro_test":
                raise RuntimeError(
                    "La conexion no apunta a albeyro_test; no se borro nada."
                )

            ahora = ahora_lima()
            hoy = ahora.date()
            intentos_borrados = 0
            if limpiar_intentos:
                cursor.execute(
                    """
                    DELETE FROM asistencia_verificaciones
                    WHERE usuario_id = %s
                      AND creado_en >= %s
                      AND resultado IN ('RECHAZADO', 'SIN_ROSTRO',
                                        'VARIOS_ROSTROS', 'ERROR')
                    """,
                    (usuario_id, ahora.replace(hour=0, minute=0, second=0, microsecond=0)),
                )
                intentos_borrados = cursor.rowcount
            ventana = None
            antes = 0
            borradas = 0
            cursor.execute(
                "SELECT id, cierra_en, cerrada_en "
                "FROM asistencia_ventanas WHERE fecha = %s FOR UPDATE",
                (hoy,),
            )
            ventana = cursor.fetchone()
            if abrir_ventana:
                responsable_id = abierta_por
                if responsable_id is None:
                    cursor.execute(
                        """
                        SELECT id FROM usuarios
                        WHERE activo = TRUE
                          AND rol IN ('GERENTE', 'ADMIN', 'SECRETARIA')
                        ORDER BY id
                        LIMIT 1
                        """
                    )
                    responsable = cursor.fetchone()
                    if responsable is None:
                        raise RuntimeError("No existe un usuario gerente, admin o secretaria activo.")
                    responsable_id = responsable[0]
                else:
                    cursor.execute(
                        """
                        SELECT id FROM usuarios
                        WHERE id = %s AND activo = TRUE
                          AND rol IN ('GERENTE', 'ADMIN', 'SECRETARIA')
                        """,
                        (responsable_id,),
                    )
                    if cursor.fetchone() is None:
                        raise RuntimeError("--abierta-por debe ser un usuario activo autorizado.")
                cierra_en = ahora + timedelta(minutes=30)
                if ventana is None:
                    cursor.execute(
                        """
                        INSERT INTO asistencia_ventanas
                            (fecha, abierta_en, cierra_en, abierta_por)
                        VALUES (%s, %s, %s, %s)
                        RETURNING id
                        """,
                        (hoy, ahora, cierra_en, responsable_id),
                    )
                    ventana = (cursor.fetchone()[0], cierra_en, None)
                else:
                    cursor.execute(
                        """
                        UPDATE asistencia_ventanas
                        SET abierta_en = %s, cierra_en = %s,
                            cerrada_en = NULL, cerrada_por = NULL,
                            abierta_por = %s
                        WHERE id = %s
                        """,
                        (ahora, cierra_en, responsable_id, ventana[0]),
                    )
                    ventana = (ventana[0], cierra_en, None)
            elif ventana is None:
                if not limpiar_intentos:
                    raise RuntimeError("No existe una ventana de asistencia para hoy.")
            if ventana is not None and ventana[2] is not None and not (limpiar_intentos or abrir_ventana):
                raise RuntimeError(
                    "La ventana de hoy esta cerrada; abrela o reabrela desde el dashboard."
                )
            if ventana is not None and ahora >= ventana[1] and not (limpiar_intentos or abrir_ventana):
                raise RuntimeError("La ventana de hoy ya vencio.")

            if not limpiar_intentos and not abrir_ventana:
                cursor.execute(
                    "SELECT COUNT(*) FROM asistencias "
                    "WHERE usuario_id = %s AND fecha = %s AND tipo = 'ENTRADA'",
                    (usuario_id, hoy),
                )
                antes = cursor.fetchone()[0]
                cursor.execute(
                    "DELETE FROM asistencias "
                    "WHERE usuario_id = %s AND fecha = %s AND tipo = 'ENTRADA'",
                    (usuario_id, hoy),
                )
                borradas = cursor.rowcount
            conexion.commit()
            print(
                {
                    "base": base,
                    "usuario_id": usuario_id,
                    "fecha": hoy.isoformat(),
                    "ventana_id": ventana[0] if ventana else None,
                    "marcas_antes": antes,
                    "marcas_borradas": borradas,
                    "intentos_fallidos_borrados": intentos_borrados,
                    "ventana_dejada_abierta": bool(ventana and ventana[2] is None and ahora < ventana[1]),
                }
            )
    except Exception:
        conexion.rollback()
        raise
    finally:
        conexion.close()


def main():
    args = parsear_argumentos()
    if not args.confirmo_prueba:
        raise SystemExit("Debes indicar --confirmo-prueba para borrar la marca de prueba.")
    if args.usuario_id <= 0:
        raise SystemExit("--usuario-id debe ser un entero positivo.")
    if not args.limpiar_intentos and not args.abrir_ventana:
        ejecutar(args.usuario_id)
    else:
        ejecutar(
            args.usuario_id,
            limpiar_intentos=args.limpiar_intentos,
            abrir_ventana=args.abrir_ventana,
            abierta_por=args.abierta_por,
        )


if __name__ == "__main__":
    main()
