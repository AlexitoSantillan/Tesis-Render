"""Pruebas de rutas para el registro de clientes.

Este script escribe únicamente en una base cuyo nombre sea exactamente
``albeyro_test`` y elimina los datos marcados al terminar.
"""

import os
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


if os.environ.get("ALLOW_CLIENTES_RUTAS_TEST") != "1":
    raise SystemExit("Define ALLOW_CLIENTES_RUTAS_TEST=1 para ejecutar esta prueba")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database import get_connection
from utils.auth_utils import generar_token


MARCA_CLIENTE = "__CLIENTE_RUTA_TEST__"
MARCA_ZONA = "__ZONA_RUTA_TEST__"
MARCA_RUTA = "__RUTA_RUTA_TEST__"


def conexion_test():
    conexion = get_connection()
    cursor = conexion.cursor()
    cursor.execute("SELECT current_database()")
    base = cursor.fetchone()[0]
    if base != "albeyro_test":
        cursor.close()
        conexion.close()
        raise RuntimeError(f"Prueba detenida: la base conectada es {base!r}")
    cursor.execute(
        "SELECT to_regclass('public.zonas'), to_regclass('public.rutas'), to_regclass('public.ruta_vendedores')"
    )
    if any(valor is None for valor in cursor.fetchone()):
        cursor.close()
        conexion.close()
        raise RuntimeError("albeyro_test no tiene las tablas de la migración 023")
    return conexion, cursor


def limpiar_marca():
    conexion, cursor = conexion_test()
    try:
        cursor.execute(
            "SELECT id FROM clientes WHERE strpos(nombre_negocio, %s) = 1",
            (MARCA_CLIENTE,),
        )
        clientes = [fila[0] for fila in cursor.fetchall()]
        if clientes:
            cursor.execute(
                "DELETE FROM asignaciones_clientes WHERE cliente_id = ANY(%s)",
                (clientes,),
            )
            cursor.execute("DELETE FROM clientes WHERE id = ANY(%s)", (clientes,))

        cursor.execute(
            "SELECT id FROM rutas WHERE strpos(nombre, %s) = 1", (MARCA_RUTA,)
        )
        rutas = [fila[0] for fila in cursor.fetchall()]
        if rutas:
            cursor.execute(
                "DELETE FROM asignaciones_clientes WHERE ruta_id = ANY(%s)",
                (rutas,),
            )
            cursor.execute(
                "DELETE FROM ruta_vendedores WHERE ruta_id = ANY(%s)", (rutas,)
            )
            cursor.execute("DELETE FROM rutas WHERE id = ANY(%s)", (rutas,))

        cursor.execute(
            "DELETE FROM zonas WHERE strpos(nombre, %s) = 1", (MARCA_ZONA,)
        )
        conexion.commit()
    except Exception:
        conexion.rollback()
        raise
    finally:
        cursor.close()
        conexion.close()


def conteos():
    conexion, cursor = conexion_test()
    try:
        resultado = {}
        for tabla in (
            "clientes",
            "asignaciones_clientes",
            "visitas",
            "zonas",
            "rutas",
            "ruta_vendedores",
        ):
            cursor.execute(f"SELECT COUNT(*) FROM {tabla}")
            resultado[tabla] = cursor.fetchone()[0]
        return resultado
    finally:
        cursor.close()
        conexion.close()


