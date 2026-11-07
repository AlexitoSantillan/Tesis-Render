"""Herramientas de consulta de solo lectura para el asistente futuro.

No dependen de Flask ni de un modelo de lenguaje. El contexto siempre procede
del JWT validado por la capa que las invoque.
"""

from datetime import date, timedelta
from decimal import Decimal
from difflib import get_close_matches
import re
import unicodedata

import psycopg2

from database import get_connection
from services.ventas_reglas import ESTADOS_VENTA
from utils.stock_utils import calcular_stock_comercial


ZONA_NEGOCIO = "America/Lima"
LIMITE_FILAS = 50
ROLES_TOTALES = {"GERENTE", "ADMIN"}
ROL_VENDEDOR = "VENDEDOR"
ROL_SECRETARIA = "SECRETARIA"
FIRMAS_HERRAMIENTAS_ASISTENCIA_FUTURAS = (
    "asistencia_de_trabajador(ctx, trabajador_id=None, fecha=None)",
    "quien_falto_hoy(ctx, fecha=None)",
)


def _error_parametro(detalle):
    return {"error": "parametro_invalido", "detalle": detalle}


def _error_permiso():
    return {"error": "sin_permiso"}


def _normalizar_texto(valor):
    """Normaliza mayusculas, tildes y enie sin modificar datos almacenados."""
    descompuesto = unicodedata.normalize("NFKD", str(valor or "").casefold())
    sin_marcas = "".join(
        caracter for caracter in descompuesto if not unicodedata.combining(caracter)
    )
    return " ".join(re.findall(r"[a-z0-9]+", sin_marcas))


def _coincide_texto(texto, *campos):
    palabras = _normalizar_texto(texto).split()
    candidato = _normalizar_texto(" ".join(str(campo or "") for campo in campos))
    return bool(palabras) and all(palabra in candidato for palabra in palabras)


def _sugerencias(texto, candidatos, indice_nombre, limite=5):
    nombres = [indice_nombre(candidato) for candidato in candidatos]
    normalizados = {_normalizar_texto(nombre): nombre for nombre in nombres}
    cercanos = get_close_matches(
        _normalizar_texto(texto), list(normalizados), n=limite, cutoff=0.3
    )
    return [normalizados[cercano] for cercano in cercanos]


def _error_no_encontrado(tipo, texto, candidatos, indice_nombre, sugerencias=None):
    return {
        "error": "no_encontrado",
        "tipo": tipo,
        "sugerencias": (
            sugerencias if sugerencias is not None
            else _sugerencias(texto, candidatos, indice_nombre)
        )[:5],
    }


def _normalizar_ctx(ctx, permite_secretaria=False):
    if not isinstance(ctx, dict):
        return None, _error_permiso()
    usuario_id = ctx.get("id", ctx.get("usuario_id"))
    rol = ctx.get("rol")
    if not _es_id_valido(usuario_id) or not isinstance(rol, str):
        return None, _error_permiso()
    rol = rol.upper()
    if rol in ROLES_TOTALES or rol == ROL_VENDEDOR:
        return {"id": usuario_id, "rol": rol}, None
    if permite_secretaria and rol == ROL_SECRETARIA:
        return {"id": usuario_id, "rol": rol}, None
    return None, _error_permiso()


def _es_id_valido(valor):
    return isinstance(valor, int) and not isinstance(valor, bool) and valor > 0


def _numero_soles(valor):
    return float(Decimal(valor or 0).quantize(Decimal("0.01")))


def _fecha_venta_sql(alias="pe"):
    """Expresion fecha de venta en la zona comercial.

    Ambas columnas son TIMESTAMPTZ en el esquema real; AT TIME ZONE devuelve
    la fecha/hora local que se usa para todos los filtros de negocio.
    """
    return (
        f"(COALESCE({alias}.fecha_confirmacion, {alias}.fecha_creacion) "
        f"AT TIME ZONE '{ZONA_NEGOCIO}')"
    )


