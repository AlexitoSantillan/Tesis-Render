"""Crea y elimina una demostración controlada del mapa de monitoreo.

Uso:
    python scripts/demo_monitoreo.py --crear --vendedor-id 2 --confirmo-demo
    python scripts/demo_monitoreo.py --borrar --vendedor-id 2 --confirmo-demo

La demostración inserta ubicaciones directamente en PostgreSQL. El mapa en vivo
solo está disponible de lunes a sábado, entre 07:30 y 17:30 (America/Lima).
"""

import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path

from psycopg2.extras import execute_values

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database import get_connection
from utils.tiempo import ahora_lima


def archivo_demo(vendedor_id):
    return Path(__file__).with_name(f".demo_monitoreo_{vendedor_id}.json")


def parsear_argumentos():
    parser = argparse.ArgumentParser(description="Demo temporal del monitoreo de vendedores")
    grupo = parser.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--crear", action="store_true", help="Crear ubicaciones de demostración")
    grupo.add_argument("--borrar", action="store_true", help="Borrar únicamente los ids guardados")
    parser.add_argument("--vendedor-id", type=int, required=True, help="Vendedor activo para la demo")
    parser.add_argument("--confirmo-demo", action="store_true", help="Confirma que se modificará temporalmente la BD")
    return parser.parse_args()


def crear(vendedor_id):
    destino = archivo_demo(vendedor_id)
    if destino.exists():
        raise RuntimeError(f"Ya existe una demo para el vendedor {vendedor_id}; usa --borrar primero.")
    conexion = get_connection()
    try:
        with conexion.cursor() as cursor:
            cursor.execute(
                "SELECT id FROM usuarios WHERE id=%s AND rol='VENDEDOR' AND activo=TRUE",
                (vendedor_id,),
            )
            if cursor.fetchone() is None:
                raise RuntimeError("El vendedor indicado no existe, no está activo o no tiene el rol VENDEDOR.")
            cursor.execute(
                """SELECT c.id,c.latitud,c.longitud
                   FROM clientes c
                   JOIN asignaciones_clientes ac ON ac.cliente_id=c.id
                   WHERE ac.vendedor_id=%s AND ac.activo=TRUE AND c.activo=TRUE
                     AND c.latitud IS NOT NULL AND c.longitud IS NOT NULL
                   ORDER BY ac.id LIMIT 3""",
                (vendedor_id,),
            )
            clientes = cursor.fetchall()
            if len(clientes) < 3:
                raise RuntimeError("El vendedor necesita al menos 3 clientes activos con coordenadas.")

            ahora = ahora_lima()
            cantidades = (9, 5, 2)
            ubicaciones = []
            for cliente, cantidad in zip(clientes, cantidades):
                for indice in range(cantidad):
                    ubicaciones.append((
                        vendedor_id,
                        cliente[1],
                        cliente[2],
                        10,
                        False,
                        ahora - timedelta(seconds=(cantidad - 1 - indice) * 30),
                    ))
            ids = execute_values(
                cursor,
                """INSERT INTO ubicaciones_vendedor
                   (vendedor_id,latitud,longitud,precision_metros,simulada,registrado_en)
                   VALUES %s RETURNING id""",
                ubicaciones,
                fetch=True,
            )
            ids = [fila[0] for fila in ids]
        conexion.commit()
        destino.write_text(json.dumps({
            "vendedor_id": vendedor_id,
            "ubicacion_ids": ids,
            "creado_en": ahora.isoformat(),
            "nota": "Demo temporal; eliminar con --borrar --confirmo-demo",
        }, indent=2), encoding="utf-8")
        print({"creado": len(ids), "vendedor_id": vendedor_id, "archivo": str(destino)})
    except Exception:
        conexion.rollback()
        raise
    finally:
        conexion.close()


def borrar(vendedor_id):
    origen = archivo_demo(vendedor_id)
    if not origen.exists():
        raise RuntimeError(f"No existe el registro de demo para el vendedor {vendedor_id}.")
    datos = json.loads(origen.read_text(encoding="utf-8"))
    if datos.get("vendedor_id") != vendedor_id or not isinstance(datos.get("ubicacion_ids"), list):
        raise RuntimeError("El archivo de demo no corresponde al vendedor indicado.")
    ids = [int(valor) for valor in datos["ubicacion_ids"]]
    conexion = get_connection()
    try:
        with conexion.cursor() as cursor:
            cursor.execute(
                "DELETE FROM ubicaciones_vendedor WHERE vendedor_id=%s AND id=ANY(%s)",
                (vendedor_id, ids),
            )
            eliminadas = cursor.rowcount
            if eliminadas != len(ids):
                raise RuntimeError(f"Solo se pudieron eliminar {eliminadas} de {len(ids)} ubicaciones; se revierte la operación.")
        conexion.commit()
        origen.unlink()
        print({"eliminadas": eliminadas, "vendedor_id": vendedor_id})
    except Exception:
        conexion.rollback()
        raise
    finally:
        conexion.close()


def main():
    argumentos = parsear_argumentos()
    if not argumentos.confirmo_demo:
        raise SystemExit("Debes incluir --confirmo-demo para crear o borrar la demostración.")
    if argumentos.crear:
        crear(argumentos.vendedor_id)
    else:
        borrar(argumentos.vendedor_id)


if __name__ == "__main__":
    main()
