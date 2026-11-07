"""Pruebas manuales, exclusivamente de lectura, de las herramientas del asistente."""

import json
import sys
from pathlib import Path


RAIZ_PROYECTO = Path(__file__).resolve().parents[1]
if str(RAIZ_PROYECTO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROYECTO))

from app import app
from database import get_connection
from services.asistente_tools import (
    clientes_de_vendedor,
    equipo_de_trabajo,
    estado_de_pedido,
    ficha_cliente,
    proveedores_con_ingresos,
    repartidores_y_entregas,
    stock_de_producto,
    ventas_por_cliente,
    ventas_por_vendedor,
)


def mostrar(etiqueta, valor):
    print(f"\n{etiqueta}")
    print(json.dumps(valor, ensure_ascii=False, indent=2, default=str))


def buscar_usuario(rol, excluir_id=None):
    conexion = get_connection()
    try:
        with conexion.cursor() as cursor:
            cursor.execute(
                "SELECT id FROM usuarios WHERE rol = %s AND (%s IS NULL OR id <> %s) "
                "ORDER BY id LIMIT 1",
                (rol, excluir_id, excluir_id),
            )
            fila = cursor.fetchone()
        return fila[0] if fila else None
    finally:
        conexion.close()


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


def main():
    gerente = {"id": buscar_usuario("GERENTE"), "rol": "GERENTE"}
    vendedor = {"id": 2, "rol": "VENDEDOR"}
    otro_vendedor = {"id": buscar_usuario("VENDEDOR", excluir_id=2), "rol": "VENDEDOR"}
    # No existe actualmente una cuenta SECRETARIA. Este payload simula el JWT
    # que recibirá la herramienta cuando el rol sea incorporado, sin persistirlo.
    secretaria = {"id": gerente["id"], "rol": "SECRETARIA"}
    repartidor = {"id": buscar_usuario("REPARTIDOR"), "rol": "REPARTIDOR"}

    mostrar("a) GERENTE ventas_por_vendedor(mes)", ventas_por_vendedor(gerente, "mes"))
    mostrar("Paso 2C vendedor sin tilde", ventas_por_vendedor(
        gerente, "mes", vendedor_texto="juan perez"
    ))
    mostrar("Paso 2C vendedor mayusculas", ventas_por_vendedor(
        gerente, "mes", vendedor_texto="JUAN PEREZ"
    ))
    mostrar("Paso 2C vendedor inexistente", ventas_por_vendedor(
        gerente, "mes", vendedor_texto="Carlos Ramirez"
    ))
    mostrar(
        "Paso 0a) VENDEDOR 2 intenta otro vendedor",
        ventas_por_vendedor(vendedor, "mes", vendedor_id=3),
    )
    mostrar(
        "Paso 0b) GERENTE clientes_de_vendedor(Juan)",
        clientes_de_vendedor(gerente, vendedor_texto="Juan"),
    )
    mostrar("Paso 0c) VENDEDOR 2 clientes", clientes_de_vendedor(vendedor))
    mostrar("Paso 0d) Mes anterior", ventas_por_vendedor(gerente, "mes_anterior"))
    mostrar(
        "Paso 0e) Rango",
        ventas_por_vendedor(gerente, {"desde": "2026-10-01", "hasta": "2026-10-31"}),
    )
    mostrar("b) GERENTE ventas_por_cliente(mes, San Juan)", ventas_por_cliente(gerente, "mes", texto="San Juan"))
    mostrar("Paso 2C cliente sin tildes", ventas_por_cliente(
        gerente, "mes", texto="bodega san juan"
    ))
    mostrar("Paso 2C producto sin tildes", stock_de_producto(
        secretaria, texto="black out"
    ))
    mostrar("c) GERENTE estado_de_pedido(6)", estado_de_pedido(gerente, 6))
    mostrar("d1) VENDEDOR 2 estado_de_pedido(6)", estado_de_pedido(vendedor, 6))
    mostrar("d2) Otro VENDEDOR estado_de_pedido(6)", estado_de_pedido(otro_vendedor, 6))
    mostrar("e1) SECRETARIA stock_de_producto", stock_de_producto(secretaria))
    mostrar("e2) SECRETARIA ventas_por_vendedor", ventas_por_vendedor(secretaria, "mes"))
    mostrar("f) REPARTIDOR ventas_por_vendedor", ventas_por_vendedor(repartidor, "mes"))
    nuevos_resultados = {
        "equipo": equipo_de_trabajo(gerente),
        "ficha_cliente": ficha_cliente(gerente, cliente_id=1),
        "proveedores": proveedores_con_ingresos(gerente),
        "entregas": repartidores_y_entregas(gerente),
    }
    assert "password_hash" not in json.dumps(nuevos_resultados, ensure_ascii=False)
    mostrar("Paso 2G equipo_de_trabajo", nuevos_resultados["equipo"])
    mostrar("Paso 2G ficha_cliente", nuevos_resultados["ficha_cliente"])
    mostrar("Paso 2G proveedores_con_ingresos", nuevos_resultados["proveedores"])
    mostrar("Paso 2G repartidores_y_entregas", nuevos_resultados["entregas"])
    mostrar("Paso 2G VENDEDOR equipo", equipo_de_trabajo(vendedor))
    mostrar("g1) Periodo inválido", ventas_por_vendedor(gerente, "ayer2"))
    mostrar("g2) Pedido inexistente", estado_de_pedido(gerente, 999999))
    mostrar("h) Inyección en texto", ventas_por_cliente(gerente, "mes", texto="'; DROP TABLE pedidos; --"))

    with app.test_client() as cliente:
        # La ruta esta protegida; se prueba su consulta invocando el endpoint con un JWT real.
        from utils.auth_utils import generar_token
        respuesta = cliente.get(
            "/api/pedidos/resumen",
            headers={"Authorization": f"Bearer {generar_token(gerente['id'], 'GERENTE')}"},
        )
        mostrar("i) /api/pedidos/resumen", respuesta.get_json())
    print("\nConteos finales:", conteos())


if __name__ == "__main__":
    main()
