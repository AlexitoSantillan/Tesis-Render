"""Rutas de pedidos sobre presentaciones, lotes y stock en unidad base."""

from datetime import date
from decimal import Decimal
import re

import psycopg2
from flask import Blueprint, current_app, jsonify, request

from database import get_connection
from services.ventas_reglas import ESTADOS_VENTA
from utils.decorators import requiere_rol, requiere_token
from utils.entrega import construir_bloque_entrega
from utils.stock_utils import calcular_stock_comercial, texto_cantidad
from utils.sql_errors import estado_error_sql
from utils.tiempo import ahora_lima
from services.verificacion_visitas import distancia_haversine_m


pedidos_bp = Blueprint("pedidos", __name__)
ROLES_CON_ACCESO_TOTAL = {"GERENTE", "ADMIN"}
ESTADOS_PEDIDO = {
    "PENDIENTE", "CONFIRMADO", "EN_REPARTO", "ENTREGADO", "CANCELADO", "RECHAZADO",
}
TIPOS_PRECIO = {"MENOR", "MAYOR"}
DIAS_PEDIDO = ("LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES", "SABADO", "DOMINGO")


class ErrorValidacionPedido(Exception):
    """Representa un error de datos que debe devolverse al cliente."""


def respuesta_error_bd(mensaje_log: str):
    """Registra un error de base de datos y devuelve una respuesta uniforme."""
    current_app.logger.exception(mensaje_log)
    return jsonify({"mensaje": "Error interno del servidor"}), 500


def es_entero_positivo(valor):
    """Comprueba que un valor JSON sea un entero positivo."""
    return isinstance(valor, int) and not isinstance(valor, bool) and valor > 0


def mensaje_error_postgresql(error):
    """Obtiene el mensaje principal de una excepción generada por PostgreSQL."""
    mensaje = str(error).splitlines()[0].strip()
    return mensaje.removeprefix("ERROR: ").strip() or "No se pudo procesar el pedido"


def convertir_pedido(fila):
    """Convierte una fila de pedido en datos serializables para JSON."""
    (
        pedido_id,
        cliente_id,
        nombre_negocio,
        vendedor_id,
        vendedor_nombre,
        estado,
        origen,
        total,
        observaciones,
        fecha_creacion,
        fecha_confirmacion,
        tipo_precio,
        condicion_pago,
        credito_autorizado_por,
        credito_autorizado_nombre,
        credito_autorizado_en,
    ) = fila
    return {
        "id": pedido_id,
        "cliente_id": cliente_id,
        "nombre_negocio": nombre_negocio,
        "vendedor_id": vendedor_id,
        "vendedor_nombre": vendedor_nombre,
        "estado": estado,
        "origen": origen,
        "total": float(total),
        "observaciones": observaciones,
        "fecha_creacion": fecha_creacion.isoformat() if fecha_creacion else None,
        "fecha_confirmacion": (
            fecha_confirmacion.isoformat() if fecha_confirmacion else None
        ),
        "tipo_precio": tipo_precio,
        "condicion_pago": condicion_pago,
        "credito_autorizado_por": (
            {
                "id": credito_autorizado_por,
                "nombre": credito_autorizado_nombre,
            }
            if credito_autorizado_por is not None
            else None
        ),
        "credito_autorizado_en": (
            credito_autorizado_en.isoformat() if credito_autorizado_en else None
        ),
        "items": [],
    }


