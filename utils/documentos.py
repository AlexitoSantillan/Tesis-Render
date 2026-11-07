"""Normalización y validación de documentos de clientes."""

import re


_SOLO_DIGITOS = re.compile(r"^\d+$")


def normalizar_documento(valor) -> str:
    """Quita espacios y guiones y devuelve solo dígitos."""
    if not isinstance(valor, str):
        return ""
    return re.sub(r"[\s-]+", "", valor)


def validar_dni(valor) -> bool:
    """Valida un DNI peruano de exactamente ocho dígitos."""
    documento = normalizar_documento(valor)
    return len(documento) == 8 and bool(_SOLO_DIGITOS.fullmatch(documento))


def validar_ruc(valor) -> bool:
    """Valida un RUC de 11 dígitos con el algoritmo módulo 11 indicado."""
    documento = normalizar_documento(valor)
    if len(documento) != 11 or not _SOLO_DIGITOS.fullmatch(documento):
        return False

    pesos = (5, 4, 3, 2, 7, 6, 5, 4, 3, 2)
    suma = sum(int(digito) * peso for digito, peso in zip(documento[:10], pesos))
    resto = 11 - (suma % 11)
    digito_verificador = 0 if resto == 10 else 1 if resto == 11 else resto
    return digito_verificador == int(documento[-1])
