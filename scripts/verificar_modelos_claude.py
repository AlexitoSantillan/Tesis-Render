"""Comprueba modelos Claude disponibles sin ejecutar una generación."""

import os
import sys

from dotenv import load_dotenv


def main():
    # Es el mismo mecanismo que usa config.py al arrancar la aplicación.
    load_dotenv()
    api_key = os.getenv("ANTHROPIC_API_KEY")
    modelo_principal = os.getenv("ANTHROPIC_MODEL")
    modelo_fallback = os.getenv("ANTHROPIC_MODEL_FALLBACK")
    if not api_key or not modelo_principal or not modelo_fallback:
        print("ERROR CONFIGURACION")
        return 2

    try:
        from anthropic import Anthropic

        cliente = Anthropic(api_key=api_key)
        pagina = cliente.models.list(limit=100)
        disponibles = {modelo.id for modelo in pagina.data}
    except AttributeError:
        print("ERROR LISTADO_NO_DISPONIBLE")
        return 2
    except Exception as error:
        codigo = getattr(error, "status_code", None)
        if codigo is None:
            codigo = getattr(error, "code", "DESCONOCIDO")
        print(f"ERROR {codigo}")
        return 2

    print(f"{modelo_principal}: {'OK' if modelo_principal in disponibles else 'NO ENCONTRADO'}")
    print(f"{modelo_fallback}: {'OK' if modelo_fallback in disponibles else 'NO ENCONTRADO'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
