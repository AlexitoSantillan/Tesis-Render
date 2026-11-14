"""Helpers de privacidad para datos personales expuestos por la API."""


def enmascarar_dni(dni):
    """Conserva únicamente los tres últimos caracteres del DNI."""
    if dni is None:
        return None
    texto = str(dni).strip()
    if not texto:
        return None
    if len(texto) <= 3:
        return "*" * len(texto)
    return "*" * (len(texto) - 3) + texto[-3:]
