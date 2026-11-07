"""Conversión de stock en unidad base a presentaciones comerciales."""


NOMBRES_FEMENINOS = {"caja", "tira", "bolsa", "botella", "malla", "unidad"}
PLURALES_IRREGULARES = {"Unidad": "Unidades"}


def obtener_nombre_plural(presentacion: dict) -> str:
    """Devuelve el plural comercial sin depender de una columna opcional."""
    nombre = presentacion["nombre"]
    return (
        presentacion.get("nombre_plural")
        or PLURALES_IRREGULARES.get(nombre)
        or f"{nombre}s"
    )


def texto_cantidad(cantidad: int, presentacion: dict) -> str:
    """Forma una cantidad comercial en minúsculas para textos de stock."""
    nombre = presentacion["nombre"] if cantidad == 1 else obtener_nombre_plural(presentacion)
    return f"{cantidad} {nombre.lower()}"


def crear_desglose(cantidad: int, presentacion: dict) -> dict:
    """Normaliza una parte del stock para devolverla mediante JSON."""
    return {
        "presentacion_id": presentacion["presentacion_id"],
        "nombre": presentacion["nombre"],
        "nombre_plural": obtener_nombre_plural(presentacion),
        "cantidad": cantidad,
    }


def calcular_stock_comercial(total_base: int, presentaciones: list[dict]) -> dict:
    """Descompone stock por venta y deja el control interno por separado.

    Las presentaciones armadas no representan empaque recibido y, por eso,
    no participan del desglose físico del stock.
    """
    total = max(0, int(total_base or 0))
    cadena = [
        presentacion
        for presentacion in presentaciones
        if presentacion.get("activo", True) and not presentacion.get("es_armada", False)
    ]
    vendibles = sorted(
        [presentacion for presentacion in cadena if presentacion.get("vendible")],
        key=lambda presentacion: int(presentacion["equivalencia"]),
        reverse=True,
    )
    internas = sorted(
        [presentacion for presentacion in cadena if not presentacion.get("vendible")],
        key=lambda presentacion: int(presentacion["equivalencia"]),
        reverse=True,
    )

    restante = total
    desglose = []
    for presentacion in vendibles:
        equivalencia = int(presentacion["equivalencia"])
        cantidad, restante = divmod(restante, equivalencia)
        if cantidad:
            desglose.append(crear_desglose(cantidad, presentacion))

    sobrante_desglose = []
    for presentacion in internas:
        equivalencia = int(presentacion["equivalencia"])
        cantidad, restante = divmod(restante, equivalencia)
        if cantidad:
            sobrante_desglose.append(crear_desglose(cantidad, presentacion))

    if restante:
        base = min(cadena, key=lambda presentacion: int(presentacion["equivalencia"]), default=None)
        if base is not None:
            sobrante_desglose.append(crear_desglose(restante, base))

    caja = next((presentacion for presentacion in cadena if presentacion.get("codigo") == "CJA"), None)
    if total == 0 and caja is not None:
        texto = texto_cantidad(0, caja)
    elif desglose:
        texto = " + ".join(
            texto_cantidad(parte["cantidad"], {
                "nombre": parte["nombre"], "nombre_plural": parte["nombre_plural"],
            })
            for parte in desglose
        )
    elif caja is not None:
        texto = texto_cantidad(0, caja)
    else:
        texto = "0"

    if sobrante_desglose:
        partes_sobrantes = []
        for parte in sobrante_desglose:
            nombre = parte["nombre"] if parte["cantidad"] == 1 else parte["nombre_plural"]
            adjetivo = "sueltas" if parte["nombre"].lower() in NOMBRES_FEMENINOS else "sueltos"
            partes_sobrantes.append(f"{parte['cantidad']} {nombre.lower()} {adjetivo}")
        sobrante_interno = {
            "texto": " + ".join(partes_sobrantes),
            "desglose": sobrante_desglose,
        }
    else:
        sobrante_interno = None

    return {
        "texto": texto,
        "desglose": desglose,
        "sobrante_interno": sobrante_interno,
    }


def obtener_precios_venta(presentaciones: list[dict]) -> list[dict]:
    """Ordena precios comerciales con Caja primero para los consumidores."""
    vendibles = [
        presentacion for presentacion in presentaciones
        if presentacion.get("activo", True) and presentacion.get("vendible")
    ]
    vendibles.sort(
        key=lambda presentacion: (
            0 if presentacion.get("codigo") == "CJA" else 1,
            -int(presentacion["equivalencia"]),
            presentacion["nombre"],
        )
    )
    return [
        {
            "presentacion_id": presentacion["presentacion_id"],
            "codigo": presentacion["codigo"],
            "nombre": presentacion["nombre"],
            "nombre_plural": obtener_nombre_plural(presentacion),
            "precio": presentacion.get("precio"),
            "precio_menor": presentacion.get("precio"),
            "precio_mayor": presentacion.get("precio_mayor"),
        }
        for presentacion in vendibles
    ]
