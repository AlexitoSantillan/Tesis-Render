"""Ubicación de archivos privados y resolución de referencias guardadas."""

import os
from pathlib import Path


def directorio_uploads():
    raiz_proyecto = Path(__file__).resolve().parents[1]
    configurado = os.getenv("UPLOADS_DIR")
    ruta = raiz_proyecto / Path(configurado) if configurado else raiz_proyecto / "uploads"
    return ruta.resolve()


def resolver_upload(ruta_guardada, subcarpeta, raiz=None):
    """Traduce uploads/<subcarpeta>/... a la ruta física configurada."""
    partes = Path(ruta_guardada).parts
    if len(partes) < 3 or partes[:2] != ("uploads", subcarpeta) or ".." in partes:
        raise ValueError("La ruta del archivo no es segura")
    base = Path(raiz).resolve() if raiz else directorio_uploads()
    carpeta = (base / subcarpeta).resolve()
    destino = base.joinpath(*partes[1:]).resolve()
    if base not in carpeta.parents or carpeta not in destino.parents:
        raise ValueError("La ruta del archivo no es segura")
    return destino
