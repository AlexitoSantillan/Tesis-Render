"""Rutas para ingresos de mercadería y consulta de lotes."""

from datetime import date

import psycopg2
from flask import Blueprint, current_app, jsonify, request

from database import get_connection
from utils.decorators import requiere_rol, requiere_token
from utils.stock_utils import calcular_stock_comercial
from utils.tiempo import ahora_lima


ingresos_bp = Blueprint("ingresos", __name__)
ROLES_GESTION_INGRESOS = ("GERENTE", "ADMIN", "SECRETARIA")


class ErrorValidacionIngreso(Exception):
    """Representa un error de datos que debe devolverse al cliente."""


def respuesta_error_bd(mensaje_log: str):
    """Registra un error de base de datos y devuelve una respuesta uniforme."""
    current_app.logger.exception(mensaje_log)
    return jsonify({"mensaje": "Error interno del servidor"}), 500


def fecha_json(valor):
    """Convierte una fecha o marca de tiempo a una cadena JSON."""
    return valor.isoformat() if valor is not None else None


def es_entero_positivo(valor):
    """Valida que un valor sea un entero positivo y no un booleano."""
    return isinstance(valor, int) and not isinstance(valor, bool) and valor > 0


def leer_fecha_futura(valor):
    """Valida una fecha ISO obligatoria y posterior al día actual."""
    if not isinstance(valor, str) or not valor.strip():
        raise ErrorValidacionIngreso("La fecha de vencimiento es obligatoria")
    try:
        fecha_vencimiento = date.fromisoformat(valor)
    except ValueError as error:
        raise ErrorValidacionIngreso(
            "La fecha de vencimiento debe tener formato YYYY-MM-DD"
        ) from error
    if fecha_vencimiento <= ahora_lima().date():
        raise ErrorValidacionIngreso(
            "La fecha de vencimiento debe ser posterior a la fecha actual"
        )
    return fecha_vencimiento


def leer_fecha_filtro(valor, nombre):
    """Convierte un parámetro opcional de fecha en un objeto date."""
    if valor is None:
        return None
    try:
        return date.fromisoformat(valor)
    except ValueError as error:
        raise ErrorValidacionIngreso(
            f"{nombre} debe tener formato YYYY-MM-DD"
        ) from error


def validar_lineas(datos):
    """Valida y normaliza las líneas recibidas antes de abrir la transacción."""
    lineas = datos.get("lineas")
    if not isinstance(lineas, list) or not lineas:
        raise ErrorValidacionIngreso("Debe enviar al menos una línea de ingreso")

    lineas_normalizadas = []
    for linea in lineas:
        if not isinstance(linea, dict):
            raise ErrorValidacionIngreso("Las líneas de ingreso no son válidas")
        producto_id = linea.get("producto_id")
        presentacion_id = linea.get("presentacion_id")
        cantidad = linea.get("cantidad")
        codigo_lote = linea.get("codigo_lote")
        if (
            not es_entero_positivo(producto_id)
            or not es_entero_positivo(presentacion_id)
            or not es_entero_positivo(cantidad)
            or (codigo_lote is not None and not isinstance(codigo_lote, str))
            or (isinstance(codigo_lote, str) and len(codigo_lote.strip()) > 40)
        ):
            raise ErrorValidacionIngreso("Las líneas de ingreso no son válidas")
        lineas_normalizadas.append(
            {
                "producto_id": producto_id,
                "presentacion_id": presentacion_id,
                "cantidad": cantidad,
                "fecha_vencimiento": leer_fecha_futura(
                    linea.get("fecha_vencimiento")
                ),
                "codigo_lote": (
                    codigo_lote.strip() if isinstance(codigo_lote, str) else None
                ),
            }
        )
    return lineas_normalizadas


def validar_cabecera(datos):
    """Valida los campos opcionales de la cabecera de ingreso."""
    proveedor = datos.get("proveedor")
    proveedor_id = datos.get("proveedor_id")
    documento_ref = datos.get("documento_ref")
    observaciones = datos.get("observaciones")
    if (
        (proveedor is not None and not isinstance(proveedor, str))
        or (proveedor_id is not None and not es_entero_positivo(proveedor_id))
        or (documento_ref is not None and not isinstance(documento_ref, str))
        or (observaciones is not None and not isinstance(observaciones, str))
        or (isinstance(proveedor, str) and len(proveedor.strip()) > 150)
        or (isinstance(documento_ref, str) and len(documento_ref.strip()) > 40)
    ):
        raise ErrorValidacionIngreso("Los datos de cabecera no son válidos")
    return {
        "proveedor": proveedor.strip() if isinstance(proveedor, str) else None,
        "proveedor_id": proveedor_id,
        "documento_ref": (
            documento_ref.strip() if isinstance(documento_ref, str) else None
        ),
        "observaciones": (
            observaciones.strip() if isinstance(observaciones, str) else None
        ),
    }


