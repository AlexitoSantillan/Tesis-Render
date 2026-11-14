"""Datos visuales del modulo de proveedores, exclusivamente para albeyro_test.

Uso:
    python scripts/demo_proveedores_test.py --crear --confirmo-demo
    python scripts/demo_proveedores_test.py --borrar --confirmo-demo
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path

from psycopg2.extras import Json

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from database import get_connection
from utils.tiempo import ahora_lima


IDS_FILE = BASE / ".demo_proveedores_test.ids.json"
PREFIJO = "TEST-DEMO-PROV-"


def _exigir_base(cursor):
    cursor.execute("SELECT current_database()")
    base = cursor.fetchone()[0]
    if base != "albeyro_test":
        raise RuntimeError("Este script solo puede ejecutarse sobre la base albeyro_test")


def _producto_presentacion(cursor):
    cursor.execute(
        """
        SELECT pp.producto_id, pp.presentacion_id
          FROM producto_presentaciones pp
          JOIN productos p ON p.id = pp.producto_id
         WHERE p.activo AND pp.activo AND pp.vendible
         ORDER BY pp.producto_id, pp.presentacion_id
         LIMIT 1
        """
    )
    fila = cursor.fetchone()
    if not fila:
        raise RuntimeError("albeyro_test no tiene una presentacion vendible activa")
    return fila


def _crear(cursor):
    # El borrado previo solo usa los nombres exactos del demo y evita duplicados.
    cursor.execute("SELECT id FROM proveedores WHERE razon_social LIKE %s", (PREFIJO + "%",))
    if cursor.fetchall():
        raise RuntimeError("Ya existen datos del demo; ejecuta --borrar antes de --crear")

    producto_id, presentacion_id = _producto_presentacion(cursor)
    hoy = ahora_lima().date()
    proveedores = [
        ("20481234566", PREFIJO + "1", "Distribuidora Demo Norte"),
        ("20547896328", PREFIJO + "2", "Distribuidora Demo Centro"),
        ("20987654326", PREFIJO + "3", "Distribuidora Demo Sur"),
    ]
    proveedor_ids = []
    for ruc, razon, comercial in proveedores:
        cursor.execute(
            """
            INSERT INTO proveedores
              (ruc, razon_social, nombre_comercial, plazo_credito_dias,
               dias_entrega, creado_por)
            VALUES (%s,%s,%s,%s,%s,%s)
            RETURNING id
            """,
            (ruc, razon, comercial, 15, 6, 1),
        )
        proveedor_ids.append(cursor.fetchone()[0])

    compras = []
    def compra(proveedor_id, numero, condicion, plazo, costo, observacion):
        subtotal = costo * 2
        cursor.execute(
            """
            INSERT INTO compras
              (proveedor_id,tipo_documento,serie,numero,fecha_documento,
               condicion_pago,plazo_credito_dias,subtotal,igv_monto,total,
               observaciones,creado_por)
            VALUES (%s,'FACTURA','DEMO',%s,%s,%s,%s,%s,0,%s,%s,1)
            RETURNING id
            """,
            (proveedor_id, numero, hoy, condicion, plazo, subtotal, subtotal, observacion),
        )
        compra_id = cursor.fetchone()[0]
        cursor.execute(
            """
            INSERT INTO compra_detalles
              (compra_id,producto_id,presentacion_id,cantidad,costo_unitario,subtotal_linea)
            VALUES (%s,%s,%s,2,%s,%s)
            RETURNING id
            """,
            (compra_id, producto_id, presentacion_id, costo, subtotal),
        )
        return compra_id, cursor.fetchone()[0], subtotal

    # Pendiente de recepción.
    pendientes = compra(proveedor_ids[0], "000001", "CONTADO", 0, 4.00, "Demo pendiente")
    compras.append(pendientes[0])
    # Contado recibido.
    contado = compra(proveedor_ids[0], "000002", "CONTADO", 0, 5.00, "Demo contado")
    compras.append(contado[0])
    cursor.execute(
        "SELECT fn_recibir_compra(%s,%s,%s)",
        (contado[0], 1, Json([{"compra_detalle_id": contado[1], "fecha_vencimiento": str(hoy + timedelta(days=90)), "codigo_lote": "DEMO-CONTADO"}])),
    )
    ingreso_contado = cursor.fetchone()[0]

    # Crédito vencido.
    vencida = compra(proveedor_ids[1], "000003", "CREDITO", 15, 8.00, "Demo vencida")
    compras.append(vencida[0])
    cursor.execute(
        "SELECT fn_recibir_compra(%s,%s,%s)",
        (vencida[0], 1, Json([{"compra_detalle_id": vencida[1], "fecha_vencimiento": str(hoy + timedelta(days=90)), "codigo_lote": "DEMO-VENCIDA"}])),
    )
    ingreso_vencida = cursor.fetchone()[0]

    # Crédito por vencer en dos días.
    por_vencer = compra(proveedor_ids[1], "000004", "CREDITO", 15, 6.00, "Demo por vencer")
    compras.append(por_vencer[0])
    cursor.execute(
        "SELECT fn_recibir_compra(%s,%s,%s)",
        (por_vencer[0], 1, Json([{"compra_detalle_id": por_vencer[1], "fecha_vencimiento": str(hoy + timedelta(days=90)), "codigo_lote": "DEMO-PROXIMA"}])),
    )
    ingreso_proxima = cursor.fetchone()[0]

    # Crédito pagado: primero un parcial que luego se anula y finalmente el pago total.
    pagada = compra(proveedor_ids[2], "000005", "CREDITO", 15, 7.00, "Demo pagada")
    compras.append(pagada[0])
    cursor.execute(
        "SELECT fn_recibir_compra(%s,%s,%s)",
        (pagada[0], 1, Json([{"compra_detalle_id": pagada[1], "fecha_vencimiento": str(hoy + timedelta(days=90)), "codigo_lote": "DEMO-PAGADA"}])),
    )
    ingreso_pagada = cursor.fetchone()[0]

    cursor.execute("SELECT id, saldo FROM cuentas_por_pagar WHERE compra_id = %s", (pagada[0],))
    cuenta_pagada, saldo_pagada = cursor.fetchone()
    cursor.execute(
        "SELECT fn_registrar_pago_proveedor(%s,%s,'EFECTIVO',NULL,%s,%s)",
        (cuenta_pagada, 2.00, "Parcial demo", 1),
    )
    pago_parcial = cursor.fetchone()[0]
    cursor.execute("SELECT fn_anular_pago_proveedor(%s,%s,%s)", (pago_parcial, "Correccion demo", 1))
    cursor.fetchone()
    cursor.execute(
        "SELECT fn_registrar_pago_proveedor(%s,%s,'EFECTIVO',NULL,%s,%s)",
        (cuenta_pagada, saldo_pagada, "Pago total demo", 1),
    )
    pago_final = cursor.fetchone()[0]

    # Fechas de vencimiento de las cuentas se fijan de forma demostrativa.
    cursor.execute("UPDATE cuentas_por_pagar SET fecha_emision=%s, fecha_vencimiento=%s WHERE compra_id=%s", (hoy - timedelta(days=17), hoy - timedelta(days=2), vencida[0]))
    cursor.execute("UPDATE cuentas_por_pagar SET fecha_emision=%s, fecha_vencimiento=%s WHERE compra_id=%s", (hoy - timedelta(days=15), hoy + timedelta(days=2), por_vencer[0]))
    cursor.execute("UPDATE cuentas_por_pagar SET fecha_vencimiento=%s WHERE compra_id=%s", (hoy + timedelta(days=30), pagada[0]))

    datos = {
        "proveedor_ids": proveedor_ids,
        "compra_ids": compras,
        "ingreso_ids": [ingreso_contado, ingreso_vencida, ingreso_proxima, ingreso_pagada],
        "pago_ids": [pago_parcial, pago_final],
        "producto_id": producto_id,
    }
    IDS_FILE.write_text(json.dumps(datos, indent=2), encoding="utf-8")
    return datos


def _borrar(cursor):
    if IDS_FILE.exists():
        datos = json.loads(IDS_FILE.read_text(encoding="utf-8"))
        proveedor_ids = datos["proveedor_ids"]
        compra_ids = datos["compra_ids"]
        ingreso_ids = datos["ingreso_ids"]
    else:
        cursor.execute("SELECT id FROM proveedores WHERE razon_social LIKE %s", (PREFIJO + "%",))
        proveedor_ids = [fila[0] for fila in cursor.fetchall()]
        cursor.execute("SELECT id FROM compras WHERE proveedor_id = ANY(%s)", (proveedor_ids,))
        compra_ids = [fila[0] for fila in cursor.fetchall()]
        cursor.execute("SELECT ingreso_id FROM compras WHERE id = ANY(%s) AND ingreso_id IS NOT NULL", (compra_ids,))
        ingreso_ids = [fila[0] for fila in cursor.fetchall()]

    if compra_ids:
        cursor.execute("DELETE FROM pagos_proveedores WHERE cuenta_id IN (SELECT id FROM cuentas_por_pagar WHERE compra_id = ANY(%s))", (compra_ids,))
        cursor.execute("DELETE FROM cuentas_por_pagar WHERE compra_id = ANY(%s)", (compra_ids,))
        cursor.execute("DELETE FROM compra_detalles WHERE compra_id = ANY(%s)", (compra_ids,))
        cursor.execute("DELETE FROM compras WHERE id = ANY(%s)", (compra_ids,))
    if ingreso_ids:
        cursor.execute("DELETE FROM movimientos_stock WHERE lote_id IN (SELECT id FROM lotes WHERE ingreso_detalle_id IN (SELECT id FROM ingreso_detalles WHERE ingreso_id = ANY(%s)))", (ingreso_ids,))
        cursor.execute("DELETE FROM lotes WHERE ingreso_detalle_id IN (SELECT id FROM ingreso_detalles WHERE ingreso_id = ANY(%s))", (ingreso_ids,))
        cursor.execute("DELETE FROM ingreso_detalles WHERE ingreso_id = ANY(%s)", (ingreso_ids,))
        cursor.execute("DELETE FROM ingresos_mercaderia WHERE id = ANY(%s)", (ingreso_ids,))
    if proveedor_ids:
        cursor.execute("DELETE FROM proveedores WHERE id = ANY(%s)", (proveedor_ids,))
    if IDS_FILE.exists():
        IDS_FILE.unlink()


def main():
    parser = argparse.ArgumentParser()
    grupo = parser.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--crear", action="store_true")
    grupo.add_argument("--borrar", action="store_true")
    parser.add_argument("--confirmo-demo", action="store_true")
    args = parser.parse_args()
    if not args.confirmo_demo:
        parser.error("Debes indicar --confirmo-demo")
    conexion = get_connection()
    try:
        cursor = conexion.cursor()
        _exigir_base(cursor)
        datos = _crear(cursor) if args.crear else _borrar(cursor)
        conexion.commit()
        if args.crear:
            print(json.dumps(datos, ensure_ascii=False))
        else:
            print("Datos de demostracion eliminados de albeyro_test")
    except Exception:
        conexion.rollback()
        raise
    finally:
        conexion.close()


if __name__ == "__main__":
    main()
