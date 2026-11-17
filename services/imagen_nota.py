"""Preparacion segura de imagenes de notas de pedido.

Este modulo no guarda archivos ni conoce rutas HTTP. Recibe bytes y devuelve
una copia JPEG sin metadatos, lista para enviarse al proveedor de vision.
"""

from dataclasses import dataclass
import io
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError


MAX_ENTRADA_BYTES = 5 * 1024 * 1024
MAX_PIXELES = 40_000_000
MAX_LADO = 1568
MIN_LADO_CORTO = 300
CALIDAD_JPEG = 85


class ImagenInvalida(ValueError):
    """Error de validacion sin datos de la imagen en el mensaje."""

    def __init__(self, codigo, mensaje):
        self.codigo = codigo
        super().__init__(mensaje)


@dataclass(frozen=True)
class ImagenNotaPreparada:
    """Resultado inmutable de la preparacion de una nota."""

    bytes_jpeg: bytes
    media_type: str
    ancho: int
    alto: int
    tamano_bytes: int


def detectar_formato_real(datos):
    """Reconoce solo los formatos permitidos por sus bytes magicos."""
    if datos.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if datos.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if datos.startswith(b"RIFF") and len(datos) >= 12 and datos[8:12] == b"WEBP":
        return "webp"
    return None


def _imagen_rgb_sin_transparencia(imagen):
    """Convierte cualquier modo a RGB sobre fondo blanco cuando corresponde."""
    if "A" in imagen.getbands() or imagen.mode in {"P", "LA"}:
        rgba = imagen.convert("RGBA")
        fondo = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(fondo, rgba).convert("RGB")
    return imagen.convert("RGB")


def _abrir_imagen(datos, formato):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            imagen = Image.open(io.BytesIO(datos))
            if imagen.format not in {"JPEG", "PNG", "WEBP"}:
                raise ImagenInvalida("formato_no_soportado", "El formato de la imagen no esta permitido")
            if imagen.size[0] * imagen.size[1] > MAX_PIXELES:
                raise ImagenInvalida("dimensiones_excesivas", "La imagen tiene demasiados pixeles")
            imagen.load()
            return imagen
    except ImagenInvalida:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ImagenInvalida("dimensiones_excesivas", "La imagen tiene demasiados pixeles") from None
    except (UnidentifiedImageError, OSError, ValueError):
        raise ImagenInvalida("ilegible", "No se pudo leer la imagen") from None


def preparar_imagen_nota(datos):
    """Valida, orienta, limpia y comprime una imagen de nota a JPEG."""
    if not datos:
        raise ImagenInvalida("vacia", "La imagen esta vacia")
    if not isinstance(datos, (bytes, bytearray, memoryview)):
        raise ImagenInvalida("ilegible", "No se pudo leer la imagen")
    datos = bytes(datos)
    if len(datos) > MAX_ENTRADA_BYTES:
        raise ImagenInvalida("demasiado_grande", "La imagen puede pesar como maximo 5 MB")

    formato = detectar_formato_real(datos)
    if formato is None:
        raise ImagenInvalida("formato_no_soportado", "La imagen debe ser JPEG, PNG o WEBP")

    imagen = _abrir_imagen(datos, formato)
    try:
        imagen = ImageOps.exif_transpose(imagen)
        ancho, alto = imagen.size
        if min(ancho, alto) < MIN_LADO_CORTO:
            raise ImagenInvalida(
                "muy_pequena",
                "La imagen es demasiado pequena para leer el texto",
            )
        imagen = _imagen_rgb_sin_transparencia(imagen)
        lado_largo = max(imagen.size)
        if lado_largo > MAX_LADO:
            escala = MAX_LADO / lado_largo
            nuevo_tamano = (
                max(1, round(imagen.width * escala)),
                max(1, round(imagen.height * escala)),
            )
            imagen = imagen.resize(nuevo_tamano, Image.Resampling.LANCZOS)

        salida = io.BytesIO()
        imagen.save(
            salida,
            format="JPEG",
            quality=CALIDAD_JPEG,
            optimize=True,
            progressive=True,
            exif=b"",
        )
        bytes_jpeg = salida.getvalue()
    except ImagenInvalida:
        raise
    except (OSError, ValueError, MemoryError):
        raise ImagenInvalida("ilegible", "No se pudo preparar la imagen") from None

    return ImagenNotaPreparada(
        bytes_jpeg=bytes_jpeg,
        media_type="image/jpeg",
        ancho=imagen.width,
        alto=imagen.height,
        tamano_bytes=len(bytes_jpeg),
    )