def validar_producto_y_presentacion(cursor, producto_id, presentacion_id):
    """Verifica que el producto activo tenga activa la presentación recibida."""
    cursor.execute(
        "SELECT activo FROM productos WHERE id = %s",
        (producto_id,),
    )
    fila_producto = cursor.fetchone()
    if fila_producto is None:
        raise ErrorValidacionIngreso(f"El producto {producto_id} no existe")
    if not fila_producto[0]:
        raise ErrorValidacionIngreso(f"El producto {producto_id} está inactivo")

    cursor.execute(
        """
        SELECT 1
        FROM producto_presentaciones
        WHERE producto_id = %s AND presentacion_id = %s AND activo = TRUE
        """,
        (producto_id, presentacion_id),
    )
    if cursor.fetchone() is None:
        raise ErrorValidacionIngreso(
            "La presentación indicada no pertenece al producto o está inactiva"
        )


def obtener_stock_producto(cursor, producto_id):
    """Obtiene el stock oficial calculado por la vista de inventario."""
    cursor.execute(
        """
        SELECT producto_id, codigo, nombre, stock_total_base,
               stock_vendible_base, stock_vencido_base, estado,
               proximo_vencimiento
        FROM v_productos_stock
        WHERE producto_id = %s
        """,
        (producto_id,),
    )
    fila = cursor.fetchone()
    if fila is None:
        return None
    (
        producto_id,
        codigo,
        nombre,
        stock_total_base,
        stock_vendible_base,
        stock_vencido_base,
        estado,
        proximo_vencimiento,
    ) = fila
    return {
        "producto_id": producto_id,
        "codigo": codigo,
        "nombre": nombre,
        "stock_total_base": stock_total_base,
        "stock_vendible_base": stock_vendible_base,
        "stock_vencido_base": stock_vencido_base,
        "estado": estado,
        "proximo_vencimiento": fecha_json(proximo_vencimiento),
    }


def obtener_presentaciones_comerciales(cursor, producto_id):
    """Obtiene la configuración necesaria para mostrar stock comercial."""
    cursor.execute(
        """
        SELECT pp.presentacion_id, pr.codigo, pr.nombre, pp.equivalencia,
               pp.precio, pp.vendible, pp.activo, pr.es_armada
        FROM producto_presentaciones AS pp
        INNER JOIN presentaciones AS pr ON pr.id = pp.presentacion_id
        WHERE pp.producto_id = %s
        """,
        (producto_id,),
    )
    return [
        {
            "presentacion_id": presentacion_id,
            "codigo": codigo,
            "nombre": nombre,
            "equivalencia": equivalencia,
            "precio": precio,
            "vendible": vendible,
            "activo": activo,
            "es_armada": es_armada,
        }
        for (
            presentacion_id,
            codigo,
            nombre,
            equivalencia,
            precio,
            vendible,
            activo,
            es_armada,
        ) in cursor.fetchall()
    ]


def convertir_ingreso_resumen(fila):
    """Convierte una fila de cabecera de ingreso para JSON."""
    (
        ingreso_id,
        proveedor,
        proveedor_id,
        documento_ref,
        fecha_ingreso,
        usuario_id,
        usuario_nombre,
        observaciones,
        creado_en,
        cantidad_lineas,
        cantidad_base_total,
    ) = fila
    return {
        "id": ingreso_id,
        "proveedor": proveedor,
        "proveedor_id": proveedor_id,
        "documento_ref": documento_ref,
        "fecha_ingreso": fecha_json(fecha_ingreso),
        "usuario_id": usuario_id,
        "usuario_nombre": usuario_nombre,
        "observaciones": observaciones,
        "creado_en": fecha_json(creado_en),
        "cantidad_lineas": cantidad_lineas,
        "cantidad_base_total": cantidad_base_total,
    }


