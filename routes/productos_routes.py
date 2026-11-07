"""Rutas del catálogo de productos, presentaciones y stock por lotes."""

from decimal import Decimal, InvalidOperation

import psycopg2
from flask import Blueprint, current_app, jsonify, request

from database import get_connection
from utils.decorators import requiere_rol, requiere_token
from utils.stock_utils import calcular_stock_comercial, obtener_precios_venta


productos_bp = Blueprint("productos", __name__)
ROLES_GESTION_PRODUCTOS = ("GERENTE", "ADMIN", "SECRETARIA")
ESTADOS_STOCK_VALIDOS = {
    "DISPONIBLE", "STOCK_BAJO", "POR_VENCER", "AGOTADO", "INACTIVO",
}
AFECTACIONES_IGV_VALIDAS = {"10", "20", "30"}


def respuesta_error_bd(mensaje_log: str):
    """Registra un error de base de datos y devuelve una respuesta uniforme."""
    current_app.logger.exception(mensaje_log)
    return jsonify({"mensaje": "Error interno del servidor"}), 500


def convertir_decimal(valor):
    """Convierte valores NUMERIC de PostgreSQL en números JSON."""
    return float(valor) if isinstance(valor, Decimal) else valor


def fecha_json(valor):
    """Convierte fechas y marcas de tiempo al formato JSON."""
    return valor.isoformat() if valor is not None else None


def es_entero_positivo(valor):
    """Comprueba que un valor JSON sea un entero positivo."""
    return isinstance(valor, int) and not isinstance(valor, bool) and valor > 0


def es_entero_no_negativo(valor):
    """Comprueba que un valor JSON sea un entero igual o mayor a cero."""
    return isinstance(valor, int) and not isinstance(valor, bool) and valor >= 0


def es_booleano(valor):
    """Evita aceptar valores ambiguos como booleanos."""
    return isinstance(valor, bool)


def precio_valido(valor):
    """Valida un precio no negativo sin aceptar booleanos ni números inválidos."""
    if isinstance(valor, bool) or valor is None:
        return False
    try:
        return Decimal(str(valor)) >= 0
    except (InvalidOperation, ValueError):
        return False


def precio_mayor_valido(valor):
    """Valida un precio por mayor estrictamente positivo cuando se informa."""
    if isinstance(valor, bool) or valor is None:
        return False
    try:
        return Decimal(str(valor)) > 0
    except (InvalidOperation, ValueError):
        return False


def convertir_presentacion(fila):
    """Convierte una presentación por producto a datos serializables."""
    (
        producto_presentacion_id,
        presentacion_id,
        codigo,
        nombre,
        equivalencia,
        precio,
        precio_mayor,
        vendible,
        solo_bonificacion,
        codigo_sunat,
        activo,
        es_armada,
    ) = fila
    return {
        "id": producto_presentacion_id,
        "presentacion_id": presentacion_id,
        "codigo": codigo,
        "nombre": nombre,
        "equivalencia": equivalencia,
        "precio": convertir_decimal(precio),
        "precio_menor": convertir_decimal(precio),
        "precio_mayor": convertir_decimal(precio_mayor),
        "vendible": vendible,
        "solo_bonificacion": solo_bonificacion,
        "codigo_sunat": codigo_sunat,
        "activo": activo,
        "es_armada": es_armada,
    }


def agregar_presentacion(productos_por_id, fila):
    """Añade la presentación de una fila SQL al producto agrupado."""
    (
        producto_id,
        producto_presentacion_id,
        presentacion_id,
        codigo,
        nombre,
        equivalencia,
        precio,
        precio_mayor,
        vendible,
        solo_bonificacion,
        codigo_sunat,
        activo,
        es_armada,
    ) = fila
    if producto_presentacion_id is not None:
        productos_por_id[producto_id]["presentaciones"].append(
            convertir_presentacion(
                (
                    producto_presentacion_id,
                    presentacion_id,
                    codigo,
                    nombre,
                    equivalencia,
                    precio,
                    precio_mayor,
                    vendible,
                    solo_bonificacion,
                    codigo_sunat,
                    activo,
                    es_armada,
                )
            )
        )