def condicion_editable(cursor, pedido_id, estado, rol, usuario_id, vendedor_id):
    """Calcula si el usuario puede cambiar condición sin duplicar SQL de negocio."""
    if rol == "VENDEDOR" and vendedor_id != usuario_id:
        return False
    if rol == "VENDEDOR":
        estados = ("PENDIENTE", "CONFIRMADO")
    elif rol in ROLES_CON_ACCESO_TOTAL:
        estados = ("PENDIENTE", "CONFIRMADO", "EN_REPARTO")
    else:
        return False
    if estado not in estados:
        return False
    if rol == "VENDEDOR":
        cursor.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM pedidos p
                JOIN asignaciones_clientes ac
                  ON ac.cliente_id = p.cliente_id
                 AND ac.vendedor_id = p.vendedor_id
                 AND ac.activo = TRUE
                WHERE p.id = %s
            )
            """,
            (pedido_id,),
        )
        if not cursor.fetchone()[0]:
            return False
    cursor.execute(
        """
        SELECT EXISTS (SELECT 1 FROM pagos WHERE pedido_id = %s),
               EXISTS (SELECT 1 FROM cuentas_por_cobrar WHERE pedido_id = %s),
               EXISTS (
                   SELECT 1 FROM entregas
                   WHERE pedido_id = %s AND estado = 'PENDIENTE'
               )
        """,
        (pedido_id, pedido_id, pedido_id),
    )
    tiene_pagos, tiene_cuenta, entrega_pendiente = cursor.fetchone()
    if tiene_pagos or tiene_cuenta:
        return False
    return estado != "EN_REPARTO" or bool(entrega_pendiente)


def agregar_historial_condicion(cursor, pedido, rol, usuario_id):
    """Agrega el historial solo al dueño o a los roles de gestión."""
    if rol == "VENDEDOR" and pedido["vendedor_id"] != usuario_id:
        return
    if rol != "VENDEDOR" and rol not in ROLES_CON_ACCESO_TOTAL:
        return
    cursor.execute(
        """
        SELECT h.id, h.condicion_anterior, h.condicion_nueva,
               h.cambiado_en, h.motivo, h.cambiado_por, u.nombre
        FROM pedido_condicion_historial h
        JOIN usuarios u ON u.id = h.cambiado_por
        WHERE h.pedido_id = %s
        ORDER BY h.cambiado_en, h.id
        """,
        (pedido["id"],),
    )
    pedido["historial_condicion"] = [
        {
            "id": fila[0],
            "condicion_anterior": fila[1],
            "condicion_nueva": fila[2],
            "cambiado_en": fila[3].isoformat() if fila[3] else None,
            "motivo": fila[4],
            "cambiado_por": {"id": fila[5], "nombre": fila[6]},
        }
        for fila in cursor.fetchall()
    ]


def consultar_pedido_accesible(cursor, pedido_id, rol, usuario_id, bloquear=False):
    """Obtiene un pedido según el alcance permitido para el rol actual."""
    bloqueo = " FOR UPDATE" if bloquear else ""
    if rol == "VENDEDOR":
        cursor.execute(
            "SELECT id, estado FROM pedidos WHERE id = %s AND vendedor_id = %s" + bloqueo,
            (pedido_id, usuario_id),
        )
    elif rol in ROLES_CON_ACCESO_TOTAL:
        cursor.execute(
            "SELECT id, estado FROM pedidos WHERE id = %s" + bloqueo,
            (pedido_id,),
        )
    else:
        return None
    return cursor.fetchone()


def validar_visita_pedido(cursor, cliente_id, vendedor_id):
    """La visita no es requisito previo: el pedido registra su propia evidencia."""
    # Decisión de negocio: la visita previa no bloquea pedidos en esta etapa.
    del cursor, cliente_id, vendedor_id


def validar_cliente_asignado(cursor, cliente_id, vendedor_id):
    """Verifica existencia del cliente y que esté asignado al vendedor."""
    cursor.execute("SELECT 1 FROM clientes WHERE id = %s", (cliente_id,))
    if cursor.fetchone() is None:
        raise ErrorValidacionPedido("El cliente no existe")
    cursor.execute(
        """
        SELECT c.latitud, c.longitud, ac.dia_visita
        FROM clientes c
        JOIN asignaciones_clientes ac
          ON ac.cliente_id = c.id AND ac.vendedor_id = %s AND ac.activo = TRUE
        WHERE c.id = %s AND c.activo = TRUE
        """,
        (vendedor_id, cliente_id),
    )
    asignacion = cursor.fetchone()
    if asignacion is None:
        raise PermissionError("No tienes permisos para este cliente")
    validar_visita_pedido(cursor, cliente_id, vendedor_id)
    return asignacion


def validar_ubicacion_pedido(datos):
    """Valida la ubicación opcional enviada al crear un pedido."""
    if datos is None:
        return None
    if not isinstance(datos, dict):
        raise ErrorValidacionPedido("ubicacion debe ser un objeto")
    try:
        latitud = float(datos.get("latitud"))
        longitud = float(datos.get("longitud"))
        precision = float(datos.get("precision_metros"))
    except (TypeError, ValueError):
        raise ErrorValidacionPedido(
            "ubicacion requiere latitud, longitud y precision_metros numéricos"
        )
    if not -90 <= latitud <= 90 or not -180 <= longitud <= 180:
        raise ErrorValidacionPedido("Las coordenadas de ubicacion están fuera de rango")
    if precision < 0:
        raise ErrorValidacionPedido("precision_metros no puede ser negativa")
    simulada = datos.get("simulada", False)
    if not isinstance(simulada, bool):
        raise ErrorValidacionPedido("simulada debe ser booleano")
    return {
        "latitud": latitud,
        "longitud": longitud,
        "precision_metros": precision,
        "simulada": simulada,
    }


def validar_y_calcular_item(cursor, item, numero_item, tipo_precio):
    """Valida una línea y calcula precio y subtotal con la presentación vigente."""
    if not isinstance(item, dict):
        raise ErrorValidacionPedido(f"El item {numero_item} no es válido")
    producto_id = item.get("producto_id")
    presentacion_id = item.get("presentacion_id")
    cantidad = item.get("cantidad")
    es_bonificacion = item.get("es_bonificacion", False)
    if not es_entero_positivo(cantidad):
        raise ErrorValidacionPedido(
            f"La cantidad del item {numero_item} debe ser un número entero mayor que 0"
        )
    if (
        not es_entero_positivo(producto_id)
        or not es_entero_positivo(presentacion_id)
        or not isinstance(es_bonificacion, bool)
    ):
        raise ErrorValidacionPedido(f"Los datos del item {numero_item} no son válidos")

    cursor.execute(
        "SELECT nombre, activo FROM productos WHERE id = %s", (producto_id,)
    )
    fila_producto = cursor.fetchone()
    if fila_producto is None:
        raise ErrorValidacionPedido(f"El producto {producto_id} no existe")
    nombre_producto, producto_activo = fila_producto
    if not producto_activo:
        raise ErrorValidacionPedido(f"El producto {producto_id} está inactivo")

    cursor.execute(
        """
        SELECT pp.precio, pp.precio_mayor, pp.vendible, pp.solo_bonificacion,
               pr.codigo, pr.nombre
        FROM producto_presentaciones AS pp
        INNER JOIN presentaciones AS pr ON pr.id = pp.presentacion_id
        WHERE pp.producto_id = %s AND pp.presentacion_id = %s AND pp.activo = TRUE
        """,
        (producto_id, presentacion_id),
    )
    presentacion = cursor.fetchone()
    if presentacion is None:
        raise ErrorValidacionPedido(
            "La presentación indicada no pertenece al producto o está inactiva"
        )
    (
        precio_menor,
        precio_mayor,
        vendible,
        solo_bonificacion,
        codigo_presentacion,
        nombre_presentacion,
    ) = presentacion
    if es_bonificacion:
        if not (vendible or solo_bonificacion):
            raise ErrorValidacionPedido("La presentación no permite bonificación")
        return {
            "producto_id": producto_id,
            "presentacion_id": presentacion_id,
            "cantidad": cantidad,
            "precio_unitario": Decimal("0"),
            "subtotal": Decimal("0"),
            "es_bonificacion": True,
        }
    if not vendible:
        raise ErrorValidacionPedido("La presentación no está disponible para venta")
    if tipo_precio == "MAYOR" and codigo_presentacion != "CJA":
        raise ErrorValidacionPedido(
            "Con precio por mayor solo se venden cajas; "
            f"{nombre_presentacion} de {nombre_producto} se vende a precio por menor"
        )
    precio = precio_menor if tipo_precio == "MENOR" else precio_mayor
    if precio is None:
        if tipo_precio == "MAYOR":
            raise ErrorValidacionPedido(
                f"La presentación {nombre_presentacion} de {nombre_producto} "
                "no tiene precio por mayor"
            )
        raise ErrorValidacionPedido("La presentación vendible no tiene precio")
    return {
        "producto_id": producto_id,
        "presentacion_id": presentacion_id,
        "cantidad": cantidad,
        "precio_unitario": precio,
        "subtotal": precio * cantidad,
        "es_bonificacion": False,
    }


def mensaje_stock_insuficiente(cursor, error):
    """Traduce el error de stock de la función SQL a un mensaje comercial."""
    mensaje = mensaje_error_postgresql(error)
    coincidencia = re.search(
        r"Stock insuficiente del producto (\d+) \(faltan (\d+) unidades base\)\.",
        mensaje,
    )
    if coincidencia is None:
        return mensaje

    producto_id, faltante = (int(valor) for valor in coincidencia.groups())
    cursor.execute("SELECT nombre FROM productos WHERE id = %s", (producto_id,))
    fila_producto = cursor.fetchone()
    nombre_producto = fila_producto[0] if fila_producto else f"producto {producto_id}"
    cursor.execute(
        """
        SELECT pp.presentacion_id, pr.codigo, pr.nombre, pp.equivalencia,
               pp.vendible, pp.activo, pr.es_armada
        FROM producto_presentaciones AS pp
        INNER JOIN presentaciones AS pr ON pr.id = pp.presentacion_id
        WHERE pp.producto_id = %s AND pp.activo = TRUE
        ORDER BY pp.equivalencia DESC, pr.orden
        """,
        (producto_id,),
    )
    presentaciones = [
        {
            "presentacion_id": presentacion_id,
            "codigo": codigo,
            "nombre": nombre,
            "equivalencia": equivalencia,
            "vendible": vendible,
            "activo": activo,
            "es_armada": es_armada,
        }
        for (
            presentacion_id,
            codigo,
            nombre,
            equivalencia,
            vendible,
            activo,
            es_armada,
        ) in cursor.fetchall()
    ]
    desglose = calcular_stock_comercial(faltante, presentaciones)["desglose"]
    partes = [
        f"{parte['cantidad']} "
        f"{parte['nombre'].lower() if parte['cantidad'] == 1 else parte['nombre_plural'].lower()}"
        for parte in desglose
    ]
    if len(partes) > 1:
        equivalente = ", ".join(partes[:-1]) + f" y {partes[-1]}"
    elif partes:
        equivalente = partes[0]
    else:
        equivalente = calcular_stock_comercial(faltante, presentaciones)["texto"]
    return f"Stock insuficiente para {nombre_producto}: faltan {equivalente}."


def obtener_detalles_pedidos(cursor, pedidos_por_id):
    """Añade detalles con presentación y cantidad base a los pedidos recibidos."""
    if not pedidos_por_id:
        return
    cursor.execute(
        """
        SELECT dp.id, dp.pedido_id, dp.producto_id, p.codigo, p.nombre,
               dp.presentacion_id, pr.codigo, pr.nombre, dp.cantidad,
               dp.equivalencia, dp.cantidad_base, dp.precio_unitario,
               dp.subtotal, dp.es_bonificacion
        FROM detalle_pedidos AS dp
        INNER JOIN productos AS p ON p.id = dp.producto_id
        INNER JOIN presentaciones AS pr ON pr.id = dp.presentacion_id
        WHERE dp.pedido_id = ANY(%s)
        ORDER BY dp.pedido_id, dp.id
        """,
        (list(pedidos_por_id),),
    )
    filas_detalles = cursor.fetchall()
    producto_ids = sorted({fila[2] for fila in filas_detalles})
    presentaciones_por_producto = {}
    if producto_ids:
        cursor.execute(
            """
            SELECT pp.producto_id, pp.presentacion_id, pr.codigo, pr.nombre,
                   pp.equivalencia, pp.vendible, pp.activo, pr.es_armada
            FROM producto_presentaciones AS pp
            INNER JOIN presentaciones AS pr ON pr.id = pp.presentacion_id
            WHERE pp.producto_id = ANY(%s)
            """,
            (producto_ids,),
        )
        for producto_id, presentacion_id, codigo, nombre, equivalencia, vendible, activo, es_armada in cursor.fetchall():
            presentaciones_por_producto.setdefault(producto_id, []).append({
                "presentacion_id": presentacion_id,
                "codigo": codigo,
                "nombre": nombre,
                "equivalencia": equivalencia,
                "vendible": vendible,
                "activo": activo,
                "es_armada": es_armada,
            })

    detalles_por_id = {}
    for fila in filas_detalles:
        (
            detalle_id,
            pedido_id,
            producto_id,
            producto_codigo,
            producto_nombre,
            presentacion_id,
            presentacion_codigo,
            presentacion_nombre,
            cantidad,
            equivalencia,
            cantidad_base,
            precio_unitario,
            subtotal,
            es_bonificacion,
        ) = fila
        item = {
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
                "precio_unitario": float(precio_unitario),
                "subtotal": float(subtotal),
            "es_bonificacion": es_bonificacion,
            "cantidad_comercial": texto_cantidad(cantidad, {
                "nombre": presentacion_nombre,
                "nombre_plural": f"{presentacion_nombre}s",
            }),
            "lotes_origen": [],
            "detalle_tecnico": {
                "equivalencia": equivalencia,
                "cantidad_base": cantidad_base,
            },
        }
        pedidos_por_id[pedido_id]["items"].append(item)
        detalles_por_id[detalle_id] = (item, producto_id)

    if not detalles_por_id:
        return
    cursor.execute(
        """
        SELECT dpl.detalle_pedido_id, l.id, l.codigo_lote, l.fecha_vencimiento,
               dpl.cantidad_base
        FROM detalle_pedido_lotes AS dpl
        INNER JOIN lotes AS l ON l.id = dpl.lote_id
        WHERE dpl.detalle_pedido_id = ANY(%s)
        ORDER BY dpl.detalle_pedido_id, l.fecha_vencimiento, l.id
        """,
        (list(detalles_por_id),),
    )
    for detalle_id, lote_id, codigo_lote, fecha_vencimiento, cantidad_base_lote in cursor.fetchall():
        item, producto_id = detalles_por_id[detalle_id]
        comercial = calcular_stock_comercial(
            cantidad_base_lote, presentaciones_por_producto.get(producto_id, []),
        )
        item["lotes_origen"].append({
            "id": lote_id,
            "codigo_lote": codigo_lote or f"Lote #{lote_id}",
            "fecha_vencimiento": fecha_vencimiento.isoformat() if fecha_vencimiento else None,
            "cantidad_comercial": comercial["texto"],
            "detalle_tecnico": {"cantidad_base": cantidad_base_lote},
        })


@pedidos_bp.post("/api/pedidos")
@requiere_token
@requiere_rol("VENDEDOR")
def crear_pedido():
    """Crea un pedido pendiente usando precios de las presentaciones vigentes."""
    datos = request.get_json(silent=True) or {}
    cliente_id = datos.get("cliente_id")
    items = datos.get("items")
    observaciones = datos.get("observaciones")
    try:
        ubicacion = validar_ubicacion_pedido(datos.get("ubicacion"))
    except ErrorValidacionPedido as error:
        return jsonify({"mensaje": str(error)}), 400
    tipo_precio = datos.get("tipo_precio", "MENOR")
    condicion_pago = datos.get("condicion_pago", "CONTADO")
    origen = datos.get("origen", "MANUAL")
    vendedor_id = request.usuario_actual["usuario_id"]
    if not es_entero_positivo(cliente_id):
        return jsonify({"mensaje": "cliente_id debe ser un entero positivo"}), 400
    if not isinstance(items, list) or not items:
        return jsonify({"mensaje": "Debe enviar al menos un item"}), 400
    if observaciones is not None and not isinstance(observaciones, str):
        return jsonify({"mensaje": "Las observaciones no son válidas"}), 400
    if not isinstance(tipo_precio, str) or tipo_precio not in TIPOS_PRECIO:
        return jsonify({"mensaje": "tipo_precio debe ser MENOR o MAYOR"}), 400
    if not isinstance(condicion_pago, str) or condicion_pago not in {"CONTADO", "CREDITO"}:
        return jsonify({"mensaje": "condicion_pago debe ser CONTADO o CREDITO"}), 400
    if not isinstance(origen, str) or origen not in {"MANUAL", "OCR"}:
        return jsonify({"mensaje": "origen debe ser MANUAL u OCR"}), 400

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            latitud_cliente, longitud_cliente, dia_visita = validar_cliente_asignado(
                cursor, cliente_id, vendedor_id
            )
            detalles = [
                validar_y_calcular_item(cursor, item, indice, tipo_precio)
                for indice, item in enumerate(items, start=1)
            ]
            total = sum((detalle["subtotal"] for detalle in detalles), Decimal("0"))
            ahora = ahora_lima()
            cursor.execute(
                """
                INSERT INTO pedidos (
                    cliente_id, vendedor_id, estado, origen, total, observaciones,
                    tipo_precio, condicion_pago, credito_autorizado_por,
                    credito_autorizado_en
                ) VALUES (
                    %s, %s, 'PENDIENTE', %s, %s, %s, %s, %s, %s,
                    CASE WHEN %s = 'CREDITO' THEN %s ELSE NULL END
                )
                RETURNING id
                """,
                (
                    cliente_id, vendedor_id, origen, total, observaciones, tipo_precio,
                    condicion_pago,
                    vendedor_id if condicion_pago == "CREDITO" else None,
                    condicion_pago,
                    ahora,
                ),
            )
            pedido_id = cursor.fetchone()[0]
            for detalle in detalles:
                cursor.execute(
                    """
                    INSERT INTO detalle_pedidos (
                        pedido_id, producto_id, presentacion_id, cantidad,
                        precio_unitario, subtotal, es_bonificacion
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        pedido_id,
                        detalle["producto_id"],
                        detalle["presentacion_id"],
                        detalle["cantidad"],
                        detalle["precio_unitario"],
                        detalle["subtotal"],
                        detalle["es_bonificacion"],
                    ),
                )
            cursor.execute(
                "SELECT radio_pedido_m, precision_max_m FROM parametros_monitoreo WHERE id=1"
            )
            parametros_visita = cursor.fetchone()
            if parametros_visita is None:
                raise ErrorValidacionPedido("No existe la configuración de visitas")
            radio_pedido, precision_max = map(float, parametros_visita)
            distancia = None
            sin_ubicacion = ubicacion is None
            precision_mala = sin_ubicacion or ubicacion["precision_metros"] > precision_max
            simulada = bool(ubicacion and ubicacion["simulada"])
            if ubicacion and latitud_cliente is not None and longitud_cliente is not None:
                distancia = distancia_haversine_m(
                    ubicacion["latitud"], ubicacion["longitud"],
                    latitud_cliente, longitud_cliente,
                )
            validada = (
                distancia is not None
                and distancia <= radio_pedido
                and not precision_mala
                and not simulada
            )
            fuera_de_ruta = DIAS_PEDIDO[ahora.weekday()] != dia_visita
            cursor.execute(
                """
                INSERT INTO visitas (
                    cliente_id, vendedor_id, fecha, hora_inicio, hora_fin,
                    latitud, longitud, distancia_metros, estado, observaciones,
                    origen, pedido_id, resultado, motivo_sin_compra,
                    precision_metros, ubicacion_simulada, fuera_de_ruta,
                    pedido_a_distancia, sin_ubicacion, verificacion_gps,
                    registrado_en
                ) VALUES (
                    %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                    'PEDIDO',%s,'CON_PEDIDO',NULL,%s,%s,%s,%s,%s,%s,%s
                )
                """,
                (
                    cliente_id, vendedor_id, ahora.date(), ahora.time(), ahora.time(),
                    ubicacion["latitud"] if ubicacion else None,
                    ubicacion["longitud"] if ubicacion else None,
                    distancia, "VALIDADA" if validada else "NO_VALIDADA",
                    observaciones, pedido_id,
                    ubicacion["precision_metros"] if ubicacion else None,
                    simulada, fuera_de_ruta, not validada, sin_ubicacion,
                    "PENDIENTE", ahora,
                ),
            )
        conexion.commit()
    except PermissionError as error:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": str(error)}), 403
    except ErrorValidacionPedido as error:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": str(error)}), 400
    except psycopg2.IntegrityError:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": "Los datos del pedido no cumplen las restricciones"}), 400
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al crear el pedido")
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify({
        "id": pedido_id,
        "total": float(total),
        "estado": "PENDIENTE",
        "tipo_precio": tipo_precio,
    }), 201