def _periodo(periodo):
    """Valida y convierte un periodo a fechas locales inclusivas."""
    fecha_actual = _ejecutar(
        "SELECT (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date"
    )
    if not fecha_actual:
        return None, {"error": "consulta_no_disponible"}
    hoy = fecha_actual[0][0]
    if isinstance(periodo, str):
        if periodo == "hoy":
            return (hoy, hoy), None
        if periodo == "semana":
            return (hoy - timedelta(days=hoy.weekday()), hoy), None
        if periodo == "mes":
            return (hoy.replace(day=1), hoy), None
        if periodo == "mes_anterior":
            inicio_mes = hoy.replace(day=1)
            fin_anterior = inicio_mes - timedelta(days=1)
            return (fin_anterior.replace(day=1), fin_anterior), None
        return None, _error_parametro("periodo debe ser hoy, semana, mes, mes_anterior o un rango")
    if isinstance(periodo, dict) and set(periodo) == {"desde", "hasta"}:
        try:
            desde = date.fromisoformat(periodo["desde"])
            hasta = date.fromisoformat(periodo["hasta"])
        except (TypeError, ValueError):
            return None, _error_parametro("desde y hasta deben tener formato YYYY-MM-DD")
        if desde > hasta:
            return None, _error_parametro("desde no puede ser mayor que hasta")
        return (desde, hasta), None
    return None, _error_parametro("periodo debe ser hoy, semana, mes, mes_anterior o un rango")


def _con_limite(resultado, total):
    respuesta = {"resultados": resultado}
    if total > LIMITE_FILAS:
        respuesta["mensaje"] = "mostrando los primeros 50"
    return respuesta


def _ejecutar(consulta, parametros=()):
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(consulta, parametros)
            return cursor.fetchall()
    except (ConnectionError, psycopg2.Error):
        return None
    finally:
        if conexion is not None:
            conexion.close()


def _resolver_vendedor(contexto, vendedor_id, vendedor_texto):
    """Resuelve un vendedor por id o nombre sin adivinar coincidencias."""
    if vendedor_id is not None and not _es_id_valido(vendedor_id):
        return None, _error_parametro("vendedor_id debe ser un entero positivo")
    if vendedor_texto is not None and (
        not isinstance(vendedor_texto, str) or not vendedor_texto.strip()
    ):
        return None, _error_parametro("vendedor_texto debe ser una cadena no vacia")
    if vendedor_id is not None and vendedor_texto is not None:
        return None, _error_parametro("use vendedor_id o vendedor_texto, no ambos")

    vendedores = _ejecutar(
        """
        SELECT id, nombre FROM usuarios
        WHERE rol = 'VENDEDOR' AND activo = TRUE
        ORDER BY nombre ASC, id ASC
        """
    )
    if vendedores is None:
        return None, {"error": "consulta_no_disponible"}

    if contexto["rol"] == ROL_VENDEDOR:
        if vendedor_id is not None and vendedor_id != contexto["id"]:
            return None, _error_permiso()
        if vendedor_texto is not None:
            propios = [fila for fila in vendedores if fila[0] == contexto["id"]]
            if not any(_coincide_texto(vendedor_texto, fila[1]) for fila in propios):
                if any(_coincide_texto(vendedor_texto, fila[1]) for fila in vendedores):
                    return None, _error_permiso()
                return None, _error_no_encontrado(
                    "vendedor", vendedor_texto, vendedores, lambda fila: fila[1],
                    [fila[1] for fila in vendedores[:5]],
                )
        return contexto["id"], None

    if vendedor_texto is None:
        return vendedor_id, None
    filas = [fila for fila in vendedores if _coincide_texto(vendedor_texto, fila[1])]
    if not filas:
        return None, _error_no_encontrado(
            "vendedor", vendedor_texto, vendedores, lambda fila: fila[1],
            [fila[1] for fila in vendedores[:5]],
        )
    if len(filas) > 1:
        respuesta = _con_limite(
            [{"vendedor_id": fila[0], "vendedor": fila[1]} for fila in filas[:LIMITE_FILAS]],
            len(filas),
        )
        respuesta["coincidencias"] = respuesta.pop("resultados")
        return None, respuesta
    return filas[0][0], None


def _resolver_cliente(contexto, texto):
    if not isinstance(texto, str) or not texto.strip():
        return None, _error_parametro("texto debe ser una cadena no vacia")
    if contexto["rol"] == ROL_VENDEDOR:
        candidatos = _ejecutar(
            """
            SELECT c.id, c.nombre_negocio, c.representante, c.direccion
            FROM clientes AS c
            INNER JOIN asignaciones_clientes AS ac
                    ON ac.cliente_id = c.id AND ac.activo = TRUE
            WHERE c.activo = TRUE AND ac.vendedor_id = %s
            ORDER BY c.nombre_negocio ASC, c.id ASC
            """,
            (contexto["id"],),
        )
    else:
        candidatos = _ejecutar(
            """
            SELECT id, nombre_negocio, representante, direccion
            FROM clientes WHERE activo = TRUE
            ORDER BY nombre_negocio ASC, id ASC
            """
        )
    if candidatos is None:
        return None, {"error": "consulta_no_disponible"}
    coincidencias = [
        fila for fila in candidatos if _coincide_texto(texto, fila[1], fila[2])
    ]
    if not coincidencias:
        return None, _error_no_encontrado(
            "cliente", texto, candidatos, lambda fila: fila[1]
        )
    if len(coincidencias) > 1:
        return None, {
            "coincidencias": [
                {
                    "cliente_id": fila[0], "nombre_negocio": fila[1],
                    "representante": fila[2], "direccion": fila[3],
                }
                for fila in coincidencias[:LIMITE_FILAS]
            ]
        }
    return coincidencias[0], None