def preparar_vendedor_con_ruta():
    """Crea la ruta minima temporal que necesita la prueba en una copia vacia."""
    conexion, cursor = conexion_test()
    try:
        cursor.execute(
            """
            SELECT u.id,
                   EXISTS (
                       SELECT 1 FROM ruta_vendedores rv
                       WHERE rv.vendedor_id = u.id AND rv.activo = TRUE
                   ) AS tiene_ruta
            FROM usuarios u
            WHERE u.rol = 'VENDEDOR' AND u.activo = TRUE
            """
        )
        existentes = cursor.fetchall()
        if any(fila[1] for fila in existentes) and any(not fila[1] for fila in existentes):
            return
        cursor.execute(
            """
            SELECT id
            FROM usuarios
            WHERE rol = 'VENDEDOR' AND activo = TRUE
            ORDER BY id
            LIMIT 2
            """
        )
        vendedores = [fila[0] for fila in cursor.fetchall()]
        if len(vendedores) < 2:
            raise RuntimeError("Se necesitan al menos dos vendedores activos")
        sufijo = time.time_ns()
        cursor.execute(
            "INSERT INTO zonas (nombre) VALUES (%s) RETURNING id",
            (f"{MARCA_ZONA}{sufijo}_PRE",),
        )
        zona_id = cursor.fetchone()[0]
        cursor.execute(
            """
            INSERT INTO rutas (zona_id, nombre, punto_desde, punto_hasta)
            VALUES (%s, %s, 'DESDE', 'HASTA')
            RETURNING id
            """,
            (zona_id, f"{MARCA_RUTA}{sufijo}_PRE"),
        )
        ruta_id = cursor.fetchone()[0]
        cursor.execute(
            """
            INSERT INTO ruta_vendedores (ruta_id, vendedor_id, dia_visita)
            VALUES (%s, %s, 'DOMINGO')
            """,
            (ruta_id, vendedores[0]),
        )
        conexion.commit()
    except Exception:
        conexion.rollback()
        raise
    finally:
        cursor.close()
        conexion.close()


def usuario_ids(cursor):
    cursor.execute(
        """
        SELECT u.id,
               EXISTS (
                   SELECT 1 FROM ruta_vendedores rv
                   WHERE rv.vendedor_id = u.id AND rv.activo = TRUE
               ) AS tiene_ruta
        FROM usuarios u
        WHERE u.rol = 'VENDEDOR' AND u.activo = TRUE
        ORDER BY u.id
        """
    )
    vendedores = cursor.fetchall()
    con_rutas = next((fila[0] for fila in vendedores if fila[1]), None)
    sin_rutas = next((fila[0] for fila in vendedores if not fila[1]), None)
    if con_rutas is None or sin_rutas is None:
        raise RuntimeError("Se necesitan vendedores activos con y sin rutas")
    cursor.execute(
        "SELECT id, rol FROM usuarios WHERE rol IN ('GERENTE','ADMIN') AND activo=TRUE ORDER BY id LIMIT 1"
    )
    gerente = cursor.fetchone()
    if gerente is None:
        raise RuntimeError("Se necesita un usuario GERENTE o ADMIN activo")
    return con_rutas, sin_rutas, gerente


def respuesta(cliente, metodo, ruta, token=None, **kwargs):
    encabezados = {}
    if token:
        encabezados["Authorization"] = f"Bearer {token}"
    return getattr(cliente, metodo)(ruta, headers=encabezados, **kwargs)


def id_dni_unico(cursor):
    base = 97000000 + int(time.time()) % 1000000
    for incremento in range(1000):
        numero = str(base + incremento)[-8:]
        cursor.execute(
            "SELECT 1 FROM clientes WHERE tipo_documento='DNI' AND numero_documento=%s",
            (numero,),
        )
        if cursor.fetchone() is None:
            return numero
    raise RuntimeError("No se encontró un DNI de prueba libre")