@pedidos_bp.get("/api/pedidos")
@requiere_token
def listar_pedidos():
    """Lista pedidos sin alterar la respuesta de lista que usa la app móvil."""
    rol = request.usuario_actual["rol"]
    usuario_id = request.usuario_actual["usuario_id"]
    estado = request.args.get("estado")
    tipo_precio = request.args.get("tipo_precio")
    condicion_pago = request.args.get("condicion_pago")
    origen = request.args.get("origen")
    if estado is not None and estado not in ESTADOS_PEDIDO:
        return jsonify({"mensaje": "El estado de pedido no es válido"}), 400
    if tipo_precio is not None and tipo_precio not in TIPOS_PRECIO:
        return jsonify({"mensaje": "tipo_precio debe ser MENOR o MAYOR"}), 400
    if condicion_pago is not None and condicion_pago not in {"CONTADO", "CREDITO"}:
        return jsonify({"mensaje": "condicion_pago debe ser CONTADO o CREDITO"}), 400
    if origen is not None and origen not in {"MANUAL", "OCR"}:
        return jsonify({"mensaje": "origen debe ser MANUAL u OCR"}), 400
    if rol not in ROLES_CON_ACCESO_TOTAL and rol != "VENDEDOR":
        return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403

    vendedor_id = request.args.get("vendedor_id")
    buscar = request.args.get("buscar", "").strip()
    desde = request.args.get("desde")
    hasta = request.args.get("hasta")
    limite_texto = request.args.get("limite", "20")
    pagina_texto = request.args.get("pagina", "1")
    try:
        limite = int(limite_texto)
        pagina = int(pagina_texto)
        if not 1 <= limite <= 100 or pagina < 1:
            raise ValueError
        fecha_desde = date.fromisoformat(desde) if desde else None
        fecha_hasta = date.fromisoformat(hasta) if hasta else None
        if fecha_desde and fecha_hasta and fecha_desde > fecha_hasta:
            raise ValueError
        vendedor_filtro = int(vendedor_id) if vendedor_id else None
        if vendedor_filtro is not None and vendedor_filtro <= 0:
            raise ValueError
    except ValueError:
        return jsonify({"mensaje": "Los filtros de fecha, vendedor o paginación no son válidos"}), 400

    condiciones = []
    parametros = []
    if rol == "VENDEDOR":
        condiciones.append("pe.vendedor_id = %s")
        parametros.append(usuario_id)
    elif vendedor_filtro is not None:
        condiciones.append("pe.vendedor_id = %s")
        parametros.append(vendedor_filtro)
    if estado is not None:
        condiciones.append("pe.estado = %s")
        parametros.append(estado)
    if tipo_precio is not None:
        condiciones.append("pe.tipo_precio = %s")
        parametros.append(tipo_precio)
    if condicion_pago is not None:
        condiciones.append("pe.condicion_pago = %s")
        parametros.append(condicion_pago)
    if origen is not None:
        condiciones.append("pe.origen = %s")
        parametros.append(origen)
    if buscar:
        condiciones.append("(c.nombre_negocio ILIKE %s OR pe.id::text ILIKE %s)")
        parametros.extend((f"%{buscar}%", f"%{buscar}%"))
    if fecha_desde:
        condiciones.append("pe.fecha_creacion::date >= %s")
        parametros.append(fecha_desde)
    if fecha_hasta:
        condiciones.append("pe.fecha_creacion::date <= %s")
        parametros.append(fecha_hasta)
    where = " WHERE " + " AND ".join(condiciones) if condiciones else ""

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT COUNT(*)
                FROM pedidos AS pe
                INNER JOIN clientes AS c ON c.id = pe.cliente_id
                """ + where,
                parametros,
            )
            total_resultados = cursor.fetchone()[0]
            cursor.execute(
                """
                SELECT pe.id, pe.cliente_id, c.nombre_negocio, pe.vendedor_id,
                       u.nombre, pe.estado, pe.origen, pe.total,
                       pe.observaciones, pe.fecha_creacion, pe.fecha_confirmacion,
                       pe.tipo_precio, pe.condicion_pago,
                       pe.credito_autorizado_por, au.nombre,
                       pe.credito_autorizado_en
                FROM pedidos AS pe
                INNER JOIN clientes AS c ON c.id = pe.cliente_id
                INNER JOIN usuarios AS u ON u.id = pe.vendedor_id
                LEFT JOIN usuarios AS au ON au.id = pe.credito_autorizado_por
                """ + where + " ORDER BY pe.fecha_creacion DESC, pe.id DESC LIMIT %s OFFSET %s",
                [*parametros, limite, (pagina - 1) * limite],
            )
            pedidos = [convertir_pedido(fila) for fila in cursor.fetchall()]
            for pedido in pedidos:
                pedido["condicion_editable"] = condicion_editable(
                    cursor,
                    pedido["id"],
                    pedido["estado"],
                    rol,
                    usuario_id,
                    pedido["vendedor_id"],
                )
            pedidos_por_id = {pedido["id"]: pedido for pedido in pedidos}
            obtener_detalles_pedidos(cursor, pedidos_por_id)
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al listar los pedidos")
    finally:
        if conexion is not None:
            conexion.close()
    respuesta = jsonify(pedidos)
    # Cabeceras adicionales: mantienen la lista JSON compatible con Flutter.
    respuesta.headers["X-Total-Resultados"] = str(total_resultados)
    respuesta.headers["X-Pagina"] = str(pagina)
    respuesta.headers["X-Limite"] = str(limite)
    return respuesta


@pedidos_bp.get("/api/pedidos/resumen")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def resumen_pedidos():
    """Resume los indicadores comerciales del panel de pedidos."""
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    COUNT(*) FILTER (
                        WHERE (COALESCE(fecha_confirmacion, fecha_creacion)
                               AT TIME ZONE 'America/Lima')::date
                              = (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date
                          AND estado = ANY(%s)
                    ),
                    COUNT(*) FILTER (WHERE estado = 'PENDIENTE'),
                    COALESCE(SUM(total) FILTER (
                        WHERE estado = ANY(%s)
                          AND date_trunc(
                              'month', COALESCE(fecha_confirmacion, fecha_creacion)
                                  AT TIME ZONE 'America/Lima'
                          ) = date_trunc(
                              'month', CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima'
                          )
                    ), 0),
                    COUNT(*) FILTER (
                        WHERE estado = 'CANCELADO'
                          AND date_trunc(
                              'month', COALESCE(fecha_confirmacion, fecha_creacion)
                                  AT TIME ZONE 'America/Lima'
                          ) = date_trunc(
                              'month', CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima'
                          )
                    )
                FROM pedidos
                """,
                (list(ESTADOS_VENTA), list(ESTADOS_VENTA)),
            )
            pedidos_hoy, pendientes, vendido_mes, cancelados_mes = cursor.fetchone()
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al obtener el resumen de pedidos")
    finally:
        if conexion is not None:
            conexion.close()
    return jsonify({
        "pedidos_hoy": pedidos_hoy,
        "pendientes": pendientes,
        "total_vendido_mes": float(vendido_mes),
        "cancelados_mes": cancelados_mes,
    })