def obtener_resumen_comercial_ingreso(cursor, ingreso_id):
    """Agrupa las líneas de un ingreso con cantidades comerciales legibles."""
    cursor.execute(
        """
        SELECT idet.producto_id, p.codigo, p.nombre,
               SUM(idet.cantidad_base)
        FROM ingreso_detalles AS idet
        INNER JOIN productos AS p ON p.id = idet.producto_id
        WHERE idet.ingreso_id = %s
        GROUP BY idet.producto_id, p.codigo, p.nombre
        ORDER BY p.nombre, p.codigo
        """,
        (ingreso_id,),
    )
    resumen = []
    for producto_id, codigo, nombre, cantidad_base in cursor.fetchall():
        presentaciones = obtener_presentaciones_comerciales(cursor, producto_id)
        resumen.append(
            {
                "producto_id": producto_id,
                "producto_codigo": codigo,
                "producto_nombre": nombre,
                "cantidad_comercial": calcular_stock_comercial(
                    cantidad_base, presentaciones
                ),
            }
        )
    return resumen


@ingresos_bp.post("/api/ingresos")
@requiere_token
@requiere_rol(*ROLES_GESTION_INGRESOS)
def crear_ingreso():
    """Registra una cabecera y líneas; los triggers crean lote y movimiento."""
    cuerpo = request.get_json(silent=True) or {}
    try:
        cabecera = validar_cabecera(cuerpo)
        lineas = validar_lineas(cuerpo)
    except ErrorValidacionIngreso as error:
        return jsonify({"mensaje": str(error)}), 400

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            for linea in lineas:
                validar_producto_y_presentacion(
                    cursor, linea["producto_id"], linea["presentacion_id"]
                )

            if cabecera["proveedor_id"] is not None:
                cursor.execute(
                    "SELECT razon_social FROM proveedores WHERE id = %s AND activo = TRUE",
                    (cabecera["proveedor_id"],),
                )
                proveedor_catalogo = cursor.fetchone()
                if proveedor_catalogo is None:
                    raise ErrorValidacionIngreso("El proveedor indicado no existe o está inactivo")
                if not cabecera["proveedor"]:
                    cabecera["proveedor"] = proveedor_catalogo[0]

            cursor.execute(
                """
                INSERT INTO ingresos_mercaderia (
                    proveedor, proveedor_id, documento_ref, usuario_id, observaciones
                ) VALUES (%s, %s, %s, %s, %s)
                RETURNING id, fecha_ingreso, creado_en
                """,
                (
                    cabecera["proveedor"],
                    cabecera["proveedor_id"],
                    cabecera["documento_ref"],
                    request.usuario_actual["usuario_id"],
                    cabecera["observaciones"],
                ),
            )
            ingreso_id, fecha_ingreso, creado_en = cursor.fetchone()
            lineas_creadas = []
            productos_afectados = set()
            for linea in lineas:
                cursor.execute(
                    """
                    INSERT INTO ingreso_detalles (
                        ingreso_id, producto_id, presentacion_id, cantidad,
                        fecha_vencimiento, codigo_lote
                    ) VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id, equivalencia, cantidad_base
                    """,
                    (
                        ingreso_id,
                        linea["producto_id"],
                        linea["presentacion_id"],
                        linea["cantidad"],
                        linea["fecha_vencimiento"],
                        linea["codigo_lote"],
                    ),
                )
                ingreso_detalle_id, equivalencia, cantidad_base = cursor.fetchone()
                cursor.execute(
                    "SELECT id FROM lotes WHERE ingreso_detalle_id = %s",
                    (ingreso_detalle_id,),
                )
                lote_id = cursor.fetchone()[0]
                lineas_creadas.append(
                    {
                        "id": ingreso_detalle_id,
                        "producto_id": linea["producto_id"],
                        "presentacion_id": linea["presentacion_id"],
                        "cantidad": linea["cantidad"],
                        "equivalencia": equivalencia,
                        "cantidad_base": cantidad_base,
                        "fecha_vencimiento": fecha_json(linea["fecha_vencimiento"]),
                        "codigo_lote": linea["codigo_lote"],
                        "lote_id": lote_id,
                    }
                )
                productos_afectados.add(linea["producto_id"])

            stock_por_producto = [
                obtener_stock_producto(cursor, producto_id)
                for producto_id in sorted(productos_afectados)
            ]
        conexion.commit()
    except ErrorValidacionIngreso as error:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": str(error)}), 400
    except psycopg2.IntegrityError:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": "Los datos del ingreso no cumplen las restricciones"}), 400
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al registrar el ingreso")
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify(
        {
            "id": ingreso_id,
            "proveedor": cabecera["proveedor"],
            "proveedor_id": cabecera["proveedor_id"],
            "documento_ref": cabecera["documento_ref"],
            "fecha_ingreso": fecha_json(fecha_ingreso),
            "observaciones": cabecera["observaciones"],
            "creado_en": fecha_json(creado_en),
            "lineas": lineas_creadas,
            "stock_por_producto": stock_por_producto,
        }
    ), 201