def main():
    # Limpia restos de una ejecución interrumpida, siempre en albeyro_test.
    limpiar_marca()
    antes = conteos()

    from app import app
    import routes.clientes_routes as clientes_routes_module
    import routes.rutas_routes as rutas_routes_module

    ahora_real_clientes = clientes_routes_module.ahora_lima
    ahora_real_rutas = rutas_routes_module.ahora_lima
    ahora_fijo = datetime(2026, 11, 16, 10, 0, tzinfo=ZoneInfo("America/Lima"))
    clientes_routes_module.ahora_lima = lambda: ahora_fijo
    rutas_routes_module.ahora_lima = lambda: ahora_fijo

    conexion, cursor = conexion_test()
    cliente_http = app.test_client()
    try:
        preparar_vendedor_con_ruta()
        vendedor, vendedor_sin_ruta, otro_rol = usuario_ids(cursor)
        token_vendedor = generar_token(vendedor, "VENDEDOR")
        token_sin_ruta = generar_token(vendedor_sin_ruta, "VENDEDOR")
        token_otro_rol = generar_token(otro_rol[0], otro_rol[1])

        assert respuesta(cliente_http, "get", "/api/rutas/mis-rutas").status_code == 401
        assert respuesta(
            cliente_http, "get", "/api/rutas/mis-rutas", token_otro_rol
        ).status_code == 403
        sin_rutas_hoy = respuesta(
            cliente_http, "get", "/api/rutas/mis-rutas", token_sin_ruta
        )
        assert sin_rutas_hoy.status_code == 200
        assert sin_rutas_hoy.get_json()["rutas"] == []
        assert respuesta(cliente_http, "get", "/api/rutas/1/clientes").status_code == 401

        ahora = time.time_ns()
        zona_activa = f"{MARCA_ZONA}{ahora}"
        zona_inactiva = f"{MARCA_ZONA}{ahora}_INACTIVA"
        ruta_principal = f"{MARCA_RUTA}{ahora}_PRINCIPAL"
        ruta_inactiva = f"{MARCA_RUTA}{ahora}_INACTIVA"
        ruta_zona_inactiva = f"{MARCA_RUTA}{ahora}_ZONA_INACTIVA"
        ruta_otro = f"{MARCA_RUTA}{ahora}_OTRO"
        cursor.execute(
            "INSERT INTO zonas (nombre) VALUES (%s), (%s) RETURNING id",
            (zona_activa, zona_inactiva),
        )
        zonas = [fila[0] for fila in cursor.fetchall()]
        zona_id, zona_inactiva_id = zonas
        cursor.execute(
            """
            INSERT INTO rutas (zona_id,nombre,punto_desde,punto_hasta)
            VALUES (%s,%s,'DESDE','HASTA'),(%s,%s,'DESDE','HASTA'),
                   (%s,%s,'DESDE','HASTA'),(%s,%s,'DESDE','HASTA')
            RETURNING id
            """,
            (
                zona_id, ruta_principal,
                zona_id, ruta_inactiva,
                zona_inactiva_id, ruta_zona_inactiva,
                zona_id, ruta_otro,
            ),
        )
        cursor.execute(
            "SELECT id, nombre FROM rutas WHERE nombre IN (%s,%s,%s,%s)",
            (ruta_principal, ruta_inactiva, ruta_zona_inactiva, ruta_otro),
        )
        rutas_por_nombre = {fila[1]: fila[0] for fila in cursor.fetchall()}
        ruta_id = rutas_por_nombre[ruta_principal]
        ruta_inactiva_id = rutas_por_nombre[ruta_inactiva]
        ruta_zona_inactiva_id = rutas_por_nombre[ruta_zona_inactiva]
        ruta_otro_id = rutas_por_nombre[ruta_otro]
        cursor.execute(
            "SELECT dia_visita FROM ruta_vendedores WHERE vendedor_id=%s AND activo=TRUE",
            (vendedor,),
        )
        ocupados = {fila[0] for fila in cursor.fetchall()}
        dias_libres = [
            dia
            for dia in ('MIERCOLES', 'JUEVES', 'VIERNES', 'SABADO', 'DOMINGO')
            if dia not in ocupados
        ]
        if len(dias_libres) < 2:
            raise RuntimeError("No hay dos dias libres para el vendedor de prueba")
        cursor.execute(
            """
            INSERT INTO ruta_vendedores
                (ruta_id,vendedor_id,dia_visita)
            VALUES (%s,%s,'LUNES'),(%s,%s,'MARTES'),
                   (%s,%s,%s),(%s,%s,%s)
            """,
            (
                ruta_id, vendedor,
                ruta_id, vendedor,
                ruta_inactiva_id, vendedor, dias_libres[0],
                ruta_zona_inactiva_id, vendedor, dias_libres[1],
            ),
        )
        cursor.execute("UPDATE rutas SET activo=FALSE WHERE id=%s", (ruta_inactiva_id,))
        cursor.execute("UPDATE zonas SET activo=FALSE WHERE id=%s", (zona_inactiva_id,))
        conexion.commit()

        # Una misma ruta en dos días aparece como dos filas.
        mis = respuesta(cliente_http, "get", "/api/rutas/mis-rutas", token_vendedor)
        assert mis.status_code == 200
        assert mis.get_json()["hoy"]
        mis_ids = [item["ruta"]["id"] for item in mis.get_json()["rutas"]]
        assert mis_ids.count(ruta_id) == 2  # una fila por cada día activo
        assert sum(1 for item in mis.get_json()["rutas"] if item["es_hoy"]) == 1
        assert ruta_inactiva_id not in mis_ids and ruta_zona_inactiva_id not in mis_ids
        assert respuesta(cliente_http, "get", f"/api/rutas/{ruta_id}/clientes", token_vendedor).status_code == 403

        base = {
            "nombre_negocio": f"{MARCA_CLIENTE}VALIDO",
            "latitud": -9.12,
            "longitud": -76.23,
            "ruta_id": ruta_id,
            "dia_visita": "LUNES",
        }
        valido = respuesta(
            cliente_http, "post", "/api/clientes", token_vendedor, json=base
        )
        assert valido.status_code == 201, valido.get_json()
        cliente_id = valido.get_json()["cliente_id"]
        cursor.execute(
            """
            SELECT ac.vendedor_id, ac.ruta_id, ac.dia_visita,
                   ac.fecha_inicio, ac.activo, c.ruta
            FROM asignaciones_clientes ac JOIN clientes c ON c.id=ac.cliente_id
            WHERE ac.cliente_id=%s
            """,
            (cliente_id,),
        )
        fila = cursor.fetchone()
        assert fila[0] == vendedor and fila[1] == ruta_id and fila[2] == "LUNES"
        assert fila[3] is not None and fila[4] is True and fila[5] == ruta_principal

        gestion_filtrada = respuesta(
            cliente_http,
            "get",
            f"/api/clientes/gestion?zona_id={zona_id}&ruta_id={ruta_id}&limite=100",
            token_otro_rol,
        )
        assert gestion_filtrada.status_code == 200
        assert any(item["id"] == cliente_id and item["zona"]["id"] == zona_id and item["ruta_detalle"]["id"] == ruta_id for item in gestion_filtrada.get_json()["clientes"])
        por_vendedor_filtrado = respuesta(
            cliente_http,
            "get",
            f"/api/clientes/gestion/por-vendedor?zona_id={zona_id}&ruta_id={ruta_id}",
            token_otro_rol,
        )
        assert por_vendedor_filtrado.status_code == 200
        reporte_ruta = respuesta(cliente_http, "get", "/api/reportes/clientes?agrupar=ruta", token_otro_rol)
        assert reporte_ruta.status_code == 200
        assert any(item["ruta"] == ruta_principal for item in reporte_ruta.get_json()["items"])

        ambiguo = dict(base)
        ambiguo["nombre_negocio"] = f"{MARCA_CLIENTE}SIN_DIA"
        ambiguo.pop("dia_visita")
        respuesta_ambiguo = respuesta(
            cliente_http, "post", "/api/clientes", token_vendedor, json=ambiguo
        )
        assert respuesta_ambiguo.status_code == 201
        assert respuesta_ambiguo.get_json()["dia_visita"] == "LUNES"

        incorrecto = dict(base, nombre_negocio=f"{MARCA_CLIENTE}DIA_INCORRECTO", dia_visita="MARTES")
        respuesta_incorrecta = respuesta(
            cliente_http, "post", "/api/clientes", token_vendedor, json=incorrecto
        )
        assert respuesta_incorrecta.status_code == 409
        assert respuesta_incorrecta.get_json()["codigo"] == "RUTA_FUERA_DE_DIA"

        for ruta_prueba, codigo in (
            (ruta_inactiva_id, "RUTA_INACTIVA"),
            (ruta_zona_inactiva_id, "ZONA_INACTIVA"),
        ):
            payload = dict(base, nombre_negocio=f"{MARCA_CLIENTE}{codigo}", ruta_id=ruta_prueba)
            respuesta_inactiva = respuesta(
                cliente_http, "post", "/api/clientes", token_vendedor, json=payload
            )
            assert respuesta_inactiva.status_code == 409
            assert respuesta_inactiva.get_json()["codigo"] == codigo

        cursor.execute(
            "INSERT INTO ruta_vendedores (ruta_id,vendedor_id,dia_visita) VALUES (%s,%s,'JUEVES')",
            (ruta_otro_id, vendedor_sin_ruta),
        )
        conexion.commit()
        sin_ruta_hoy = dict(base, nombre_negocio=f"{MARCA_CLIENTE}SIN_RUTA_HOY", ruta_id=ruta_otro_id, dia_visita="JUEVES")
        respuesta_sin_ruta_hoy = respuesta(cliente_http, "post", "/api/clientes", token_sin_ruta, json=sin_ruta_hoy)
        assert respuesta_sin_ruta_hoy.status_code == 409
        assert "no tienes una ruta asignada" in respuesta_sin_ruta_hoy.get_json()["mensaje"]
        de_otro = dict(base, nombre_negocio=f"{MARCA_CLIENTE}OTRO_VENDEDOR", ruta_id=ruta_otro_id)
        respuesta_otro = respuesta(
            cliente_http, "post", "/api/clientes", token_vendedor, json=de_otro
        )
        assert respuesta_otro.status_code == 409
        assert respuesta_otro.get_json()["codigo"] == "RUTA_NO_ASIGNADA"

        dni = id_dni_unico(cursor)
        primero = dict(base, nombre_negocio=f"{MARCA_CLIENTE}DUP1", tipo_documento="DNI", numero_documento=dni)
        assert respuesta(cliente_http, "post", "/api/clientes", token_vendedor, json=primero).status_code == 201
        segundo = dict(primero, nombre_negocio=f"{MARCA_CLIENTE}DUP2")
        repetido = respuesta(cliente_http, "post", "/api/clientes", token_vendedor, json=segundo)
        assert repetido.status_code == 409 and repetido.get_json()["codigo"] == "DOCUMENTO_DUPLICADO"
        confirmado = respuesta(
            cliente_http,
            "post",
            "/api/clientes",
            token_vendedor,
            json=dict(segundo, confirmar_duplicado=True),
        )
        assert confirmado.status_code == 201

        antiguo = {
            "nombre_negocio": f"{MARCA_CLIENTE}LEGACY",
            "dia_visita": "LUNES",
            "ruta": "Ruta antigua",
            "latitud": -9.12,
            "longitud": -76.23,
        }
        legacy = respuesta(cliente_http, "post", "/api/clientes", token_vendedor, json=antiguo)
        assert legacy.status_code == 400
        assert legacy.get_json()["codigo"] == "RUTA_REQUERIDA"

        # El gerente ya no asigna ni quita clientes desde Rutas.
        assert respuesta(cliente_http, "post", f"/api/rutas/{ruta_id}/clientes", token_otro_rol, json={}).status_code == 405
        assert respuesta(cliente_http, "delete", f"/api/rutas/{ruta_id}/clientes", token_otro_rol, json={}).status_code == 405
        assert respuesta(cliente_http, "get", "/api/rutas/clientes-sin-ruta", token_otro_rol).status_code == 404

        print("PRUEBAS_CLIENTES_RUTAS_OK")
    finally:
        clientes_routes_module.ahora_lima = ahora_real_clientes
        rutas_routes_module.ahora_lima = ahora_real_rutas
        conexion.rollback()
        cursor.close()
        conexion.close()
        limpiar_marca()
        despues = conteos()
        if despues != antes:
            raise AssertionError(f"Los conteos no volvieron al estado inicial: antes={antes}, despues={despues}")
        print(f"CONTEOS_OK {despues}")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"PRUEBAS_CLIENTES_RUTAS_ERROR: {error}", file=sys.stderr)
        raise
