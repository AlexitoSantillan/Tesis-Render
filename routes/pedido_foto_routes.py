"""Analisis de notas de pedido por foto; no crea pedidos."""

import psycopg2
from flask import Blueprint, current_app, jsonify, request

from database import get_connection
from services.llm_proveedor import ErrorProveedor, crear_proveedor
from services.imagen_nota import ImagenInvalida, preparar_imagen_nota
from utils.decorators import requiere_rol, requiere_token
from utils.tiempo import ahora_lima


pedido_foto_bp = Blueprint("pedido_foto", __name__)
MAX_FOTOS_DIA = 5
MAX_CANTIDAD = 999
ADVISORY_NAMESPACE = 140022


def _catalogo(cursor):
    """Obtiene solo combinaciones activas, vendibles y no bonificables."""
    cursor.execute(
        """
        SELECT pp.producto_id, pp.presentacion_id,
               p.nombre, pr.nombre, p.codigo,
               pp.equivalencia, COALESCE(v.stock_vendible_base, 0)
        FROM producto_presentaciones AS pp
        INNER JOIN productos AS p ON p.id = pp.producto_id
        INNER JOIN presentaciones AS pr ON pr.id = pp.presentacion_id
        LEFT JOIN v_productos_stock AS v ON v.producto_id = pp.producto_id
        WHERE p.activo = TRUE
          AND pp.activo = TRUE
          AND pp.vendible = TRUE
          AND COALESCE(pp.solo_bonificacion, FALSE) = FALSE
          AND pr.activo = TRUE
        ORDER BY p.nombre, pp.presentacion_id
        """
    )
    filas = cursor.fetchall()
    resultado = []
    for producto_id, presentacion_id, nombre_producto, nombre_presentacion, codigo, equivalencia, stock_base in filas:
        equivalencia = int(equivalencia or 1)
        stock_base = max(0, int(stock_base or 0))
        resultado.append({
            "producto_id": producto_id,
            "presentacion_id": presentacion_id,
            "nombre_producto": nombre_producto,
            "nombre_presentacion": nombre_presentacion,
            "codigo": codigo or "",
            "equivalencia": equivalencia,
            "stock_disponible": stock_base // equivalencia,
        })
    return resultado


def _no_reconocido(linea, motivo):
    return {
        "texto_original": linea.get("texto_original"),
        "motivo": motivo,
    }


def _normalizar_borrador(resultado, catalogo):
    """Valida ids/cantidades y agrega stock sin confiar en Claude."""
    por_clave = {(fila["producto_id"], fila["presentacion_id"]): fila for fila in catalogo}
    por_producto = {fila["producto_id"] for fila in catalogo}
    lineas = []
    no_reconocidos = []

    def procesar(linea, es_descartada=False):
        if not isinstance(linea, dict):
            no_reconocidos.append({"texto_original": None, "motivo": "Línea inválida"})
            return
        producto_id = linea.get("producto_id")
        presentacion_id = linea.get("presentacion_id")
        candidatos = linea.get("candidatos") or []
        cantidad = linea.get("cantidad")
        catalogo_fila = None
        ids = (producto_id, presentacion_id)
        if any(valor is not None and (isinstance(valor, bool) or not isinstance(valor, int)) for valor in ids):
            no_reconocidos.append(_no_reconocido(linea, "Los identificadores no son válidos"))
            return
        if (
            not isinstance(candidatos, list)
            or len(candidatos) > 3
            or any(isinstance(candidato, bool) or not isinstance(candidato, int) for candidato in candidatos)
        ):
            no_reconocidos.append(_no_reconocido(linea, "La lista de candidatos no es válida"))
            return
        if any(candidato not in por_producto for candidato in candidatos):
            no_reconocidos.append(_no_reconocido(linea, "Contiene candidatos que no existen"))
            return
        if producto_id is not None and presentacion_id is not None:
            catalogo_fila = por_clave.get((producto_id, presentacion_id))
            if catalogo_fila is None:
                no_reconocidos.append(_no_reconocido(linea, "Producto o presentación no reconocidos"))
                return
        elif producto_id is not None or presentacion_id is not None:
            no_reconocidos.append(_no_reconocido(linea, "Producto o presentación incompletos"))
            return
        if cantidad is not None and (
            not isinstance(cantidad, int) or isinstance(cantidad, bool)
            or cantidad <= 0 or cantidad > MAX_CANTIDAD
        ):
            no_reconocidos.append(_no_reconocido(linea, "La cantidad debe estar entre 1 y 999"))
            return

        salida = dict(linea)
        if catalogo_fila is None:
            salida["sin_stock"] = False
            salida["stock_disponible"] = None
        else:
            stock_disponible = catalogo_fila["stock_disponible"]
            salida["sin_stock"] = bool(stock_disponible <= 0)
            salida["stock_disponible"] = stock_disponible
        if es_descartada:
            descartadas.append(salida)
        else:
            lineas.append(salida)

    descartadas = []
    for linea in resultado.get("lineas", []):
        procesar(linea)
    for linea in resultado.get("descartadas", []):
        procesar(linea, es_descartada=True)

    return {
        "cliente_texto": resultado.get("cliente_texto"),
        "lineas": lineas,
        "descartadas": descartadas,
        "no_reconocidos": no_reconocidos,
        "observaciones": resultado.get("observaciones"),
    }


