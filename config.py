"""Configuracion centralizada de la aplicacion."""

import os

from dotenv import load_dotenv


# Carga las variables definidas en el archivo .env de la raiz del proyecto.
load_dotenv()

VERSION_SISTEMA = "1.0.0"
DESARROLLADOR_SISTEMA = "Alex Santillan"


class Config:
    """Valores de configuracion obtenidos desde las variables de entorno."""

    DB_HOST = os.getenv("DB_HOST")
    DB_PORT = os.getenv("DB_PORT")
    DB_NAME = os.getenv("DB_NAME")
    DB_USER = os.getenv("DB_USER")
    DB_PASSWORD = os.getenv("DB_PASSWORD")
    SECRET_KEY = os.getenv("SECRET_KEY")
