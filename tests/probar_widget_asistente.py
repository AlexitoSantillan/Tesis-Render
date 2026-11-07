"""Verifica renderizado y controles seguros del widget sin navegador ni Gemini."""

import sys
from pathlib import Path


RAIZ_PROYECTO = Path(__file__).resolve().parents[1]
if str(RAIZ_PROYECTO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROYECTO))

from app import app
from database import get_connection
from utils.auth_utils import generar_token


def conteos():
    conexion = get_connection()
    try:
        with conexion.cursor() as cursor:
            cursor.execute("""
                SELECT
                    (SELECT COUNT(*) FROM usuarios),
                    (SELECT COUNT(*) FROM clientes),
                    (SELECT COUNT(*) FROM asignaciones_clientes),
                    (SELECT COUNT(*) FROM pedidos),
                    (SELECT COUNT(*) FROM detalle_pedidos),
                    (SELECT COUNT(*) FROM detalle_pedido_lotes),
                    (SELECT COUNT(*) FROM movimientos_stock)
            """)
            return cursor.fetchone()
    finally:
        conexion.close()


def solicitar(cliente, ruta, usuario_id, rol):
    return cliente.get(ruta, headers={"Authorization": f"Bearer {generar_token(usuario_id, rol)}"})


def main():
    app.config["TESTING"] = True
    with app.test_client() as cliente:
        for rol, usuario_id in (("GERENTE", 1), ("ADMIN", 1)):
            for ruta in ("/dashboard/productos", "/dashboard/pedidos"):
                respuesta = solicitar(cliente, ruta, usuario_id, rol)
                assert respuesta.status_code == 200
                assert b'id="asistente-panel"' in respuesta.data
                print(f"{rol} {ruta}: widget presente")
        secretaria = solicitar(cliente, "/dashboard/productos", 1, "SECRETARIA")
        assert secretaria.status_code == 200
        assert b'id="asistente-panel"' not in secretaria.data
        print("SECRETARIA /dashboard/productos: widget ausente")

    codigo = (RAIZ_PROYECTO / "static" / "js" / "asistente.js").read_text(encoding="utf-8")
    assert "textContent = contenido" in codigo
    assert "innerHTML" not in codigo
    assert "conversacion.slice(-6)" in codigo
    assert "sessionStorage" in codigo
    assert "respuesta.status === 503" in codigo
    assert "respuesta.status === 401" in codigo
    assert "<script>alert(1)</script>" not in codigo
    print("JS: envio, 503, 401, historial de 6 y escape mediante textContent verificados")
    print("Conteos finales:", conteos())


if __name__ == "__main__":
    main()