def _resolver_producto(texto):
    if not isinstance(texto, str) or not texto.strip():
        return None, _error_parametro("texto debe ser una cadena no vacia")
    candidatos = _ejecutar(
        """
        SELECT producto_id, codigo, nombre FROM v_productos_stock
        WHERE activo = TRUE
        ORDER BY nombre ASC, producto_id ASC
        """
    )
    if candidatos is None:
        return None, {"error": "consulta_no_disponible"}
    coincidencias = [fila for fila in candidatos if _coincide_texto(texto, fila[1], fila[2])]
    if not coincidencias:
        return None, _error_no_encontrado(
            "producto", texto, candidatos, lambda fila: fila[2]
        )
    if len(coincidencias) > 1:
        return None, {
            "coincidencias": [
                {"producto_id": fila[0], "codigo": fila[1], "nombre": fila[2]}
                for fila in coincidencias[:LIMITE_FILAS]
            ]
        }
    return coincidencias[0][0], None


def ventas_por_vendedor(ctx, periodo, vendedor_id=None, vendedor_texto=None):
    """Devuelve ventas confirmadas agrupadas por vendedor."""
    contexto, error = _normalizar_ctx(ctx)
    if error:
        return error
    fechas, error = _periodo(periodo)
    if error:
        return error
    vendedor_id, error = _resolver_vendedor(contexto, vendedor_id, vendedor_texto)
    if error:
        return error

    condiciones = ["u.rol = 'VENDEDOR'", "u.activo = TRUE"]
    parametros = [list(ESTADOS_VENTA), fechas[0], fechas[1]]
    if vendedor_id is not None:
        condiciones.append("u.id = %s")
        parametros.append(vendedor_id)
    where = " AND ".join(condiciones)
    consulta = f"""
        SELECT u.id, u.nombre, COALESCE(SUM(pe.total), 0), COUNT(pe.id),
               COALESCE(AVG(pe.total), 0)
        FROM usuarios AS u
        LEFT JOIN pedidos AS pe ON pe.vendedor_id = u.id
            AND pe.estado = ANY(%s)
            AND {_fecha_venta_sql()}::date BETWEEN %s AND %s
        WHERE {where}
        GROUP BY u.id, u.nombre
        ORDER BY COALESCE(SUM(pe.total), 0) DESC, u.nombre ASC
        LIMIT %s
    """
    filas = _ejecutar(consulta, [*parametros, LIMITE_FILAS + 1])
    if filas is None:
        return {"error": "consulta_no_disponible"}
    resultado = [
        {
            "vendedor_id": fila[0], "vendedor": fila[1],
            "total_vendido": _numero_soles(fila[2]), "cantidad_pedidos": fila[3],
            "ticket_promedio": _numero_soles(fila[4]),
        }
        for fila in filas[:LIMITE_FILAS]
    ]
    return _con_limite(resultado, len(filas))


