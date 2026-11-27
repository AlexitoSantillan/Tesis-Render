"""Tareas programadas de visitas y ubicaciones.

Se activa únicamente con ENABLE_SCHEDULER=1. Cada tarea usa un advisory lock
de PostgreSQL para que dos procesos Flask no trabajen simultáneamente.
"""

import os
from datetime import time, timedelta

from database import get_connection
from services.verificacion_visitas import verificar_fecha
from utils.tiempo import ahora_lima


_scheduler = None


def _ejecutar_con_lock(nombre, trabajo):
    conexion = get_connection()
    try:
        with conexion.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (nombre,))
            adquirido = cursor.fetchone()[0]
            if not adquirido:
                conexion.rollback()
                return False
            try:
                trabajo(cursor)
                conexion.commit()
                return True
            finally:
                cursor.execute("SELECT pg_advisory_unlock(hashtext(%s))", (nombre,))
    except Exception:
        conexion.rollback()
        raise
    finally:
        conexion.close()


def verificar_visitas_programadas():
    ahora = ahora_lima()
    hora = ahora.time().replace(tzinfo=None)
    if ahora.weekday() > 5 or hora < time(7, 30) or hora > time(18, 0):
        return False
    return _ejecutar_con_lock(
        "albeyro:verificar_visitas",
        lambda cursor: verificar_fecha(cursor, ahora.date(), ahora),
    )


def purgar_ubicaciones_programadas():
    def trabajo(cursor):
        cursor.execute("SELECT retencion_dias FROM parametros_monitoreo WHERE id=1")
        fila = cursor.fetchone()
        if fila is None:
            raise RuntimeError("No existe la configuración de monitoreo")
        limite = ahora_lima() - timedelta(days=int(fila[0]))
        cursor.execute("DELETE FROM ubicaciones_vendedor WHERE registrado_en < %s", (limite,))

    return _ejecutar_con_lock("albeyro:purgar_ubicaciones", trabajo)


def iniciar_scheduler():
    global _scheduler
    if os.getenv("ENABLE_SCHEDULER", "0") != "1":
        return None
    if _scheduler is not None:
        return _scheduler
    try:
        from apscheduler.schedulers.background import BackgroundScheduler
        from apscheduler.triggers.cron import CronTrigger
    except ImportError:
        return None
    _scheduler = BackgroundScheduler(timezone="America/Lima")
    _scheduler.add_job(
        verificar_visitas_programadas,
        CronTrigger(day_of_week="mon-sat", hour="7-18", minute="*/10", timezone="America/Lima"),
        id="verificar_visitas",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    _scheduler.add_job(
        purgar_ubicaciones_programadas,
        CronTrigger(day_of_week="mon-sun", hour=2, minute=0, timezone="America/Lima"),
        id="purgar_ubicaciones",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    _scheduler.start()
    return _scheduler
