"""Traducción centralizada de excepciones de funciones SQL a HTTP."""

import re


def mensaje_postgresql(error):
    """Obtiene solo el mensaje principal de PostgreSQL."""
    return str(error).splitlines()[0].removeprefix("ERROR: ").strip()


def estado_error_sql(error):
    """Devuelve (mensaje, código HTTP) según las reglas del API."""
    mensaje = mensaje_postgresql(error)
    bajo = mensaje.lower()

    if "no existe" in bajo:
        return mensaje, 404
    if any(
        texto in bajo
        for texto in (
            "solo el vendedor dueño",
            "solo gerente o admin",
            "no tienes permisos",
            "ya no está asignado",
            "no está activo",
            "no es un vendedor",
        )
    ):
        return mensaje, 403
    if any(
        texto in bajo
        for texto in (
            "condición de pago debe",
            "monto del cobro debe",
            "método de cobro no es válido",
            "comprobante es obligatorio",
            "estado de verificación debe",
            "observación es obligatoria",
            "motivo de al menos",
        )
    ):
        return mensaje, 400
    if any(
        texto in bajo
        for texto in (
            "ya tiene esa condición",
            "ya tiene pagos o cuenta",
            "solo puede cambiar",
            "no puede cambiar",
            "no está pendiente",
            "supera el saldo",
            "superar el total",
            "debe tener una entrega pendiente",
        )
    ):
        return mensaje, 409
    return "Error interno del servidor", 500