def ventas_por_cliente(ctx, periodo, cliente_id=None, texto=None):
    """Devuelve ventas confirmadas por cliente dentro del alcance del rol."""
    contexto, error = _normalizar_ctx(ctx)
    if error:
        return error
    fechas, error = _periodo(periodo)
    if error:
        return error
    if cliente_id is not None and not _es_id_valido(cliente_id):
        return _error_parametro("cliente_id debe ser un entero positivo")
    if texto is not None and (not isinstance(texto, str) or not texto.strip()):
        return _error_parametro("texto debe ser una cadena no vacia")
    if cliente_id is not None and texto is not None:
        return _error_parametro("use cliente_id o texto, no ambos")

    alcance = ""
    parametros_alcance = []
    if contexto["rol"] == ROL_VENDEDOR:
        alcance = """
            AND pe.vendedor_id = %s
            AND EXISTS (
                SELECT 1 FROM asignaciones_clientes AS ac
                WHERE ac.cliente_id = pe.cliente_id
                  AND ac.vendedor_id = %s AND ac.activo = TRUE
            )
        """
        parametros_alcance = [contexto["id"], contexto["id"]]

    if texto is not None:
        cliente, error = _resolver_cliente(contexto, texto)
        if error:
            return error
        cliente_id = cliente[0]

    condiciones = ["c.activo = TRUE"]
    parametros = [list(ESTADOS_VENTA), fechas[0], fechas[1]]
    if cliente_id is not None:
        condiciones.append("pe.cliente_id = %s")
        parametros.append(cliente_id)
    where = " AND ".join(condiciones)
    consulta = f"""
        SELECT c.id, c.nombre_negocio, COALESCE(SUM(pe.total), 0), COUNT(pe.id),
               COALESCE(AVG(pe.total), 0)
        FROM clientes AS c
        LEFT JOIN pedidos AS pe ON pe.cliente_id = c.id
            AND pe.estado = ANY(%s)
            AND {_fecha_venta_sql()}::date BETWEEN %s AND %s
        WHERE {where} {alcance}
        GROUP BY c.id, c.nombre_negocio
        ORDER BY COALESCE(SUM(pe.total), 0) DESC, c.nombre_negocio ASC
        LIMIT %s
    """
    filas = _ejecutar(consulta, [*parametros, *parametros_alcance, LIMITE_FILAS + 1])
    if filas is None:
        return {"error": "consulta_no_disponible"}
    return _con_limite([
        {
            "cliente_id": fila[0], "cliente": fila[1],
            "total_vendido": _numero_soles(fila[2]), "cantidad_pedidos": fila[3],
            "ticket_promedio": _numero_soles(fila[4]),
        }
        for fila in filas[:LIMITE_FILAS]
    ], len(filas))


def estado_de_pedido(ctx, pedido_id):
    """Devuelve un pedido, sus líneas y los lotes de salida autorizados."""
    contexto, error = _normalizar_ctx(ctx)
    if error:
        return error
    if not _es_id_valido(pedido_id):
        return _error_parametro("pedido_id debe ser un entero positivo")
    fila_pedido = _ejecutar(
        """
        SELECT pe.id, pe.estado, c.id, c.nombre_negocio, u.id, u.nombre, pe.total,
               (COALESCE(pe.fecha_confirmacion, pe.fecha_creacion) AT TIME ZONE 'America/Lima')
        FROM pedidos AS pe
        INNER JOIN clientes AS c ON c.id = pe.cliente_id
        INNER JOIN usuarios AS u ON u.id = pe.vendedor_id
        WHERE pe.id = %s
        """,
        (pedido_id,),
    )
    if fila_pedido is None:
        return {"error": "consulta_no_disponible"}
    if not fila_pedido:
        return {"error": "no_encontrado"}
    pedido = fila_pedido[0]
    if contexto["rol"] == ROL_VENDEDOR and pedido[4] != contexto["id"]:
        return _error_permiso()

    detalles = _ejecutar(
        """
        SELECT dp.id, p.id, p.codigo, p.nombre, pr.id, pr.codigo, pr.nombre,
               dp.cantidad, dp.cantidad_base
        FROM detalle_pedidos AS dp
        INNER JOIN productos AS p ON p.id = dp.producto_id
        INNER JOIN presentaciones AS pr ON pr.id = dp.presentacion_id
        WHERE dp.pedido_id = %s
        ORDER BY dp.id
        """,
        (pedido_id,),
    )
    lotes = _ejecutar(
        """
        SELECT dpl.detalle_pedido_id, l.id, l.codigo_lote, l.fecha_vencimiento,
               dpl.cantidad_base, ms.tipo, ms.cantidad_base
        FROM detalle_pedido_lotes AS dpl
        INNER JOIN lotes AS l ON l.id = dpl.lote_id
        LEFT JOIN movimientos_stock AS ms
               ON ms.pedido_id = %s AND ms.lote_id = dpl.lote_id
        WHERE dpl.detalle_pedido_id IN (
            SELECT id FROM detalle_pedidos WHERE pedido_id = %s
        )
        ORDER BY dpl.detalle_pedido_id, l.fecha_vencimiento, l.id, ms.id
        """,
        (pedido_id, pedido_id),
    )
    if detalles is None or lotes is None:
        return {"error": "consulta_no_disponible"}
    lotes_por_detalle = {}
    for detalle_id, lote_id, codigo_lote, vencimiento, cantidad, tipo, movimiento in lotes:
        lotes_por_detalle.setdefault(detalle_id, []).append({
            "lote_id": lote_id, "codigo_lote": codigo_lote or f"Lote #{lote_id}",
            "fecha_vencimiento": vencimiento.isoformat() if vencimiento else None,
            "cantidad_base": cantidad, "movimiento_tipo": tipo,
            "movimiento_cantidad_base": movimiento,
        })
    return {
        "pedido_id": pedido[0], "estado": pedido[1],
        "cliente": {"id": pedido[2], "nombre_negocio": pedido[3]},
        "vendedor": {"id": pedido[4], "nombre": pedido[5]},
        "total": _numero_soles(pedido[6]), "fecha": pedido[7].isoformat(),
        "detalle": [
            {
                "detalle_id": fila[0],
                "producto": {"id": fila[1], "codigo": fila[2], "nombre": fila[3]},
                "presentacion": {"id": fila[4], "codigo": fila[5], "nombre": fila[6]},
                "cantidad": fila[7], "cantidad_base": fila[8],
                "lotes": lotes_por_detalle.get(fila[0], []),
            }
            for fila in detalles
        ],
    }