def obtener_producto(cursor, producto_id, incluir_lotes=False):
    """Obtiene un producto desde la vista de stock y sus presentaciones."""
    cursor.execute(
        """
        SELECT v.producto_id, v.codigo, v.nombre, v.categoria, v.activo,
               v.presentacion_base_id, pb.codigo, pb.nombre,
               v.stock_minimo, v.stock_total_base, v.stock_vendible_base,
               v.stock_vencido_base, v.proximo_vencimiento, v.estado,
               p.afectacion_igv, p.codigo_sunat
        FROM v_productos_stock AS v
        INNER JOIN productos AS p ON p.id = v.producto_id
        INNER JOIN presentaciones AS pb ON pb.id = v.presentacion_base_id
        WHERE v.producto_id = %s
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
        categoria,
        activo,
        presentacion_base_id,
        presentacion_base_codigo,
        presentacion_base_nombre,
        stock_minimo,
        stock_total_base,
        stock_vendible_base,
        stock_vencido_base,
        proximo_vencimiento,
        estado,
        afectacion_igv,
        codigo_sunat,
    ) = fila
    producto = {
        "id": producto_id,
        "codigo": codigo,
        "nombre": nombre,
        "categoria": categoria,
        "activo": activo,
        "presentacion_base_id": presentacion_base_id,
        "presentacion_base": {
            "id": presentacion_base_id,
            "codigo": presentacion_base_codigo,
            "nombre": presentacion_base_nombre,
        },
        "stock_minimo": stock_minimo,
        "stock_total_base": stock_total_base,
        "stock_vendible_base": stock_vendible_base,
        "stock_vencido_base": stock_vencido_base,
        "proximo_vencimiento": fecha_json(proximo_vencimiento),
        "estado": estado,
        "afectacion_igv": afectacion_igv,
        "codigo_sunat": codigo_sunat,
        "presentaciones": [],
    }
    cursor.execute(
        """
        SELECT pp.id, pp.presentacion_id, pr.codigo, pr.nombre,
               pp.equivalencia, pp.precio, pp.precio_mayor,
               pp.vendible, pp.solo_bonificacion,
               COALESCE(pp.codigo_sunat, pr.codigo_sunat), pp.activo,
               pr.es_armada
        FROM producto_presentaciones AS pp
        INNER JOIN presentaciones AS pr ON pr.id = pp.presentacion_id
        WHERE pp.producto_id = %s
        ORDER BY pr.orden, pr.codigo
        """,
        (producto_id,),
    )
    producto["presentaciones"] = [
        convertir_presentacion(fila_presentacion)
        for fila_presentacion in cursor.fetchall()
    ]
    producto["stock_comercial"] = calcular_stock_comercial(
        producto["stock_total_base"], producto["presentaciones"]
    )
    producto["precios_venta"] = obtener_precios_venta(producto["presentaciones"])

    if incluir_lotes:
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
        producto["lotes"] = [
            {
                "id": lote_id,
                "ingreso_detalle_id": ingreso_detalle_id,
                "codigo_lote": codigo_lote,
                "fecha_vencimiento": fecha_json(fecha_vencimiento),
                "cantidad_inicial": cantidad_inicial,
                "cantidad_actual": cantidad_actual,
                "ingreso_id": ingreso_id,
                "proveedor": proveedor,
                "documento_ref": documento_ref,
                "fecha_ingreso": fecha_json(fecha_ingreso),
                "cantidad_comercial": calcular_stock_comercial(
                    cantidad_actual, producto["presentaciones"]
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
    return producto


def validar_datos_producto(datos):
    """Valida el cuerpo de alta o edición antes de abrir una transacción."""
    codigo = datos.get("codigo")
    nombre = datos.get("nombre")
    categoria = datos.get("categoria")
    activo = datos.get("activo", True)
    presentacion_base_id = datos.get("presentacion_base_id")
    stock_minimo = datos.get("stock_minimo", 0)
    afectacion_igv = datos.get("afectacion_igv", "10")
    codigo_sunat = datos.get("codigo_sunat")
    presentaciones = datos.get("presentaciones")

    if (
        not isinstance(codigo, str) or not codigo.strip()
        or not isinstance(nombre, str) or not nombre.strip()
        or (categoria is not None and not isinstance(categoria, str))
        or not es_booleano(activo)
        or not es_entero_positivo(presentacion_base_id)
        or not es_entero_no_negativo(stock_minimo)
        or afectacion_igv not in AFECTACIONES_IGV_VALIDAS
        or (codigo_sunat is not None and not isinstance(codigo_sunat, str))
        or not isinstance(presentaciones, list) or not presentaciones
    ):
        return None, "Los datos del producto no son válidos"

    presentaciones_normalizadas = []
    ids_presentaciones = set()
    for numero, presentacion in enumerate(presentaciones, start=1):
        if not isinstance(presentacion, dict):
            return None, "Las presentaciones no son válidas"
        presentacion_id = presentacion.get("presentacion_id")
        equivalencia = presentacion.get("equivalencia")
        precio = presentacion.get("precio")
        precio_mayor = presentacion.get("precio_mayor")
        vendible = presentacion.get("vendible", True)
        solo_bonificacion = presentacion.get("solo_bonificacion", False)
        presentacion_activa = presentacion.get("activo", True)
        codigo_sunat_presentacion = presentacion.get("codigo_sunat")
        if not es_entero_positivo(presentacion_id):
            return None, f"La presentación del item {numero} no es válida"
        if presentacion_id in ids_presentaciones:
            return None, "No se puede repetir una presentación"
        if (
            not es_booleano(vendible)
            or not es_booleano(solo_bonificacion)
            or not es_booleano(presentacion_activa)
            or (codigo_sunat_presentacion is not None
                and not isinstance(codigo_sunat_presentacion, str))
        ):
            return None, f"Los datos de la presentación {numero} no son válidos"
        if vendible and solo_bonificacion:
            return None, "Una presentación no puede ser vendible y solo bonificación"
        if vendible and not precio_valido(precio):
            return None, "Toda presentación vendible debe tener un precio válido"
        if precio_mayor is not None and not vendible:
            return None, "El precio por mayor solo se permite en presentaciones vendibles"
        if precio_mayor is not None and not precio_mayor_valido(precio_mayor):
            return None, "El precio por mayor debe ser un número mayor que 0"
        if not vendible and precio is not None and not precio_valido(precio):
            return None, "El precio de una presentación no vendible no es válido"
        ids_presentaciones.add(presentacion_id)
        presentaciones_normalizadas.append(
            {
                "presentacion_id": presentacion_id,
                "equivalencia": equivalencia,
                "precio": Decimal(str(precio)) if precio is not None else None,
                "precio_mayor": (
                    Decimal(str(precio_mayor))
                    if precio_mayor is not None else None
                ),
                "vendible": vendible,
                "solo_bonificacion": solo_bonificacion,
                "codigo_sunat": (
                    codigo_sunat_presentacion.strip()
                    if isinstance(codigo_sunat_presentacion, str)
                    else None
                ),
                "activo": presentacion_activa,
            }
        )

    base = next(
        (
            presentacion
            for presentacion in presentaciones_normalizadas
            if presentacion["presentacion_id"] == presentacion_base_id
        ),
        None,
    )
    if base is None or not base["activo"]:
        return None, (
            "La presentación base debe estar activa"
        )
    return {
        "codigo": codigo.strip(),
        "nombre": nombre.strip(),
        "categoria": categoria.strip() if isinstance(categoria, str) else None,
        "activo": activo,
        "presentacion_base_id": presentacion_base_id,
        "stock_minimo": stock_minimo,
        "afectacion_igv": afectacion_igv,
        "codigo_sunat": codigo_sunat.strip() if isinstance(codigo_sunat, str) else None,
        "presentaciones": presentaciones_normalizadas,
    }, None


def obtener_catalogo_presentaciones(cursor, presentaciones):
    """Obtiene las presentaciones activas necesarias para reglas comerciales."""
    ids = [presentacion["presentacion_id"] for presentacion in presentaciones]
    cursor.execute(
        """
        SELECT id, codigo, nombre, es_armada
        FROM presentaciones
        WHERE id = ANY(%s) AND activo = TRUE
        """,
        (ids,),
    )
    return {
        presentacion_id: {
            "presentacion_id": presentacion_id,
            "codigo": codigo,
            "nombre": nombre,
            "es_armada": es_armada,
        }
        for presentacion_id, codigo, nombre, es_armada in cursor.fetchall()
    }


def validar_reglas_comerciales(datos, catalogo):
    """Aplica la estructura de empaque sin alterar las reglas históricas."""
    if len(catalogo) != len(datos["presentaciones"]):
        ids_catalogo = set(catalogo)
        ids_no_disponibles = sorted(
            {
                presentacion["presentacion_id"]
                for presentacion in datos["presentaciones"]
                if presentacion["presentacion_id"] not in ids_catalogo
            }
        )
        detalle = ", ".join(str(item) for item in ids_no_disponibles)
        return (
            "Las presentaciones inexistentes o inactivas son: "
            f"{detalle or 'no identificadas'}",
            [],
        )

    presentaciones = []
    for presentacion in datos["presentaciones"]:
        catalogo_presentacion = catalogo[presentacion["presentacion_id"]]
        if not es_entero_positivo(presentacion["equivalencia"]):
            return (
                f"La equivalencia de {catalogo_presentacion['nombre']} debe ser "
                "un número entero mayor que 0",
                [],
            )
        presentaciones.append({**presentacion, **catalogo_presentacion})

    caja = next(
        (presentacion for presentacion in presentaciones if presentacion["codigo"] == "CJA"),
        None,
    )
    if caja is None:
        return "El producto debe incluir la presentación Caja (CJA)", []
    if not caja["activo"]:
        return "La presentación Caja (CJA) debe estar activa", []
    if not caja["vendible"]:
        return "La presentación Caja (CJA) debe ser vendible", []
    if caja["precio"] is None or caja["precio"] <= 0:
        return "La presentación Caja (CJA) debe tener un precio mayor que 0", []

    for presentacion in presentaciones:
        if (
            presentacion["precio_mayor"] is not None
            and presentacion["codigo"] != "CJA"
        ):
            return (
                "El precio por mayor solo se permite en la caja; "
                f"{presentacion['nombre']} usa precio por menor",
                [],
            )

    cadena = sorted(
        (
            presentacion
            for presentacion in presentaciones
            if presentacion["activo"] and not presentacion["es_armada"]
        ),
        key=lambda presentacion: presentacion["equivalencia"],
    )
    if not cadena or cadena[0]["equivalencia"] != 1:
        return "La cadena de empaque debe iniciar con equivalencia 1", []
    for anterior, actual in zip(cadena, cadena[1:]):
        if actual["equivalencia"] % anterior["equivalencia"] != 0:
            return (
                f"La equivalencia de {actual['nombre']} ({actual['equivalencia']}) "
                f"debe ser múltiplo exacto de {anterior['nombre']} "
                f"({anterior['equivalencia']})",
                [],
            )

    precio_base_caja = caja["precio"] / caja["equivalencia"]
    advertencias = []
    for presentacion in presentaciones:
        if (
            presentacion["activo"]
            and presentacion["vendible"]
            and presentacion["equivalencia"] < caja["equivalencia"]
            and presentacion["precio"] is not None
            and presentacion["precio"] / presentacion["equivalencia"] < precio_base_caja
        ):
            advertencias.append(
                f"El precio por unidad base de {presentacion['nombre']} es menor "
                "que el de Caja"
            )
        if (
            presentacion["codigo"] == "CJA"
            and presentacion["activo"]
            and presentacion["vendible"]
            and presentacion["precio_mayor"] is not None
            and presentacion["precio"] is not None
            and presentacion["precio_mayor"] > presentacion["precio"]
        ):
            advertencias.append(
                "El precio por mayor de Caja es mayor que su precio por menor"
            )
    return None, advertencias


def guardar_presentaciones(cursor, producto_id, presentaciones):
    """Reemplaza de forma atómica las presentaciones configuradas del producto."""
    cursor.execute(
        "DELETE FROM producto_presentaciones WHERE producto_id = %s",
        (producto_id,),
    )
    for presentacion in presentaciones:
        cursor.execute(
            """
            INSERT INTO producto_presentaciones (
                producto_id, presentacion_id, equivalencia, precio, precio_mayor,
                vendible,
                solo_bonificacion, codigo_sunat, activo
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                producto_id,
                presentacion["presentacion_id"],
                presentacion["equivalencia"],
                presentacion["precio"],
                presentacion["precio_mayor"],
                presentacion["vendible"],
                presentacion["solo_bonificacion"],
                presentacion["codigo_sunat"],
                presentacion["activo"],
            ),
        )