@pedidos_bp.get("/api/pedidos/<int:pedido_id>")
@requiere_token
def obtener_pedido(pedido_id):
    """Obtiene un pedido y sus detalles respetando el control de acceso."""
    rol = request.usuario_actual["rol"]
    usuario_id = request.usuario_actual["usuario_id"]
    if rol not in ROLES_CON_ACCESO_TOTAL and rol != "VENDEDOR":
        return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            pedido_acceso = consultar_pedido_accesible(cursor, pedido_id, rol, usuario_id)
            if pedido_acceso is None:
                if rol == "VENDEDOR":
                    return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403
                return jsonify({"mensaje": "Pedido no encontrado"}), 404
            cursor.execute(
                """
                SELECT pe.id, pe.cliente_id, c.nombre_negocio, pe.vendedor_id,
                       u.nombre, pe.estado, pe.origen, pe.total,
                        pe.observaciones, pe.fecha_creacion, pe.fecha_confirmacion,
                        pe.tipo_precio, pe.condicion_pago,
                        pe.credito_autorizado_por, au.nombre,
                        pe.credito_autorizado_en
                FROM pedidos AS pe
                INNER JOIN clientes AS c ON c.id = pe.cliente_id
                INNER JOIN usuarios AS u ON u.id = pe.vendedor_id
                LEFT JOIN usuarios AS au ON au.id = pe.credito_autorizado_por
                WHERE pe.id = %s
                """,
                (pedido_id,),
            )
            pedido = convertir_pedido(cursor.fetchone())
            pedido["condicion_editable"] = condicion_editable(
                cursor,
                pedido_id,
                pedido["estado"],
                rol,
                usuario_id,
                pedido["vendedor_id"],
            )
            obtener_detalles_pedidos(cursor, {pedido_id: pedido})
            agregar_historial_condicion(cursor, pedido, rol, usuario_id)
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al consultar el pedido")
    finally:
        if conexion is not None:
            conexion.close()
    return jsonify(pedido)