def stock_de_producto(ctx, texto=None, producto_id=None):
    """Consulta stock por lotes y lo expresa con la regla comercial existente."""
    contexto, error = _normalizar_ctx(ctx, permite_secretaria=True)
    if error:
        return error
    if producto_id is not None and not _es_id_valido(producto_id):
        return _error_parametro("producto_id debe ser un entero positivo")
    if texto is not None and (not isinstance(texto, str) or not texto.strip()):
        return _error_parametro("texto debe ser una cadena no vacia")
    if producto_id is not None and texto is not None:
        return _error_parametro("use producto_id o texto, no ambos")

    condicion = ""
    parametros = []
    if producto_id is not None:
        condicion = "WHERE v.producto_id = %s"
        parametros.append(producto_id)
    elif texto is not None:
        producto_id, error = _resolver_producto(texto)
        if error:
            return error
        condicion = "WHERE v.producto_id = %s"
        parametros.append(producto_id)
    filas = _ejecutar(
        f"""
        SELECT v.producto_id, v.codigo, v.nombre, v.activo, v.estado,
               v.stock_total_base
        FROM v_productos_stock AS v
        {condicion}
        ORDER BY v.nombre ASC, v.producto_id ASC
        LIMIT %s
        """,
        [*parametros, LIMITE_FILAS + 1],
    )
    if filas is None:
        return {"error": "consulta_no_disponible"}
    productos = []
    for producto_id_fila, codigo, nombre, activo, estado, stock_total_base in filas[:LIMITE_FILAS]:
        presentaciones = _ejecutar(
            """
            SELECT pp.presentacion_id, pr.codigo, pr.nombre, pp.equivalencia,
                   pp.vendible, pp.activo, pr.es_armada
            FROM producto_presentaciones AS pp
            INNER JOIN presentaciones AS pr ON pr.id = pp.presentacion_id
            WHERE pp.producto_id = %s
            ORDER BY pp.equivalencia DESC, pr.orden ASC
            """,
            (producto_id_fila,),
        )
        if presentaciones is None:
            return {"error": "consulta_no_disponible"}
        cadena = [
            {
                "presentacion_id": fila[0], "codigo": fila[1], "nombre": fila[2],
                "equivalencia": fila[3], "vendible": fila[4], "activo": fila[5],
                "es_armada": fila[6],
            }
            for fila in presentaciones
        ]
        productos.append({
            "producto_id": producto_id_fila, "codigo": codigo, "nombre": nombre,
            "activo": activo, "estado": estado, "stock_base": stock_total_base,
            "stock_comercial": calcular_stock_comercial(stock_total_base, cadena)["texto"],
        })
    return _con_limite(productos, len(filas))


