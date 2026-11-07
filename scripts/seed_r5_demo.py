"""Carga datos de demostración TEST-R5 mediante los flujos HTTP reales."""

import io
import json
import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import app
from database import get_connection
from utils.auth_utils import generar_token


def crear_png_demo():
    """Genera un comprobante reconocible de 480x320 sin dependencias externas."""
    ancho, alto = 480, 320
    filas = []
    for y in range(alto):
        fila = bytearray([0])
        for x in range(ancho):
            if y < 68:
                color = (14, 124, 134)
            elif y >= 250:
                color = (242, 183, 5)
            elif 24 <= x < 456 and 88 <= y < 232:
                color = (248, 250, 251)
            elif 24 <= x < 456 and (y in (88, 231) or x in (24, 455)):
                color = (14, 124, 134)
            elif 36 <= x < 210 and 112 <= y < 132:
                color = (14, 124, 134)
            elif 36 <= x < 150 and 152 <= y < 176:
                color = (242, 183, 5)
            elif 36 <= x < 270 and 194 <= y < 208:
                color = (95, 108, 112)
            else:
                color = (255, 255, 255)
            fila.extend(color)
        filas.append(bytes(fila))

    def chunk(tipo, datos):
        return (
            struct.pack(">I", len(datos))
            + tipo
            + datos
            + struct.pack(">I", zlib.crc32(tipo + datos) & 0xffffffff)
        )

    raw = b"".join(filas)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", ancho, alto, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


PNG = crear_png_demo()


def headers(usuario_id, rol):
    return {"Authorization": f"Bearer {generar_token(usuario_id, rol)}"}


def pedir(respuesta, esperado, descripcion):
    if respuesta.status_code != esperado:
        raise RuntimeError(f"{descripcion}: HTTP {respuesta.status_code}: {respuesta.get_json()}")
    return respuesta.get_json()


def crear_cuenta(cliente_id, etiqueta, cliente_http):
    pedido = pedir(
        cliente_http.post(
            "/api/pedidos",
            json={
                "cliente_id": cliente_id,
                "observaciones": f"TEST-R5 {etiqueta}",
                "condicion_pago": "CREDITO",
                "items": [{"producto_id": 1, "presentacion_id": 1, "cantidad": 1}],
            },
            headers=headers(2, "VENDEDOR"),
        ),
        201,
        f"crear pedido {etiqueta}",
    )
    pedido_id = pedido["id"]
    pedir(
        cliente_http.put(
            f"/api/pedidos/{pedido_id}/confirmar",
            headers=headers(2, "VENDEDOR"),
        ),
        200,
        f"confirmar pedido {etiqueta}",
    )
    inicio = pedir(
        cliente_http.post(
            "/api/entregas/iniciar",
            json={"pedido_ids": [pedido_id]},
            headers=headers(5, "REPARTIDOR"),
        ),
        200,
        f"iniciar entrega {etiqueta}",
    )
    entrega_id = inicio["resultados"][0]["entrega_id"]
    detalle = pedir(
        cliente_http.get(
            f"/api/entregas/{entrega_id}",
            headers=headers(5, "REPARTIDOR"),
        ),
        200,
        f"leer entrega {etiqueta}",
    )
    detalle_id = detalle["lineas"][0]["detalle_pedido_id"]
    datos = {
        "resultado": "ENTREGADO",
        "receptor_es_cliente": True,
        "lineas": [{
            "detalle_pedido_id": detalle_id,
            "cantidad_entregada_base": 32,
            "cantidad_rechazada_base": 0,
        }],
        "pagos": [],
    }
    pedir(
        cliente_http.post(
            f"/api/entregas/{entrega_id}/resultado",
            data={
                "datos": json.dumps(datos),
                "firma": (io.BytesIO(PNG), f"{etiqueta}.png"),
            },
            headers=headers(5, "REPARTIDOR"),
            content_type="multipart/form-data",
        ),
        200,
        f"registrar entrega {etiqueta}",
    )
    conexion = get_connection()
    try:
        with conexion.cursor() as cursor:
            cursor.execute(
                "SELECT id FROM cuentas_por_cobrar WHERE pedido_id = %s",
                (pedido_id,),
            )
            cuenta_id = cursor.fetchone()[0]
    finally:
        conexion.close()
    return pedido_id, entrega_id, cuenta_id


def main():
    conexion = get_connection()
    try:
        with conexion.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM pedidos WHERE observaciones LIKE 'TEST-R5%'")
            if cursor.fetchone()[0]:
                raise RuntimeError("Ya existen datos TEST-R5; no se ejecuta dos veces.")
    finally:
        conexion.close()

    with app.test_client() as cliente_http:
        pendientes = [
            crear_cuenta(11, "demo-vencida", cliente_http),
            crear_cuenta(13, "demo-al-dia", cliente_http),
            crear_cuenta(1, "demo-observada", cliente_http),
        ]
        pagada = crear_cuenta(2, "demo-pagada", cliente_http)

        conexion = get_connection()
        try:
            with conexion.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE cuentas_por_cobrar
                    SET fecha_emision = (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date - 9,
                        fecha_vencimiento = (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date - 2
                    WHERE id = %s
                    """,
                    (pendientes[0][2],),
                )
            conexion.commit()
        finally:
            conexion.close()

        pagos = []
        for _, _, cuenta_id in pendientes:
            respuesta = cliente_http.post(
                f"/api/cobranzas/deudas/{cuenta_id}/pagos",
                data={
                    "monto": "5.00",
                    "metodo": "YAPE",
                    "comprobante": (io.BytesIO(PNG), "comprobante.png"),
                },
                headers=headers(2, "VENDEDOR"),
                content_type="multipart/form-data",
            )
            pagos.append(pedir(respuesta, 201, f"registrar pago cuenta {cuenta_id}")["pago_id"])

        respuesta = cliente_http.post(
            f"/api/cobranzas/deudas/{pendientes[0][2]}/pagos",
            data={
                "monto": "5.00",
                "metodo": "TRANSFERENCIA",
                "comprobante": (io.BytesIO(PNG), "transferencia.png"),
            },
            headers=headers(2, "VENDEDOR"),
            content_type="multipart/form-data",
        )
        pagos.append(pedir(respuesta, 201, "registrar segundo pago demo")["pago_id"])

        respuesta = cliente_http.post(
            f"/api/cobranzas/deudas/{pagada[2]}/pagos",
            data={"monto": "23.95", "metodo": "EFECTIVO"},
            headers=headers(2, "VENDEDOR"),
        )
        pedir(respuesta, 201, "pagar cuenta demo")

        respuesta = cliente_http.post(
            f"/api/cobranzas/pagos/{pagos[2]}/verificacion",
            json={"estado": "OBSERVADO", "observacion": "Comprobante de demostración observado."},
            headers=headers(1, "GERENTE"),
        )
        pedir(respuesta, 200, "observar pago demo")

    print(json.dumps({
        "cuentas_pendientes": [item[2] for item in pendientes],
        "cuenta_pagada": pagada[2],
        "pagos_por_verificar": [pagos[0], pagos[1], pagos[3]],
        "pago_observado": pagos[2],
        "pedidos": [item[0] for item in pendientes + [pagada]],
        "entregas": [item[1] for item in pendientes + [pagada]],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