@productos_bp.get("/api/presentaciones")
@requiere_token
def listar_presentaciones():
    """Lista el catálogo editable de presentaciones activas."""
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, codigo, nombre, codigo_sunat, orden, activo, es_armada
                FROM presentaciones
                WHERE activo = TRUE
                ORDER BY orden, codigo
                """
            )
            presentaciones = [
                {
                    "id": presentacion_id,
                    "codigo": codigo,
                    "nombre": nombre,
                    "codigo_sunat": codigo_sunat,
                    "orden": orden,
                    "activo": activo,
                    "es_armada": es_armada,
                }
                for presentacion_id, codigo, nombre, codigo_sunat, orden, activo, es_armada
                in cursor.fetchall()
            ]
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al listar las presentaciones")
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify(presentaciones)


@productos_bp.get("/api/productos")
@requiere_token
def listar_productos():
    """Lista productos con stock y estado calculados desde la vista oficial."""
    estado = request.args.get("estado")
    categoria = request.args.get("categoria")
    busqueda = request.args.get("busqueda", "").strip()
    if estado is not None and estado not in ESTADOS_STOCK_VALIDOS:
        return jsonify({"mensaje": "El estado de stock no es válido"}), 400

    condiciones = []
    parametros = []
    if estado:
        condiciones.append("v.estado = %s")
        parametros.append(estado)
    if categoria:
        condiciones.append("v.categoria = %s")
        parametros.append(categoria)
    if busqueda:
        condiciones.append("(v.codigo ILIKE %s OR v.nombre ILIKE %s)")
        termino = f"%{busqueda}%"
        parametros.extend((termino, termino))
    where = f"WHERE {' AND '.join(condiciones)}" if condiciones else ""

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT v.producto_id, v.codigo, v.nombre, v.categoria, v.activo,
                       v.presentacion_base_id, pb.codigo, pb.nombre,
                       v.stock_minimo, v.stock_total_base, v.stock_vendible_base,
                       v.stock_vencido_base, v.proximo_vencimiento, v.estado,
                       p.afectacion_igv, p.codigo_sunat,
                       pp.id, pp.presentacion_id, pr.codigo, pr.nombre,
                        pp.equivalencia, pp.precio, pp.precio_mayor,
                        pp.vendible, pp.solo_bonificacion,
                       COALESCE(pp.codigo_sunat, pr.codigo_sunat), pp.activo,
                       pr.es_armada
                FROM v_productos_stock AS v
                INNER JOIN productos AS p ON p.id = v.producto_id
                INNER JOIN presentaciones AS pb ON pb.id = v.presentacion_base_id
                LEFT JOIN producto_presentaciones AS pp
                    ON pp.producto_id = v.producto_id AND pp.activo = TRUE
                LEFT JOIN presentaciones AS pr
                    ON pr.id = pp.presentacion_id AND pr.activo = TRUE
                {where}
                ORDER BY v.nombre, pp.id
                """,
                parametros,
            )
            filas = cursor.fetchall()
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al listar los productos")
    finally:
        if conexion is not None:
            conexion.close()

    productos_por_id = {}
    for fila in filas:
        (
            producto_id,
            codigo,
            nombre,
            categoria_producto,
            activo_producto,
            presentacion_base_id,
            presentacion_base_codigo,
            presentacion_base_nombre,
            stock_minimo,
            stock_total_base,
            stock_vendible_base,
            stock_vencido_base,
            proximo_vencimiento,
            estado_producto,
            afectacion_igv,
            codigo_sunat_producto,
            *_presentacion,
        ) = fila
        if producto_id not in productos_por_id:
            productos_por_id[producto_id] = {
                "id": producto_id,
                "codigo": codigo,
                "nombre": nombre,
                "categoria": categoria_producto,
                "activo": activo_producto,
                "presentacion_base_id": presentacion_base_id,
                "presentacion_base": {
                    "id": presentacion_base_id,
                    "codigo": presentacion_base_codigo,
                    "nombre": presentacion_base_nombre,
                },
                "stock_minimo": stock_minimo,
                "stock_total_base": stock_total_base,
                "stock_vendible_base": stock_vendible_base,
                "stock_vencido_base": stock_vencido_base,
                "proximo_vencimiento": fecha_json(proximo_vencimiento),
                "estado": estado_producto,
                "afectacion_igv": afectacion_igv,
                "codigo_sunat": codigo_sunat_producto,
                "presentaciones": [],
            }
        agregar_presentacion(productos_por_id, (producto_id, *_presentacion))
    productos = list(productos_por_id.values())
    for producto in productos:
        producto["stock_comercial"] = calcular_stock_comercial(
            producto["stock_total_base"], producto["presentaciones"]
        )
        producto["precios_venta"] = obtener_precios_venta(
            producto["presentaciones"]
        )
    return jsonify(productos)