def clientes_de_vendedor(ctx, vendedor_id=None, vendedor_texto=None):
    """Lista clientes asignados y sus ventas mensuales según el rol."""
    contexto, error = _normalizar_ctx(ctx)
    if error:
        return error
    vendedor_id, error = _resolver_vendedor(contexto, vendedor_id, vendedor_texto)
    if error:
        return error
    if vendedor_id is None:
        return _error_parametro("vendedor_id es obligatorio para GERENTE o ADMIN")

    fecha_local = _fecha_venta_sql("pe")
    filas = _ejecutar(
        f"""
        SELECT c.id, c.nombre_negocio, c.representante,
               ultimo.id, ultimo.estado, ultimo.total, ultimo.fecha_venta,
               COALESCE(SUM(pe.total) FILTER (
                   WHERE pe.estado = ANY(%s)
                     AND date_trunc('month', {fecha_local}) = date_trunc(
                         'month', CURRENT_TIMESTAMP AT TIME ZONE '{ZONA_NEGOCIO}'
                     )
               ), 0)
        FROM asignaciones_clientes AS ac
        INNER JOIN clientes AS c ON c.id = ac.cliente_id
        LEFT JOIN LATERAL (
            SELECT pe.id, pe.estado, pe.total, {fecha_local} AS fecha_venta
            FROM pedidos AS pe
            WHERE pe.cliente_id = c.id AND pe.vendedor_id = ac.vendedor_id
            ORDER BY COALESCE(pe.fecha_confirmacion, pe.fecha_creacion) DESC, pe.id DESC
            LIMIT 1
        ) AS ultimo ON TRUE
        LEFT JOIN pedidos AS pe ON pe.cliente_id = c.id AND pe.vendedor_id = ac.vendedor_id
        WHERE ac.vendedor_id = %s AND ac.activo = TRUE
        GROUP BY c.id, c.nombre_negocio, c.representante,
                 ultimo.id, ultimo.estado, ultimo.total, ultimo.fecha_venta
        ORDER BY c.nombre_negocio ASC, c.id ASC
        LIMIT %s
        """,
        [list(ESTADOS_VENTA), vendedor_id, LIMITE_FILAS + 1],
    )
    if filas is None:
        return {"error": "consulta_no_disponible"}
    return _con_limite([
        {
            "cliente_id": fila[0], "nombre_negocio": fila[1], "representante": fila[2],
            "ultimo_pedido": (
                {
                    "pedido_id": fila[3], "estado": fila[4],
                    "total": _numero_soles(fila[5]),
                    "fecha": fila[6].isoformat(),
                }
                if fila[3] is not None else None
            ),
            "total_vendido_mes": _numero_soles(fila[7]),
        }
        for fila in filas[:LIMITE_FILAS]
    ], len(filas))


def resumen_general(ctx, periodo):
    """Resume informacion comercial global para GERENTE y ADMIN."""
    contexto, error = _normalizar_ctx(ctx)
    if error:
        return error
    if contexto["rol"] not in ROLES_TOTALES:
        return _error_permiso()
    fechas, error = _periodo(periodo)
    if error:
        return error

    resumen = _ejecutar(
        """
        SELECT
            (SELECT COUNT(*) FROM usuarios WHERE rol = 'VENDEDOR' AND activo = TRUE),
            COALESCE((
                SELECT array_agg(nombre ORDER BY nombre, id)
                FROM usuarios WHERE rol = 'VENDEDOR' AND activo = TRUE
            ), ARRAY[]::text[]),
            (SELECT COUNT(*) FROM clientes WHERE activo = TRUE),
            (SELECT COUNT(*) FROM productos WHERE activo = TRUE),
            COALESCE((
                SELECT SUM(total) FROM pedidos AS pe
                WHERE pe.estado = ANY(%s)
                  AND (COALESCE(pe.fecha_confirmacion, pe.fecha_creacion)
                       AT TIME ZONE 'America/Lima')::date BETWEEN %s AND %s
            ), 0)
        """,
        (list(ESTADOS_VENTA), fechas[0], fechas[1]),
    )
    estados = _ejecutar(
        """
        SELECT estado, COUNT(*)
        FROM pedidos AS pe
        WHERE (COALESCE(pe.fecha_confirmacion, pe.fecha_creacion)
               AT TIME ZONE 'America/Lima')::date BETWEEN %s AND %s
        GROUP BY estado
        ORDER BY estado
        """,
        fechas,
    )
    if resumen is None or estados is None:
        return {"error": "consulta_no_disponible"}
    vendedores, nombres, clientes, productos, total = resumen[0]
    return {
        "periodo": {"desde": fechas[0].isoformat(), "hasta": fechas[1].isoformat()},
        "vendedores_activos": {"cantidad": vendedores, "nombres": nombres},
        "clientes_activos": clientes,
        "pedidos_por_estado": {estado: cantidad for estado, cantidad in estados},
        "total_vendido": _numero_soles(total),
        "productos_activos": productos,
    }


