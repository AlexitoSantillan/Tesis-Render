"""Adaptadores de proveedor LLM para el asistente de Albeyro."""

import json
import logging
import os
import time
from abc import ABC, abstractmethod


RESPUESTA_SIN_INFORMACION = "No tengo esa información en el sistema todavía."
MARCADOR_SIN_HERRAMIENTA = "[[SIN_HERRAMIENTA_APLICABLE]]"


class ErrorProveedor(Exception):
    """Error base del proveedor sin detalles sensibles."""


class AsistenteNoConfigurado(ErrorProveedor):
    """Faltan valores de configuracion requeridos."""


class ProveedorOcupado(ErrorProveedor):
    """El proveedor no pudo atender la solicitud despues del reintento."""

    def __init__(self, codigo=None):
        super().__init__("asistente_ocupado")
        self.codigo = codigo


class ProveedorLLM(ABC):
    """Contrato pequeno para desacoplar la ruta de un proveedor concreto."""

    @abstractmethod
    def clasificar(self, mensaje, instrucciones):
        """Devuelve sistema o ajeno."""

    @abstractmethod
    def conversar(self, instrucciones, historial, mensaje, ejecutar_herramienta):
        """Devuelve una tupla de respuesta y nombres de herramientas usadas."""


class ProveedorGemini(ProveedorLLM):
    """Implementacion Gemini con function calling manual y limite externo."""

    def __init__(self):
        proveedor = os.getenv("LLM_PROVIDER")
        api_key = os.getenv("GEMINI_API_KEY")
        modelo = os.getenv("GEMINI_MODEL")
        if proveedor != "gemini" or not api_key or not modelo:
            raise AsistenteNoConfigurado("asistente_no_configurado")
        try:
            from google import genai
            from google.genai import types
        except ImportError as error:
            raise AsistenteNoConfigurado("asistente_no_configurado") from error
        self._genai = genai
        self._types = types
        self._api_key = api_key
        self._modelo_actual = modelo
        self._modelo_fallback = os.getenv("GEMINI_MODEL_FALLBACK") or None
        self._inicio_presupuesto = None
        self.fallback_usado = False

    def _iniciar_presupuesto(self):
        if self._inicio_presupuesto is None:
            self._inicio_presupuesto = time.monotonic()

    def _restante_ms(self):
        self._iniciar_presupuesto()
        return max(0, 45_000 - round((time.monotonic() - self._inicio_presupuesto) * 1000))

    def _log_llamada(self, duracion_ms, codigo, fallback):
        logging.getLogger(__name__).info(
            "gemini_llamada_ms=%d codigo=%d fallback=%d",
            duracion_ms, codigo or 0, int(fallback),
        )

    def _codigo_http(self, error):
        codigo = getattr(error, "status_code", None) or getattr(error, "code", None)
        try:
            return int(codigo) if codigo is not None else None
        except (TypeError, ValueError):
            return None

    def _espera_reintento(self, error):
        respuesta = getattr(error, "response", None)
        encabezados = getattr(respuesta, "headers", {}) if respuesta is not None else {}
        valor = encabezados.get("retry-after") if encabezados else None
        try:
            return min(15, max(0, float(valor)))
        except (TypeError, ValueError):
            return 5

    def _es_transitorio(self, error):
        codigo = self._codigo_http(error)
        return codigo in {429, 500, 503, 504} or isinstance(error, (OSError, TimeoutError))

    def _espera_entre_intentos(self, codigo, intento):
        if codigo == 429:
            return self._espera_reintento_actual
        if codigo in {500, 503, 504}:
            return (1, 2)[intento]
        return 0.5

    def _llamar_modelo(self, modelo, contenidos, config, timeout_ms, reintentos, fallback):
        ultimo_codigo = None
        for intento in range(reintentos + 1):
            restante_ms = self._restante_ms()
            if restante_ms <= 0:
                raise ProveedorOcupado(ultimo_codigo)
            cliente = self._genai.Client(
                api_key=self._api_key,
                http_options=self._types.HttpOptions(timeout=min(timeout_ms, restante_ms)),
            )
            inicio_llamada = time.monotonic()
            try:
                respuesta = cliente.models.generate_content(
                    model=modelo, contents=contenidos, config=config
                )
                self._log_llamada(
                    round((time.monotonic() - inicio_llamada) * 1000), 0, fallback
                )
                return respuesta
            except Exception as error:
                codigo = self._codigo_http(error)
                ultimo_codigo = codigo
                self._log_llamada(
                    round((time.monotonic() - inicio_llamada) * 1000), codigo, fallback
                )
                if not self._es_transitorio(error):
                    raise ProveedorOcupado(codigo) from error
                max_reintentos = 1 if codigo == 429 or codigo is None else reintentos
                if intento < max_reintentos:
                    self._espera_reintento_actual = self._espera_reintento(error)
                    espera = self._espera_entre_intentos(codigo, intento)
                    if self._restante_ms() <= round(espera * 1000):
                        raise ProveedorOcupado(codigo) from error
                    time.sleep(espera)
                    continue
                raise ProveedorOcupado(codigo) from error
        raise ProveedorOcupado(ultimo_codigo)

    def _generar(self, contenidos, config, timeout_ms):
        try:
            return self._llamar_modelo(
                self._modelo_actual, contenidos, config, timeout_ms, 2, self.fallback_usado
            )
        except ProveedorOcupado as error:
            if (
                error.codigo in {500, 503, 504}
                and self._modelo_fallback
                and not self.fallback_usado
                and self._restante_ms() > 0
            ):
                respuesta = self._llamar_modelo(
                    self._modelo_fallback, contenidos, config, timeout_ms, 0, True
                )
                self._modelo_actual = self._modelo_fallback
                self.fallback_usado = True
                return respuesta
            raise

    def clasificar(self, mensaje, instrucciones):
        inicio = time.monotonic()
        config = self._types.GenerateContentConfig(
            temperature=0,
            max_output_tokens=64,
            thinking_config=self._types.ThinkingConfig(thinking_level="minimal"),
            response_mime_type="application/json",
            response_schema={
                "type": "object",
                "properties": {"ambito": {"type": "string", "enum": ["sistema", "ajeno"]}},
                "required": ["ambito"],
            },
        )
        try:
            respuesta = self._generar(
                instrucciones + "\nMensaje del usuario:\n" + mensaje,
                config, 10_000,
            )
        finally:
            logging.getLogger(__name__).info(
                "gemini_clasificador_ms=%d total_ms=%d fallback=%d",
                round((time.monotonic() - inicio) * 1000),
                45_000 - self._restante_ms(), int(self.fallback_usado),
            )
        try:
            datos = json.loads(respuesta.text or "")
        except (TypeError, json.JSONDecodeError):
            return None
        return datos.get("ambito") if isinstance(datos, dict) else None

    def _declaraciones_herramientas(self):
        tipos = self._types
        periodo = {
            "type": "string",
            "enum": ["hoy", "semana", "mes", "mes_anterior"],
            "description": "Periodo comercial solicitado.",
        }
        return tipos.Tool(function_declarations=[
            tipos.FunctionDeclaration(
                name="ventas_por_vendedor",
                description="Consulta ventas por vendedor.",
                parameters_json_schema={"type": "object", "properties": {
                    "periodo": periodo, "vendedor_texto": {"type": "string"},
                }, "required": ["periodo"]},
            ),
            tipos.FunctionDeclaration(
                name="ventas_por_cliente",
                description="Consulta ventas por cliente.",
                parameters_json_schema={"type": "object", "properties": {
                    "periodo": periodo, "texto": {"type": "string"},
                }, "required": ["periodo"]},
            ),
            tipos.FunctionDeclaration(
                name="estado_de_pedido",
                description="Consulta estado, detalle y lotes de un pedido.",
                parameters_json_schema={"type": "object", "properties": {
                    "pedido_id": {"type": "integer", "minimum": 1},
                }, "required": ["pedido_id"]},
            ),
            tipos.FunctionDeclaration(
                name="stock_de_producto",
                description="Consulta stock comercial por nombre o codigo de producto.",
                parameters_json_schema={"type": "object", "properties": {
                    "texto": {"type": "string"},
                }},
            ),
            tipos.FunctionDeclaration(
                name="clientes_de_vendedor",
                description="Consulta clientes asignados a un vendedor.",
                parameters_json_schema={"type": "object", "properties": {
                    "vendedor_texto": {"type": "string"},
                }},
            ),
            tipos.FunctionDeclaration(
                name="resumen_general",
                description="Consulta el resumen general de vendedores, clientes, pedidos, ventas y productos.",
                parameters_json_schema={"type": "object", "properties": {
                    "periodo": periodo,
                }, "required": ["periodo"]},
            ),
            tipos.FunctionDeclaration(
                name="equipo_de_trabajo",
                description="Consulta nombres, roles, estado activo y fecha de alta del equipo.",
                parameters_json_schema={"type": "object", "properties": {
                    "rol": {"type": "string"}, "texto": {"type": "string"},
                }},
            ),
            tipos.FunctionDeclaration(
                name="ficha_cliente",
                description="Consulta ficha comercial, asignacion y ventas de un cliente.",
                parameters_json_schema={"type": "object", "properties": {
                    "texto": {"type": "string"},
                    "cliente_id": {"type": "integer", "minimum": 1},
                }},
            ),
            tipos.FunctionDeclaration(
                name="proveedores_con_ingresos",
                description="Lista proveedores que aparecen en ingresos de mercaderia.",
                parameters_json_schema={"type": "object", "properties": {
                    "texto": {"type": "string"},
                }},
            ),
            tipos.FunctionDeclaration(
                name="repartidores_y_entregas",
                description="Consulta repartidores activos y cantidades de entregas por estado.",
                parameters_json_schema={"type": "object", "properties": {
                    "texto": {"type": "string"},
                }},
            ),
        ])

    def conversar(self, instrucciones, historial, mensaje, ejecutar_herramienta):
        contenidos = [
            self._types.Content(
                role="model" if item["rol"] == "asistente" else "user",
                parts=[self._types.Part.from_text(text=item["texto"])],
            )
            for item in historial
        ]
        contenidos.append(self._types.Content(
            role="user", parts=[self._types.Part.from_text(text=mensaje)]
        ))
        config = self._types.GenerateContentConfig(
            system_instruction=instrucciones,
            tools=[self._declaraciones_herramientas()],
            automatic_function_calling=self._types.AutomaticFunctionCallingConfig(disable=True),
            thinking_config=self._types.ThinkingConfig(thinking_level="minimal"),
            temperature=0,
        )
        usadas = []
        for _ in range(5):
            respuesta = self._generar(contenidos, config, 20_000)
            llamadas = list(respuesta.function_calls or [])
            if not llamadas:
                texto = (respuesta.text or "").strip()
                if not texto or texto == MARCADOR_SIN_HERRAMIENTA:
                    return RESPUESTA_SIN_INFORMACION, usadas
                return texto, usadas
            if len(usadas) + len(llamadas) > 4:
                raise ProveedorOcupado("asistente_ocupado")
            contenido_modelo = respuesta.candidates[0].content
            partes_respuesta = []
            for llamada in llamadas:
                nombre = llamada.name
                argumentos = dict(llamada.args or {})
                resultado = ejecutar_herramienta(nombre, argumentos)
                usadas.append(nombre)
                partes_respuesta.append(self._types.Part.from_function_response(
                    name=nombre, response={"resultado": resultado}
                ))
            contenidos.extend([
                contenido_modelo,
                self._types.Content(role="tool", parts=partes_respuesta),
            ])
        return RESPUESTA_SIN_INFORMACION, usadas


def crear_proveedor():
    """Crea el proveedor configurado sin exponer configuracion sensible."""
    return ProveedorGemini()
