"""Utilidades para contrasenas y tokens de autenticacion."""

from datetime import datetime, timedelta, timezone

import jwt
from flask_bcrypt import Bcrypt

from config import Config


bcrypt = Bcrypt()


def hash_password(password: str) -> str:
    """Genera un hash bcrypt para una contrasena."""
    return bcrypt.generate_password_hash(password).decode("utf-8")


def verificar_password(password: str, password_hash: str) -> bool:
    """Verifica una contrasena frente a su hash bcrypt."""
    try:
        return bcrypt.check_password_hash(password_hash, password)
    except (TypeError, ValueError):
        # Un hash malformado nunca debe autenticar a un usuario.
        return False


def generar_token(usuario_id: int, rol: str) -> str:
    """Genera un JWT con una vigencia de doce horas."""
    fecha_expiracion = datetime.now(timezone.utc) + timedelta(hours=12)
    payload = {
        "usuario_id": usuario_id,
        "rol": rol,
        "exp": fecha_expiracion,
    }
    return jwt.encode(payload, Config.SECRET_KEY, algorithm="HS256")


def verificar_token(token: str) -> dict | None:
    """Devuelve el contenido de un JWT valido o None si no es valido."""
    try:
        return jwt.decode(token, Config.SECRET_KEY, algorithms=["HS256"])
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        return None