def equipo_de_trabajo(ctx, rol=None, texto=None):
    """Consulta el equipo sin exponer credenciales ni datos no solicitados."""
    contexto, error = _normalizar_ctx(ctx)
    if error or contexto["rol"] not in ROLES_TOTALES:
        return _error_permiso()
    if rol is not None and (not isinstance(rol, str) or not rol.strip()):
        return _error_parametro("rol debe ser una cadena no vacia")
    if texto is not None and (not isinstance(texto, str) or not texto.strip()):
        return _error_parametro("texto debe ser una cadena no vacia")

    rol_normalizado = rol.strip().upper() if isinstance(rol, str) else None
    filas = _ejecutar("""
        SELECT id, nombre, rol, activo, creado_en AT TIME ZONE 'America/Lima'
        FROM usuarios
        WHERE (%s IS NULL OR rol = %s)
        ORDER BY rol ASC, nombre ASC, id ASC
        LIMIT %s
        """, (rol_normalizado, rol_normalizado, LIMITE_FILAS + 1))
    conteos = _ejecutar(
        "SELECT rol, COUNT(*) FROM usuarios GROUP BY rol ORDER BY rol ASC"
    )
    if filas is None or conteos is None:
        return {"error": "consulta_no_disponible"}
    if texto is not None:
        filas = [fila for fila in filas if _coincide_texto(texto, fila[1], fila[2])]
    return {
        **_con_limite([
            {
                "nombre": fila[1], "rol": fila[2], "activo": fila[3],
                "fecha_alta": fila[4].date().isoformat() if fila[4] else None,
            }
            for fila in filas[:LIMITE_FILAS]
        ], len(filas)),
        "personas_por_rol": {fila[0]: fila[1] for fila in conteos},
    }


def ficha_cliente(ctx, texto=None, cliente_id=None):
    """Devuelve una ficha comercial de cliente dentro del alcance del rol."""
    contexto, error = _normalizar_ctx(ctx)
    if error:
        return error
    if cliente_id is not None and not _es_id_valido(cliente_id):
        return _error_parametro("cliente_id debe ser un entero positivo")
    if texto is not None and (not isinstance(texto, str) or not texto.strip()):
        return _error_parametro("texto debe ser una cadena no vacia")
    if cliente_id is not None and texto is not None:
        return _error_parametro("use cliente_id o texto, no ambos")
    if cliente_id is None and texto is None:
        return _error_parametro("indique texto o cliente_id")
    if texto is not None:
        cliente, error = _resolver_cliente(contexto, texto)
        if error:
            return error
        cliente_id = cliente[0]

    alcance = ""
    parametros = [cliente_id]
    if contexto["rol"] == ROL_VENDEDOR:
        alcance = """
            AND EXISTS (
                SELECT 1 FROM asignaciones_clientes AS propio
                WHERE propio.cliente_id = c.id
                  AND propio.vendedor_id = %s AND propio.activo = TRUE
            )
        """
        parametros.append(contexto["id"])
    fila = _ejecutar(f"""
        SELECT c.id, c.nombre_negocio, c.representante, c.telefono, c.direccion, c.ruta,
               c.activo, ac.dia_visita, v.id, v.nombre
        FROM clientes AS c
        LEFT JOIN LATERAL (
            SELECT cliente_id, vendedor_id, dia_visita
            FROM asignaciones_clientes
            WHERE cliente_id = c.id AND activo = TRUE
            ORDER BY fecha_inicio DESC NULLS LAST, id DESC
            LIMIT 1
        ) AS ac ON TRUE
        LEFT JOIN usuarios AS v ON v.id = ac.vendedor_id
        WHERE c.id = %s {alcance}
        """, parametros)
    if fila is None:
        return {"error": "consulta_no_disponible"}
    if not fila:
        return _error_permiso() if contexto["rol"] == ROL_VENDEDOR else {"error": "no_encontrado"}
    cliente = fila[0]

    filtro_vendedor = ""
    parametros_pedido = [cliente_id]
    if contexto["rol"] == ROL_VENDEDOR:
        filtro_vendedor = " AND vendedor_id = %s"
        parametros_pedido.append(contexto["id"])
    ultimo = _ejecutar(f"""
        SELECT id, total,
               (COALESCE(fecha_confirmacion, fecha_creacion) AT TIME ZONE '{ZONA_NEGOCIO}')
        FROM pedidos WHERE cliente_id = %s {filtro_vendedor}
        ORDER BY COALESCE(fecha_confirmacion, fecha_creacion) DESC, id DESC LIMIT 1
        """, parametros_pedido)
    fechas, error = _periodo("mes")
    if error:
        return error
    venta = _ejecutar(f"""
        SELECT COALESCE(SUM(total), 0)
        FROM pedidos
        WHERE cliente_id = %s {filtro_vendedor}
          AND estado = ANY(%s)
          AND {_fecha_venta_sql('pedidos')}::date BETWEEN %s AND %s
        """, [*parametros_pedido, list(ESTADOS_VENTA), fechas[0], fechas[1]])
    if ultimo is None or venta is None:
        return {"error": "consulta_no_disponible"}
    return {
        "cliente_id": cliente[0], "nombre_negocio": cliente[1],
        "representante": cliente[2], "telefono": cliente[3], "direccion": cliente[4],
        "ruta": cliente[5], "activo": cliente[6],
        "asignacion_activa": {
            "dia_visita": cliente[7],
            "vendedor": {"id": cliente[8], "nombre": cliente[9]} if cliente[8] else None,
        },
        "ultimo_pedido": (
            {"pedido_id": ultimo[0][0], "total": _numero_soles(ultimo[0][1]),
             "fecha": ultimo[0][2].isoformat() if ultimo[0][2] else None}
            if ultimo else None
        ),
        "venta_mes": _numero_soles(venta[0][0]),
    }