@productos_bp.get("/api/productos/<int:producto_id>")
@requiere_token
def obtener_producto_detalle(producto_id):
    """Devuelve un producto y sus lotes, ordenados por vencimiento."""
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            producto = obtener_producto(cursor, producto_id, incluir_lotes=True)
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al obtener el producto")
    finally:
        if conexion is not None:
            conexion.close()
    if producto is None:
        return jsonify({"mensaje": "Producto no encontrado"}), 404
    return jsonify(producto)


@productos_bp.post("/api/productos")
@requiere_token
@requiere_rol(*ROLES_GESTION_PRODUCTOS)
def crear_producto():
    """Crea un producto junto con sus presentaciones de venta."""
    datos, mensaje_error = validar_datos_producto(request.get_json(silent=True) or {})
    if mensaje_error:
        return jsonify({"mensaje": mensaje_error}), 400

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            catalogo = obtener_catalogo_presentaciones(cursor, datos["presentaciones"])
            mensaje_regla, advertencias = validar_reglas_comerciales(datos, catalogo)
            if mensaje_regla:
                conexion.rollback()
                return jsonify({"mensaje": mensaje_regla}), 400
            cursor.execute(
                """
                INSERT INTO productos (
                    codigo, nombre, categoria, activo, presentacion_base_id,
                    stock_minimo, afectacion_igv, codigo_sunat
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    datos["codigo"], datos["nombre"], datos["categoria"],
                    datos["activo"], datos["presentacion_base_id"],
                    datos["stock_minimo"], datos["afectacion_igv"],
                    datos["codigo_sunat"],
                ),
            )
            producto_id = cursor.fetchone()[0]
            guardar_presentaciones(cursor, producto_id, datos["presentaciones"])
            producto = obtener_producto(cursor, producto_id)
        conexion.commit()
    except psycopg2.IntegrityError as error:
        if conexion is not None:
            conexion.rollback()
        if getattr(error, "pgcode", None) == "23505":
            return jsonify({"mensaje": "Ya existe un producto con ese código"}), 409
        return respuesta_error_bd("Error de integridad al crear el producto")
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al crear el producto")
    finally:
        if conexion is not None:
            conexion.close()

    producto["advertencias"] = advertencias
    return jsonify(producto), 201


@productos_bp.put("/api/productos/<int:producto_id>")
@requiere_token
@requiere_rol(*ROLES_GESTION_PRODUCTOS)
def actualizar_producto(producto_id):
    """Actualiza un producto y reemplaza su configuración de presentaciones."""
    cuerpo = request.get_json(silent=True) or {}
    datos, mensaje_error = validar_datos_producto(cuerpo)
    if mensaje_error:
        return jsonify({"mensaje": mensaje_error}), 400

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT pp.presentacion_id, pp.equivalencia
                FROM producto_presentaciones AS pp
                WHERE pp.producto_id = %s
                ORDER BY pp.presentacion_id
                FOR UPDATE
                """,
                (producto_id,),
            )
            equivalencias_anteriores = dict(cursor.fetchall())
            if not equivalencias_anteriores:
                cursor.execute("SELECT 1 FROM productos WHERE id = %s", (producto_id,))
                if cursor.fetchone() is None:
                    conexion.rollback()
                    return jsonify({"mensaje": "Producto no encontrado"}), 404

            catalogo = obtener_catalogo_presentaciones(cursor, datos["presentaciones"])
            mensaje_regla, advertencias = validar_reglas_comerciales(datos, catalogo)
            if mensaje_regla:
                conexion.rollback()
                return jsonify({"mensaje": mensaje_regla}), 400

            nuevas_equivalencias = {
                presentacion["presentacion_id"]: presentacion["equivalencia"]
                for presentacion in datos["presentaciones"]
            }
            if equivalencias_anteriores != nuevas_equivalencias:
                cursor.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM lotes WHERE producto_id = %s
                    ) OR EXISTS (
                        SELECT 1 FROM detalle_pedidos WHERE producto_id = %s
                    )
                    """,
                    (producto_id, producto_id),
                )
                tiene_historial = cursor.fetchone()[0]
                if tiene_historial and cuerpo.get("confirmar_cambio_equivalencias") is not True:
                    conexion.rollback()
                    return jsonify(
                        {
                            "mensaje": (
                                "El producto tiene stock o pedidos; confirma "
                                "explícitamente el cambio de equivalencias"
                            )
                        }
                    ), 409

            cursor.execute(
                """
                UPDATE productos
                SET codigo = %s, nombre = %s, categoria = %s, activo = %s,
                    presentacion_base_id = %s, stock_minimo = %s,
                    afectacion_igv = %s, codigo_sunat = %s
                WHERE id = %s
                """,
                (
                    datos["codigo"], datos["nombre"], datos["categoria"],
                    datos["activo"], datos["presentacion_base_id"],
                    datos["stock_minimo"], datos["afectacion_igv"],
                    datos["codigo_sunat"], producto_id,
                ),
            )
            guardar_presentaciones(cursor, producto_id, datos["presentaciones"])
            producto = obtener_producto(cursor, producto_id)
        conexion.commit()
    except psycopg2.IntegrityError as error:
        if conexion is not None:
            conexion.rollback()
        if getattr(error, "pgcode", None) == "23505":
            return jsonify({"mensaje": "Ya existe un producto con ese código"}), 409
        return respuesta_error_bd("Error de integridad al actualizar el producto")
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al actualizar el producto")
    finally:
        if conexion is not None:
            conexion.close()

    producto["advertencias"] = advertencias
    return jsonify(producto)
