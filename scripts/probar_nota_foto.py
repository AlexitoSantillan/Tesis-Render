"""Prueba manual con Claude real; no guarda la imagen ni escribe en la BD."""

import argparse
import json
import logging
import os
from pathlib import Path
import re
import sys


RAIZ_PROYECTO = Path(__file__).resolve().parents[1]
if str(RAIZ_PROYECTO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROYECTO))

# Usa el mismo cargador de variables que la aplicacion (python-dotenv en config.py).
import config  # noqa: F401

from services.imagen_nota import ImagenInvalida, preparar_imagen_nota
from services.llm_proveedor import ErrorProveedor, ProveedorOcupado, crear_proveedor


def _texto_seguro(valor, limite=120):
    """Normaliza un valor diagnostico sin incluir cuerpos ni contenido de prompts."""
    if valor is None:
        return None
    texto = str(valor).replace("\r", " ").replace("\n", " ").strip()
    return texto[:limite]


def _mensaje_api_seguro(valor):
    """Permite el diagnostico de parametros sin dejar pasar una clave accidental."""
    texto = _texto_seguro(valor, 300)
    if not texto:
        return None
    clave = os.getenv("ANTHROPIC_API_KEY")
    if clave:
        texto = texto.replace(clave, "[REDACTADO]")
    return re.sub(r"sk-ant-[A-Za-z0-9_-]+", "[REDACTADO]", texto)[:300]


def _diagnostico_error(error, proveedor):
    """Extrae solo metadatos seguros del error y de su causa SDK."""
    causa = getattr(error, "__cause__", None)
    codigo = getattr(error, "codigo", None)
    http_status = getattr(causa, "status_code", None)
    if http_status is None and isinstance(codigo, int):
        http_status = codigo
    tipo_anthropic = getattr(causa, "type", None)
    request_id = getattr(causa, "request_id", None)
    respuesta = getattr(causa, "response", None)
    encabezados = getattr(respuesta, "headers", {}) if respuesta is not None else {}
    if request_id is None and encabezados:
        request_id = encabezados.get("request-id") or encabezados.get("x-request-id")
    mensaje_api = None
    if http_status in (400, 404):
        mensaje_api = _mensaje_api_seguro(getattr(causa, "api_message", None))
    return {
        "excepcion": error.__class__.__name__,
        "codigo": codigo,
        "http_status": http_status,
        "anthropic_error_type": _texto_seguro(tipo_anthropic),
        "request_id": _texto_seguro(request_id),
        "fallback": bool(getattr(proveedor, "fallback_usado", False)),
        "modelo": _texto_seguro(getattr(proveedor, "_modelo_actual", None)),
        "tokens_entrada": None,
        "tokens_salida": None,
        **({"mensaje_api": mensaje_api} if mensaje_api else {}),
    }


def _activar_debug():
    """Muestra solo los logs ya seguros del adaptador, nunca prompts ni respuestas."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(name)s %(message)s",
        stream=sys.stderr,
        force=True,
    )
    logging.getLogger("services.llm_proveedor").setLevel(logging.INFO)


def main():
    parser = argparse.ArgumentParser(description="Analiza una nota de pedido sin crear pedidos")
    parser.add_argument("foto", type=Path)
    parser.add_argument("catalogo", type=Path)
    parser.add_argument("--debug", action="store_true", help="Muestra metadatos seguros del error")
    args = parser.parse_args()
    if args.debug:
        _activar_debug()
    proveedor = None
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
    except ErrorProveedor as error:
        respuesta = {
            "ok": False,
            "error": "proveedor_no_disponible",
            "mensaje": "El servicio de IA no esta disponible",
        }
        if args.debug:
            respuesta["diagnostico"] = _diagnostico_error(error, proveedor)
        print(json.dumps(respuesta, ensure_ascii=False))
    except Exception as error:
        # Sin --debug se conserva el traceback original para errores inesperados.
        if not args.debug:
            raise
        print(json.dumps({
            "ok": False,
            "error": "error_no_controlado",
            "diagnostico": {
                "excepcion": error.__class__.__name__,
                "fallback": bool(getattr(proveedor, "fallback_usado", False)),
                "modelo": _texto_seguro(getattr(proveedor, "_modelo_actual", None)),
            },
        }, ensure_ascii=False))


if __name__ == "__main__":
    main()
