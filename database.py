"""Conexion a la base de datos PostgreSQL."""

import psycopg2
from psycopg2 import OperationalError

from config import Config


def get_connection():
    """Abre y devuelve una conexion a PostgreSQL.

    Quien invoque esta funcion debe cerrar la conexion con ``conexion.close()``
    cuando termine de utilizarla.
    """
    try:
        return psycopg2.connect(
            host=Config.DB_HOST,
            port=Config.DB_PORT,
            dbname=Config.DB_NAME,
            user=Config.DB_USER,
            password=Config.DB_PASSWORD,
            options="-c timezone=America/Lima",
        )
    except OperationalError as error:
        raise ConnectionError(
            "No se pudo conectar a la base de datos PostgreSQL. "
            "Verifica las variables DB_* del archivo .env y que el servicio "
            "este activo."
        ) from error
