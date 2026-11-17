"""Pruebas locales de Claude; no hacen llamadas de red ni usan la BD."""

import json
import logging
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from services.llm_proveedor import (
    AsistenteNoConfigurado,
    ProveedorClaude,
    ProveedorOcupado,
    RESPUESTA_SIN_INFORMACION,
    crear_proveedor,
)


class ErrorHttp(Exception):
    def __init__(self, codigo, retry_after=None):
        super().__init__("error simulado")
        self.status_code = codigo
        self.response = SimpleNamespace(headers={})
        if retry_after is not None:
            self.response.headers["retry-after"] = str(retry_after)


class Bloque:
    def __init__(self, tipo, **valores):
        self.type = tipo
        for nombre, valor in valores.items():
            setattr(self, nombre, valor)

    def model_dump(self, exclude_none=True):
        del exclude_none
        return {
            nombre: valor for nombre, valor in self.__dict__.items()
            if valor is not None
        }


class Respuesta:
    def __init__(self, bloques, stop_reason="end_turn"):
        self.content = bloques
        self.stop_reason = stop_reason


class MensajesFalsos:
    def __init__(self, respuestas):
        self.respuestas = list(respuestas)
        self.llamadas = []

    def create(self, **kwargs):
        self.llamadas.append(kwargs)
        siguiente = self.respuestas.pop(0)
        if isinstance(siguiente, Exception):
            raise siguiente
        return siguiente


class ClienteFalso:
    def __init__(self, respuestas):
        self.messages = MensajesFalsos(respuestas)


def bloque_tool(tool_id="tool-1", nombre="ventas_por_vendedor", entrada=None):
    return Bloque(
        "tool_use", id=tool_id, name=nombre, input=entrada or {"periodo": "mes"}
    )