def _error_bd(mensaje):
    current_app.logger.exception(mensaje)
    return jsonify({"mensaje": "No se pudo analizar la nota en este momento"}), 500


@pedido_foto_bp.post("/api/pedidos/foto/analizar")
@requiere_token
@requiere_rol("VENDEDOR")
def analizar_pedido_foto():
    """Devuelve un borrador OCR sin crear pedido ni guardar la imagen."""
    archivo = request.files.get("foto")
    if archivo is None:
        return jsonify({"mensaje": "Debes enviar una foto de la nota"}), 400
    try:
        imagen = preparar_imagen_nota(archivo.read())
    except ImagenInvalida as error:
        return jsonify({"mensaje": str(error)}), 400

    vendedor_id = request.usuario_actual["usuario_id"]
    fecha_hoy = ahora_lima().date()
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(%s, %s)",
                (ADVISORY_NAMESPACE, vendedor_id),
            )
            cursor.execute(
                "SELECT COUNT(*) FROM pedido_foto_usos WHERE vendedor_id = %s AND fecha = %s",
                (vendedor_id, fecha_hoy),
            )
            usados = int(cursor.fetchone()[0])
            if usados >= MAX_FOTOS_DIA:
                conexion.rollback()
                return jsonify({
                    "mensaje": "Llegaste al límite de 5 fotos por hoy",
                    "fotos_restantes_hoy": 0,
                }), 429

            catalogo = _catalogo(cursor)
            if not catalogo:
                conexion.rollback()
                return jsonify({"mensaje": "No hay productos disponibles para reconocer"}), 503
            proveedor = crear_proveedor()
            resultado = proveedor.analizar_nota_pedido(imagen.bytes_jpeg, catalogo)
            if (
                not isinstance(resultado, dict)
                or not resultado.get("ok")
                or not isinstance(resultado.get("lineas"), list)
                or not isinstance(resultado.get("descartadas"), list)
            ):
                conexion.rollback()
                return jsonify({
                    "mensaje": "No se pudo interpretar la nota. Toma otra foto más clara.",
                }), 422

            borrador = _normalizar_borrador(resultado, catalogo)
            cursor.execute(
                """
                INSERT INTO pedido_foto_usos
                    (vendedor_id, fecha, tokens_entrada, tokens_salida, modelo)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (
                    vendedor_id,
                    fecha_hoy,
                    int(resultado.get("tokens_entrada") or 0),
                    int(resultado.get("tokens_salida") or 0),
                    str(resultado.get("modelo") or "desconocido")[:120],
                ),
            )
            conexion.commit()
            borrador["fotos_restantes_hoy"] = MAX_FOTOS_DIA - usados - 1
            return jsonify(borrador), 200
    except ErrorProveedor:
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": "El servicio de análisis no está disponible. Intenta nuevamente."}), 503
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return _error_bd("No se pudo analizar la nota de pedido")
    except (TypeError, ValueError):
        if conexion is not None:
            conexion.rollback()
        return jsonify({"mensaje": "La nota no pudo validarse correctamente"}), 422
    finally:
        if conexion is not None:
            conexion.close()
