"""Elimina pings de ubicacion vencidos segun parametros_monitoreo.retencion_dias.

Debe ejecutarse con un programador (Task Scheduler en Windows o cron en Linux)
si se desea la purga automatica en la etapa operativa.
"""

from datetime import timedelta

from database import get_connection
from utils.tiempo import ahora_lima


def main():
    conexion = get_connection()
    try:
        with conexion.cursor() as cursor:
            cursor.execute("SELECT retencion_dias FROM parametros_monitoreo WHERE id=1")
            fila = cursor.fetchone()
            if fila is None:
                raise RuntimeError("No existe la configuracion de monitoreo")
            limite = ahora_lima() - timedelta(days=int(fila[0]))
            cursor.execute(
                "DELETE FROM ubicaciones_vendedor WHERE registrado_en < %s",
                (limite,),
            )
            eliminadas = cursor.rowcount
        conexion.commit()
        print({"eliminadas": eliminadas})
    except Exception:
        conexion.rollback()
        raise
    finally:
        conexion.close()


if __name__ == "__main__":
    main()