class ProveedorClaudeTest(unittest.TestCase):
    def setUp(self):
        self._entorno_original = os.environ.copy()
        os.environ.update({
            "LLM_PROVIDER": "claude",
            "ANTHROPIC_API_KEY": "clave-falsa-no-debe-aparecer",
            "ANTHROPIC_MODEL": "modelo-principal-falso",
            "ANTHROPIC_MODEL_FALLBACK": "modelo-respaldo-falso",
        })

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._entorno_original)

    def _proveedor(self, respuestas):
        return ProveedorClaude(cliente=ClienteFalso(respuestas))

    def test_fabrica_selecciona_solo_claude(self):
        cliente_falso = SimpleNamespace(Anthropic=lambda **_: object())
        with patch.dict("sys.modules", {"anthropic": cliente_falso}):
            self.assertIsInstance(crear_proveedor(), ProveedorClaude)
        os.environ.update({
            "LLM_PROVIDER": "ge" + "mini",
        })
        with self.assertRaises(AsistenteNoConfigurado):
            crear_proveedor()

    def test_faltan_datos_y_proveedor_invalido_sin_exponer_clave(self):
        os.environ.pop("ANTHROPIC_API_KEY")
        with self.assertRaises(AsistenteNoConfigurado) as contexto:
            crear_proveedor()
        self.assertNotIn("clave-falsa", str(contexto.exception))

        os.environ["ANTHROPIC_API_KEY"] = "clave-falsa-no-debe-aparecer"
        os.environ.pop("ANTHROPIC_MODEL")
        with self.assertRaises(AsistenteNoConfigurado) as contexto:
            crear_proveedor()
        self.assertNotIn("clave-falsa", str(contexto.exception))

        os.environ["LLM_PROVIDER"] = "desconocido"
        with self.assertRaises(AsistenteNoConfigurado) as contexto:
            crear_proveedor()
        self.assertNotIn("clave-falsa", str(contexto.exception))

    def test_clasificar_valida_solo_la_herramienta_forzada(self):
        for esperado in ("sistema", "ajeno"):
            respuesta = Respuesta([bloque_tool(entrada={"ambito": esperado})])
            proveedor = self._proveedor([respuesta])
            self.assertEqual(proveedor.clasificar("prompt confidencial", "reglas"), esperado)
            llamada = proveedor._cliente.messages.llamadas[0]
            self.assertTrue(llamada["system"].startswith("reglas\n\n"))
            self.assertEqual(llamada["messages"], [{"role": "user", "content": "prompt confidencial"}])
            self.assertEqual(llamada["tool_choice"], {"type": "auto"})
            self.assertNotIn(llamada["tool_choice"].get("type"), {"tool", "any"})
            self.assertTrue(llamada["tools"][0]["strict"])
            self.assertFalse(llamada["tools"][0]["input_schema"]["additionalProperties"])
            self.assertEqual(llamada["max_tokens"], 512)
            self.assertEqual(llamada["output_config"], {"effort": "low"})

        self.assertIsNone(self._proveedor([
            Respuesta([bloque_tool(entrada={"ambito": "otro"})])
        ]).clasificar("x", "reglas"))
        self.assertIsNone(self._proveedor([
            Respuesta([Bloque("text", text="sistema")])
        ]).clasificar("x", "reglas"))

    def test_conversacion_sin_herramientas(self):
        proveedor = self._proveedor([Respuesta([Bloque("text", text="Respuesta breve")])])
        resultado = proveedor.conversar("sistema", [], "hola", lambda *_: None)
        self.assertEqual(resultado, ("Respuesta breve", []))
        nombres = [
            herramienta["name"]
            for herramienta in proveedor._cliente.messages.llamadas[0]["tools"]
        ]
        self.assertEqual(len(nombres), 10)
        self.assertIn("ventas_por_vendedor", nombres)
        self.assertIn("repartidores_y_entregas", nombres)
        self.assertNotIn("tool_choice", proveedor._cliente.messages.llamadas[0])

    def test_conserva_mensaje_completo_y_tool_result(self):
        respuestas = [
            Respuesta([
                Bloque("text", text="Voy a consultar."),
                bloque_tool("abc", entrada={"periodo": "mes"}),
            ], stop_reason="tool_use"),
            Respuesta([Bloque("text", text="Resultado listo")]),
        ]
        proveedor = self._proveedor(respuestas)

        resultado = proveedor.conversar(
            "instrucciones", [{"rol": "usuario", "texto": "anterior"}],
            "consulta", lambda nombre, argumentos: {"nombre": nombre, "args": argumentos},
        )

        self.assertEqual(resultado, ("Resultado listo", ["ventas_por_vendedor"]))
        segunda = proveedor._cliente.messages.llamadas[1]["messages"]
        self.assertEqual(segunda[-2]["role"], "assistant")
        self.assertEqual([bloque["type"] for bloque in segunda[-2]["content"]], ["text", "tool_use"])
        self.assertEqual(segunda[-2]["content"][1]["id"], "abc")
        self.assertEqual(segunda[-1]["role"], "user")
        resultado_tool = segunda[-1]["content"][0]
        self.assertEqual(resultado_tool["tool_use_id"], "abc")
        self.assertFalse(resultado_tool["is_error"])
        self.assertEqual(json.loads(resultado_tool["content"])["nombre"], "ventas_por_vendedor")

    def test_varias_herramientas_en_una_ronda_y_error_controlado(self):
        respuestas = [
            Respuesta([
                bloque_tool("a", "stock_de_producto", {"texto": "A"}),
                bloque_tool("b", "resumen_general", {"periodo": "mes"}),
            ], stop_reason="tool_use"),
            Respuesta([Bloque("text", text="Terminado")]),
        ]
        proveedor = self._proveedor(respuestas)

        def ejecutor(nombre, argumentos):
            del argumentos
            if nombre == "stock_de_producto":
                raise RuntimeError("detalle sensible que no debe viajar")
            return {"ok": True}

        texto, usadas = proveedor.conversar("i", [], "q", ejecutor)
        self.assertEqual((texto, usadas), ("Terminado", ["stock_de_producto", "resumen_general"]))
        resultados = proveedor._cliente.messages.llamadas[1]["messages"][-1]["content"]
        self.assertTrue(resultados[0]["is_error"])
        self.assertNotIn("detalle sensible", resultados[0]["content"])
        self.assertFalse(resultados[1]["is_error"])

    def test_limite_de_herramientas_y_cinco_rondas(self):
        respuestas = [
            Respuesta([bloque_tool(str(i))], stop_reason="tool_use")
            for i in range(5)
        ]
        proveedor = self._proveedor(respuestas)
        with self.assertRaises(ProveedorOcupado) as contexto:
            proveedor.conversar("i", [], "q", lambda *_: {})
        self.assertEqual(contexto.exception.codigo, "asistente_ocupado")
        self.assertEqual(len(proveedor._cliente.messages.llamadas), 5)

    def test_max_tokens_no_devuelve_respuesta_parcial(self):
        proveedor = self._proveedor([Respuesta([Bloque("text", text="incompleto")], "max_tokens")])
        self.assertEqual(
            proveedor.conversar("i", [], "q", lambda *_: None),
            (RESPUESTA_SIN_INFORMACION, []),
        )

    def test_429_reintenta_una_vez_sin_fallback(self):
        proveedor = self._proveedor([ErrorHttp(429, 0), ErrorHttp(429, 0)])
        with patch("services.llm_proveedor.time.sleep"):
            with self.assertRaises(ProveedorOcupado) as contexto:
                proveedor.clasificar("q", "i")
        self.assertEqual(contexto.exception.codigo, 429)
        self.assertEqual(len(proveedor._cliente.messages.llamadas), 2)
        self.assertFalse(proveedor.fallback_usado)
        self.assertTrue(all(llamada["model"] == "modelo-principal-falso"
                            for llamada in proveedor._cliente.messages.llamadas))

    def test_5xx_reintenta_y_usa_fallback(self):
        for codigo in (500, 502, 503, 504, 529):
            proveedor = self._proveedor([
                ErrorHttp(codigo), ErrorHttp(codigo), ErrorHttp(codigo),
                Respuesta([Bloque("tool_use", input={"ambito": "sistema"})]),
            ])
            with patch("services.llm_proveedor.time.sleep"):
                self.assertEqual(proveedor.clasificar("q", "i"), "sistema")
            self.assertTrue(proveedor.fallback_usado)
            self.assertEqual(
                [llamada["model"] for llamada in proveedor._cliente.messages.llamadas],
                ["modelo-principal-falso"] * 3 + ["modelo-respaldo-falso"],
            )

    def test_timeout_y_errores_no_transitorios(self):
        proveedor = self._proveedor([
            TimeoutError(), TimeoutError(), TimeoutError(),
            Respuesta([Bloque("text", text="ok")]),
        ])
        with patch("services.llm_proveedor.time.sleep"):
            respuesta = proveedor._generar(
                {"system": "i", "messages": [{"role": "user", "content": "q"}],
                 "max_tokens": 1}, 10_000,
            )
        self.assertEqual(respuesta.content[0].text, "ok")
        self.assertTrue(proveedor.fallback_usado)

        for codigo in (400, 401, 403, 404):
            proveedor = self._proveedor([ErrorHttp(codigo)])
            with self.assertRaises(ProveedorOcupado) as contexto:
                proveedor._generar(
                    {"system": "i", "messages": [{"role": "user", "content": "q"}],
                     "max_tokens": 1}, 10_000,
                )
            self.assertEqual(contexto.exception.codigo, codigo)
            self.assertFalse(proveedor.fallback_usado)
            self.assertEqual(len(proveedor._cliente.messages.llamadas), 1)

    def test_logs_no_contienen_clave_ni_prompt(self):
        proveedor = self._proveedor([Respuesta([bloque_tool(entrada={"ambito": "sistema"})])])
        with self.assertLogs("services.llm_proveedor", level=logging.INFO) as registros:
            proveedor.clasificar("PROMPT_SUPER_SECRETO", "INSTRUCCIONES_SUPER_SECRETAS")
        texto_logs = "\n".join(registros.output)
        self.assertNotIn("clave-falsa-no-debe-aparecer", texto_logs)
        self.assertNotIn("PROMPT_SUPER_SECRETO", texto_logs)
        self.assertNotIn("INSTRUCCIONES_SUPER_SECRETAS", texto_logs)


if __name__ == "__main__":
    unittest.main()