def proveedores_con_ingresos(ctx, texto=None):
    """Lista proveedores presentes en ingresos, sin inventar un directorio comercial."""
    contexto, error = _normalizar_ctx(ctx, permite_secretaria=True)
    if error or contexto["rol"] == ROL_VENDEDOR:
        return _error_permiso()
    if texto is not None and (not isinstance(texto, str) or not texto.strip()):
        return _error_parametro("texto debe ser una cadena no vacia")
    filas = _ejecutar("""
        SELECT proveedor, COUNT(*), MAX(fecha_ingreso)
        FROM ingresos_mercaderia
        WHERE proveedor IS NOT NULL AND BTRIM(proveedor) <> ''
        GROUP BY proveedor
        ORDER BY proveedor ASC
        LIMIT %s
        """, (LIMITE_FILAS + 1,))
    if filas is None:
        return {"error": "consulta_no_disponible"}
    if texto is not None:
        filas = [fila for fila in filas if _coincide_texto(texto, fila[0])]
    return {
        **_con_limite([
            {"proveedor": fila[0], "cantidad_ingresos": fila[1],
             "fecha_ultimo_ingreso": fila[2].isoformat() if fila[2] else None}
            for fila in filas[:LIMITE_FILAS]
        ], len(filas)),
        "nota": "no hay un directorio de proveedores; solo se listan los que figuran en ingresos",
    }


def repartidores_y_entregas(ctx, texto=None):
    """Resume repartidores activos y sus entregas, sin inferir vendedores asignados."""
    contexto, error = _normalizar_ctx(ctx)
    if error or contexto["rol"] not in ROLES_TOTALES:
        return _error_permiso()
    if texto is not None and (not isinstance(texto, str) or not texto.strip()):
        return _error_parametro("texto debe ser una cadena no vacia")
    repartidores = _ejecutar("""
        SELECT id, nombre FROM usuarios
        WHERE rol = 'REPARTIDOR' AND activo = TRUE
        ORDER BY nombre ASC, id ASC LIMIT %s
        """, (LIMITE_FILAS + 1,))
    if repartidores is None:
        return {"error": "consulta_no_disponible"}
    if texto is not None:
        repartidores = [fila for fila in repartidores if _coincide_texto(texto, fila[1])]
    ids = [fila[0] for fila in repartidores[:LIMITE_FILAS]]
    entregas = _ejecutar("""
        SELECT repartidor_id, estado, COUNT(*)
        FROM entregas WHERE repartidor_id = ANY(%s)
        GROUP BY repartidor_id, estado
        """, (ids,)) if ids else []
    if entregas is None:
        return {"error": "consulta_no_disponible"}
    por_repartidor = {}
    for repartidor_id, estado, cantidad in entregas:
        por_repartidor.setdefault(repartidor_id, {})[estado or "SIN_ESTADO"] = cantidad
    respuesta = _con_limite([
        {"repartidor_id": fila[0], "nombre": fila[1],
         "entregas_por_estado": por_repartidor.get(fila[0], {})}
        for fila in repartidores[:LIMITE_FILAS]
    ], len(repartidores))
    if not repartidores or not entregas:
        respuesta["nota"] = "no hay entregas registradas o la fase de entregas aun no esta operativa"
    return respuesta
