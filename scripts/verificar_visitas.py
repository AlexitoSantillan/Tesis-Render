"""Calcula la verificacion por permanencia de las visitas de una fecha."""

import sys
from datetime import date

from database import get_connection
from services.verificacion_visitas import verificar_fecha
from utils.tiempo import ahora_lima


def main():
    fecha = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else ahora_lima().date()
    conexion = get_connection()
    try:
        with conexion.cursor() as cursor:
            actualizadas = verificar_fecha(cursor, fecha, ahora_lima())
        conexion.commit()
        print({"fecha": fecha.isoformat(), "actualizadas": actualizadas})
    except Exception:
        conexion.rollback()
        raise
    finally:
        conexion.close()


if __name__ == "__main__":
    main()