@pedidos_bp.get("/api/pedidos/<int:pedido_id>/entrega")
@requiere_token
def obtener_entrega_del_pedido(pedido_id):
    """Devuelve el bloque de entrega con datos del receptor protegidos por rol."""
    rol = request.usuario_actual["rol"]
    usuario_id = request.usuario_actual["usuario_id"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            estado, entrega = construir_bloque_entrega(
                cursor, pedido_id, rol, usuario_id
            )
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al consultar la entrega del pedido")
    finally:
        if conexion is not None:
            conexion.close()
    if estado == "NOT_FOUND":
        return jsonify({"mensaje": "Pedido no encontrado"}), 404
    if estado == "FORBIDDEN":
        return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403
    return jsonify({"entrega": entrega})


@pedidos_bp.put("/api/pedidos/<int:pedido_id>/condicion-pago")
@requiere_token
@requiere_rol("VENDEDOR", "GERENTE", "ADMIN")
def cambiar_condicion_pago(pedido_id):
    """Cambia la condición mediante fn_cambiar_condicion_pago."""
    datos = request.get_json(silent=True) or {}
    condicion = datos.get("condicion_pago")
    motivo = datos.get("motivo")
    if not isinstance(condicion, str) or condicion not in {"CONTADO", "CREDITO"}:
        return jsonify({"mensaje": "condicion_pago debe ser CONTADO o CREDITO"}), 400
    if motivo is not None and not isinstance(motivo, str):
        return jsonify({"mensaje": "El motivo debe ser texto"}), 400

    rol = request.usuario_actual["rol"]
    usuario_id = request.usuario_actual["usuario_id"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            acceso = consultar_pedido_accesible(
                cursor, pedido_id, rol, usuario_id, bloquear=False
            )
            if acceso is None:
                if rol == "VENDEDOR":
                    conexion.rollback()
                    return jsonify({"mensaje": "No tienes permisos para este pedido"}), 403
                conexion.rollback()
                return jsonify({"mensaje": "Pedido no encontrado"}), 404
            cursor.execute(
                "SELECT fn_cambiar_condicion_pago(%s,%s,%s,%s)",
                (pedido_id, usuario_id, condicion, motivo),
            )
            cursor.fetchone()
            cursor.execute(
                """
                SELECT p.id, p.cliente_id, c.nombre_negocio, p.vendedor_id,
                       v.nombre, p.estado, p.origen, p.total, p.observaciones,
                       p.fecha_creacion, p.fecha_confirmacion, p.tipo_precio,
                       p.condicion_pago, p.credito_autorizado_por, au.nombre,
                       p.credito_autorizado_en
                FROM pedidos p
                JOIN clientes c ON c.id = p.cliente_id
                JOIN usuarios v ON v.id = p.vendedor_id
                LEFT JOIN usuarios au ON au.id = p.credito_autorizado_por
                WHERE p.id = %s
                """,
                (pedido_id,),
            )
            pedido = convertir_pedido(cursor.fetchone())
            pedido["condicion_editable"] = condicion_editable(
                cursor,
                pedido_id,
                pedido["estado"],
                rol,
                usuario_id,
                pedido["vendedor_id"],
            )
        conexion.commit()
        return jsonify({
            "id": pedido["id"],
            "condicion_pago": pedido["condicion_pago"],
            "estado": pedido["estado"],
            "credito_autorizado_por": pedido["credito_autorizado_por"],
            "credito_autorizado_en": pedido["credito_autorizado_en"],
            "condicion_editable": pedido["condicion_editable"],
        })
    except psycopg2.Error as error:
        if conexion is not None:
            conexion.rollback()
        mensaje, estado = estado_error_sql(error)
        if estado == 500:
            return respuesta_error_bd("Error al cambiar la condición de pago")
        return jsonify({"mensaje": mensaje}), estado
    except ConnectionError:
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al cambiar la condición de pago")
    finally:
        if conexion is not None:
            conexion.close()


@pedidos_bp.put("/api/pedidos/<int:pedido_id>/confirmar")
@requiere_token
@requiere_rol("VENDEDOR", "GERENTE", "ADMIN")
def confirmar_pedido(pedido_id):
    """Confirma un pedido mediante la función SQL que aplica FEFO."""
    usuario_id = request.usuario_actual["usuario_id"]
    rol = request.usuario_actual["rol"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            pedido = consultar_pedido_accesible(
                cursor, pedido_id, rol, usuario_id
            )
            if pedido is None:
                conexion.rollback()
                return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403
            try:
                cursor.execute(
                    "SELECT fn_confirmar_pedido(%s, %s)",
                    (pedido_id, usuario_id),
                )
            except psycopg2.Error as error:
                conexion.rollback()
                return jsonify(
                    {"mensaje": mensaje_stock_insuficiente(cursor, error)}
                ), 409
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al confirmar el pedido")
    finally:
        if conexion is not None:
            conexion.close()
    return jsonify({"mensaje": "Pedido confirmado correctamente"})


@pedidos_bp.put("/api/pedidos/<int:pedido_id>/cancelar")
@requiere_token
def cancelar_pedido(pedido_id):
    """Cancela mediante la función SQL y devuelve stock al mismo lote si aplica."""
    rol = request.usuario_actual["rol"]
    usuario_id = request.usuario_actual["usuario_id"]
    if rol not in ROLES_CON_ACCESO_TOTAL and rol != "VENDEDOR":
        return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            pedido = consultar_pedido_accesible(cursor, pedido_id, rol, usuario_id)
            if pedido is None:
                conexion.rollback()
                if rol == "VENDEDOR":
                    return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403
                return jsonify({"mensaje": "Pedido no encontrado"}), 404
            try:
                cursor.execute(
                    "SELECT fn_cancelar_pedido(%s, %s)",
                    (pedido_id, usuario_id),
                )
            except psycopg2.Error as error:
                conexion.rollback()
                return jsonify({"mensaje": mensaje_error_postgresql(error)}), 409
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al cancelar el pedido")
    finally:
        if conexion is not None:
            conexion.close()
    return jsonify({"mensaje": "Pedido cancelado correctamente"})