@ingresos_bp.get("/api/ingresos")
@requiere_token
@requiere_rol(*ROLES_GESTION_INGRESOS)
def listar_ingresos():
    """Lista ingresos recientes, con filtros opcionales de fecha y producto."""
    try:
        fecha_desde = leer_fecha_filtro(request.args.get("fecha_desde"), "fecha_desde")
        fecha_hasta = leer_fecha_filtro(request.args.get("fecha_hasta"), "fecha_hasta")
        producto_id = request.args.get("producto_id", type=int)
        if request.args.get("producto_id") is not None and not es_entero_positivo(producto_id):
            raise ErrorValidacionIngreso("producto_id debe ser un entero positivo")
        if fecha_desde and fecha_hasta and fecha_desde > fecha_hasta:
            raise ErrorValidacionIngreso("fecha_desde no puede ser posterior a fecha_hasta")
    except ErrorValidacionIngreso as error:
        return jsonify({"mensaje": str(error)}), 400

    condiciones = []
    parametros = []
    if fecha_desde:
        condiciones.append("im.fecha_ingreso >= %s")
        parametros.append(fecha_desde)
    if fecha_hasta:
        condiciones.append("im.fecha_ingreso <= %s")
        parametros.append(fecha_hasta)
    if producto_id:
        condiciones.append(
            "EXISTS (SELECT 1 FROM ingreso_detalles f WHERE f.ingreso_id = im.id AND f.producto_id = %s)"
        )
        parametros.append(producto_id)
    where = f"WHERE {' AND '.join(condiciones)}" if condiciones else ""

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT im.id, COALESCE(p.razon_social, im.proveedor), im.proveedor_id,
                       im.documento_ref, im.fecha_ingreso,
                       im.usuario_id, u.nombre, im.observaciones, im.creado_en,
                       COUNT(idet.id), COALESCE(SUM(idet.cantidad_base), 0)
                FROM ingresos_mercaderia AS im
                INNER JOIN usuarios AS u ON u.id = im.usuario_id
                LEFT JOIN proveedores AS p ON p.id = im.proveedor_id
                LEFT JOIN ingreso_detalles AS idet ON idet.ingreso_id = im.id
                {where}
                GROUP BY im.id, p.razon_social, u.nombre
                ORDER BY im.fecha_ingreso DESC, im.id DESC
                """,
                parametros,
            )
            ingresos = []
            for fila in cursor.fetchall():
                ingreso = convertir_ingreso_resumen(fila)
                ingreso["resumen_comercial"] = obtener_resumen_comercial_ingreso(
                    cursor, ingreso["id"]
                )
                ingresos.append(ingreso)
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al listar los ingresos")
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify(ingresos)


@ingresos_bp.get("/api/ingresos/<int:ingreso_id>")
@requiere_token
@requiere_rol(*ROLES_GESTION_INGRESOS)
def obtener_ingreso(ingreso_id):
    """Devuelve la cabecera de un ingreso y todas sus líneas."""
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT im.id, COALESCE(p.razon_social, im.proveedor), im.proveedor_id,
                       im.documento_ref, im.fecha_ingreso,
                       im.usuario_id, u.nombre, im.observaciones, im.creado_en
                FROM ingresos_mercaderia AS im
                INNER JOIN usuarios AS u ON u.id = im.usuario_id
                LEFT JOIN proveedores AS p ON p.id = im.proveedor_id
                WHERE im.id = %s
                """,
                (ingreso_id,),
            )
            cabecera = cursor.fetchone()
            if cabecera is None:
                return jsonify({"mensaje": "Ingreso no encontrado"}), 404
            (
                _ingreso_id,
                proveedor,
                proveedor_id,
                documento_ref,
                fecha_ingreso,
                usuario_id,
                usuario_nombre,
                observaciones,
                creado_en,
            ) = cabecera
            cursor.execute(
                """
                SELECT idet.id, idet.producto_id, p.codigo, p.nombre,
                       idet.presentacion_id, pr.codigo, pr.nombre,
                       idet.cantidad, idet.equivalencia, idet.cantidad_base,
                       idet.fecha_vencimiento, idet.codigo_lote, l.id,
                       l.cantidad_actual
                FROM ingreso_detalles AS idet
                INNER JOIN productos AS p ON p.id = idet.producto_id
                INNER JOIN presentaciones AS pr ON pr.id = idet.presentacion_id
                INNER JOIN lotes AS l ON l.ingreso_detalle_id = idet.id
                WHERE idet.ingreso_id = %s
                ORDER BY idet.id
                """,
                (ingreso_id,),
            )
            lineas = []
            presentaciones_por_producto = {}
            for (
                detalle_id,
                producto_id,
                producto_codigo,
                producto_nombre,
                presentacion_id,
                presentacion_codigo,
                presentacion_nombre,
                cantidad,
                equivalencia,
                cantidad_base,
                fecha_vencimiento,
                codigo_lote,
                lote_id,
                cantidad_restante,
            ) in cursor.fetchall():
                if producto_id not in presentaciones_por_producto:
                    presentaciones_por_producto[producto_id] = (
                        obtener_presentaciones_comerciales(cursor, producto_id)
                    )
                presentaciones = presentaciones_por_producto[producto_id]
                lineas.append(
                    {
                    "id": detalle_id,
                    "producto_id": producto_id,
                    "producto_codigo": producto_codigo,
                    "producto_nombre": producto_nombre,
                    "presentacion_id": presentacion_id,
                    "presentacion_codigo": presentacion_codigo,
                    "presentacion_nombre": presentacion_nombre,
                    "cantidad": cantidad,
                    "equivalencia": equivalencia,
                    "cantidad_base": cantidad_base,
                    "fecha_vencimiento": fecha_json(fecha_vencimiento),
                    "codigo_lote": codigo_lote,
                    "lote_id": lote_id,
                    "cantidad_restante": cantidad_restante,
                    "cantidad_comercial": calcular_stock_comercial(
                        cantidad_base, presentaciones
                    ),
                    "cantidad_restante_comercial": calcular_stock_comercial(
                        cantidad_restante, presentaciones
                    ),
                }
                )
            resumen_comercial = obtener_resumen_comercial_ingreso(
                cursor, ingreso_id
            )
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al obtener el ingreso")
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify(
        {
            "id": ingreso_id,
            "proveedor": proveedor,
            "proveedor_id": proveedor_id,
            "documento_ref": documento_ref,
            "fecha_ingreso": fecha_json(fecha_ingreso),
            "usuario_id": usuario_id,
            "usuario_nombre": usuario_nombre,
            "observaciones": observaciones,
            "creado_en": fecha_json(creado_en),
            "lineas": lineas,
            "resumen_comercial": resumen_comercial,
        }
    )


