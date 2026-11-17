"""Prueba manual con Claude real; no guarda la imagen ni escribe en la BD."""

import argparse
import json
from pathlib import Path
import sys


RAIZ_PROYECTO = Path(__file__).resolve().parents[1]
if str(RAIZ_PROYECTO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROYECTO))

# Usa el mismo cargador de variables que la aplicacion (python-dotenv en config.py).
import config  # noqa: F401

from services.imagen_nota import ImagenInvalida, preparar_imagen_nota
from services.llm_proveedor import ErrorProveedor, crear_proveedor


def main():
    parser = argparse.ArgumentParser(description="Analiza una nota de pedido sin crear pedidos")
    parser.add_argument("foto", type=Path)
    parser.add_argument("catalogo", type=Path)
    args = parser.parse_args()
    try:
        preparado = preparar_imagen_nota(args.foto.read_bytes())
        catalogo = json.loads(args.catalogo.read_text(encoding="utf-8"))
        proveedor = crear_proveedor()
        resultado = proveedor.analizar_nota_pedido(preparado.bytes_jpeg, catalogo)
        print(json.dumps(resultado, ensure_ascii=False, indent=2, default=str))
    except ImagenInvalida as error:
        print(json.dumps({"ok": False, "error": error.codigo, "mensaje": str(error)}, ensure_ascii=False))
    except (OSError, ValueError, json.JSONDecodeError):
        print(json.dumps({"ok": False, "error": "entrada_invalida", "mensaje": "No se pudo leer la entrada"}, ensure_ascii=False))
    except ErrorProveedor:
        print(json.dumps({"ok": False, "error": "proveedor_no_disponible", "mensaje": "El servicio de IA no esta disponible"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
