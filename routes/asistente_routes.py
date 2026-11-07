"""Endpoint protegido del asistente, sin operaciones de escritura."""

import inspect
import time

from flask import Blueprint, current_app, jsonify, request

from services.asistente_alcance import (
    ClasificacionInvalida,
    RESPUESTA_FUERA_DE_AMBITO,
    clasificar_ambito,
    instrucciones_sistema,
)
from services.asistente_ayuda import TEXTO_AYUDA
from services.asistente_tools import (
    clientes_de_vendedor,
    equipo_de_trabajo,
    estado_de_pedido,
    ficha_cliente,
    proveedores_con_ingresos,
    repartidores_y_entregas,
    resumen_general,
    stock_de_producto,
    ventas_por_cliente,
    ventas_por_vendedor,
)
from services.llm_proveedor import AsistenteNoConfigurado, ProveedorOcupado, crear_proveedor
from utils.decorators import requiere_rol, requiere_token


asistente_bp = Blueprint("asistente", __name__)
HERRAMIENTAS = {
    "ventas_por_vendedor": ventas_por_vendedor,
    "ventas_por_cliente": ventas_por_cliente,
    "estado_de_pedido": estado_de_pedido,
    "stock_de_producto": stock_de_producto,
    "clientes_de_vendedor": clientes_de_vendedor,
    "resumen_general": resumen_general,
    "equipo_de_trabajo": equipo_de_trabajo,
    "ficha_cliente": ficha_cliente,
    "proveedores_con_ingresos": proveedores_con_ingresos,
    "repartidores_y_entregas": repartidores_y_entregas,
}
MENSAJE_ASISTENTE_OCUPADO = "El asistente está ocupado, intenta de nuevo en un minuto."


def _validar_cuerpo(datos):
    if not isinstance(datos, dict) or set(datos) - {"mensaje", "historial"}:
        return None
    mensaje = datos.get("mensaje")
    historial = datos.get("historial", [])
    if not isinstance(mensaje, str) or not 1 <= len(mensaje.strip()) <= 500:
        return None
    if not isinstance(historial, list) or len(historial) > 6:
        return None
    historial_limpio = []
    for item in historial:
        if (
            not isinstance(item, dict)
            or set(item) != {"rol", "texto"}
            or item.get("rol") not in {"usuario", "asistente"}
            or not isinstance(item.get("texto"), str)
            or not 1 <= len(item["texto"].strip()) <= 500
        ):
            return None
        historial_limpio.append({"rol": item["rol"], "texto": item["texto"].strip()})

    historial_filtrado = []
    mensajes_no_confiables = {RESPUESTA_FUERA_DE_AMBITO, MENSAJE_ASISTENTE_OCUPADO}
    for item in historial_limpio:
        if item["rol"] == "asistente" and item["texto"] in mensajes_no_confiables:
            if historial_filtrado and historial_filtrado[-1]["rol"] == "usuario":
                historial_filtrado.pop()
            continue
        historial_filtrado.append(item)
    return mensaje.strip(), historial_filtrado


def _ejecutor_herramientas(ctx):
    def ejecutar(nombre, argumentos):
        funcion = HERRAMIENTAS.get(nombre)
        if funcion is None or not isinstance(argumentos, dict):
            return {"error": "parametro_invalido", "detalle": "herramienta no valida"}
        try:
            inspect.signature(funcion).bind(ctx, **argumentos)
        except TypeError:
            return {"error": "parametro_invalido", "detalle": "argumentos no validos"}
        return funcion(ctx, **argumentos)
    return ejecutar


def _proveedor_actual():
    fabrica = current_app.config.get("ASISTENTE_PROVEEDOR_FACTORY", crear_proveedor)
    return fabrica()


@asistente_bp.post("/api/asistente")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def consultar_asistente():
    """Responde una consulta solo despues de validar entrada y alcance."""
    validado = _validar_cuerpo(request.get_json(silent=True))
    if validado is None:
        return jsonify({"error": "parametro_invalido", "mensaje": "Solicitud no valida"}), 400
    mensaje, historial = validado
    contexto = {
        "id": request.usuario_actual["usuario_id"],
        "rol": request.usuario_actual["rol"],
    }
    usadas = []
    via_clasificacion = "invalida"
    ms_conversacion = 0
    inicio_conversacion = None
    clasificacion_completada = False
    codigo_http = 200
    clasificacion_conversacion = "normal"
    try:
        proveedor = _proveedor_actual()
        ambito, via_clasificacion = clasificar_ambito(proveedor, mensaje)
        clasificacion_completada = True
        if ambito != "sistema":
            return jsonify({
                "respuesta": RESPUESTA_FUERA_DE_AMBITO,
                "ambito": "ajeno",
                "herramientas_usadas": [],
            })
        inicio_conversacion = time.monotonic()
        respuesta, usadas = proveedor.conversar(
            instrucciones_sistema(TEXTO_AYUDA), historial, mensaje,
            _ejecutor_herramientas(contexto),
        )
        ms_conversacion = round((time.monotonic() - inicio_conversacion) * 1000)
        if respuesta == RESPUESTA_FUERA_DE_AMBITO:
            clasificacion_conversacion = "rechazo_inesperado"
        return jsonify({
            "respuesta": respuesta,
            "ambito": "sistema",
            "herramientas_usadas": [nombre for nombre in usadas if nombre in HERRAMIENTAS],
        })
    except AsistenteNoConfigurado:
        codigo_http = 503
        via_clasificacion = "error_proveedor"
        return jsonify({
            "error": "asistente_no_configurado",
            "mensaje": "El asistente no esta configurado.",
        }), 503
    except ProveedorOcupado:
        codigo_http = 503
        if not clasificacion_completada:
            via_clasificacion = "error_proveedor"
        return jsonify({
            "error": "asistente_ocupado",
            "mensaje": MENSAJE_ASISTENTE_OCUPADO,
        }), 503
    except ClasificacionInvalida:
        codigo_http = 503
        via_clasificacion = "invalida"
        return jsonify({
            "error": "asistente_ocupado",
            "mensaje": MENSAJE_ASISTENTE_OCUPADO,
        }), 503
    finally:
        if inicio_conversacion is not None and ms_conversacion == 0:
            ms_conversacion = round((time.monotonic() - inicio_conversacion) * 1000)
        current_app.logger.info(
            "asistente via_clasificacion=%s ms_conversacion=%d herramientas=%s "
            "codigo_http=%d fallback=%d clasificacion_conversacion=%s",
            via_clasificacion, ms_conversacion, ",".join(usadas), codigo_http,
            int(getattr(locals().get("proveedor", None), "fallback_usado", False)),
            clasificacion_conversacion,
        )