@ingresos_bp.get("/api/productos/<int:producto_id>/lotes")
@requiere_token
def listar_lotes_producto(producto_id):
    """Lista lotes de un producto en orden FEFO para cualquier usuario autenticado."""
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                "SELECT id, codigo, nombre FROM productos WHERE id = %s",
                (producto_id,),
            )
            producto = cursor.fetchone()
            if producto is None:
                return jsonify({"mensaje": "Producto no encontrado"}), 404
            presentaciones = obtener_presentaciones_comerciales(cursor, producto_id)
            cursor.execute(
                """
                SELECT l.id, l.ingreso_detalle_id, l.codigo_lote,
                       l.fecha_vencimiento, l.cantidad_inicial, l.cantidad_actual,
                       im.id, im.proveedor, im.documento_ref, im.fecha_ingreso
                FROM lotes AS l
                LEFT JOIN ingreso_detalles AS idet ON idet.id = l.ingreso_detalle_id
                LEFT JOIN ingresos_mercaderia AS im ON im.id = idet.ingreso_id
                WHERE l.producto_id = %s
                ORDER BY l.fecha_vencimiento, l.id
                """,
                (producto_id,),
            )
            lotes = [
                {
                    "id": lote_id,
                    "ingreso_detalle_id": ingreso_detalle_id,
                    "codigo_lote": codigo_lote,
                    "fecha_vencimiento": fecha_json(fecha_vencimiento),
                    "cantidad_inicial": cantidad_inicial,
                    "cantidad_restante": cantidad_actual,
                    "ingreso_id": ingreso_id,
                    "proveedor": proveedor,
                    "documento_ref": documento_ref,
                    "fecha_ingreso": fecha_json(fecha_ingreso),
                    "cantidad_comercial": calcular_stock_comercial(
                        cantidad_actual, presentaciones
                    ),
                }
                for (
                    lote_id,
                    ingreso_detalle_id,
                    codigo_lote,
                    fecha_vencimiento,
                    cantidad_inicial,
                    cantidad_actual,
                    ingreso_id,
                    proveedor,
                    documento_ref,
                    fecha_ingreso,
                ) in cursor.fetchall()
            ]
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al listar los lotes del producto")
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify(
        {
            "producto_id": producto[0],
            "codigo": producto[1],
            "nombre": producto[2],
            "lotes": lotes,
        }
    )
