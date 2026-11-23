"""Rutas para el registro y consulta de clientes."""

import psycopg2
from flask import Blueprint, current_app, jsonify, request

from database import get_connection
from services.ventas_reglas import ESTADOS_VENTA
from utils.decorators import requiere_rol, requiere_token
from utils.documentos import normalizar_documento, validar_dni, validar_ruc
from utils.tiempo import ahora_lima


clientes_bp = Blueprint("clientes", __name__)
DIAS_VISITA_VALIDOS = {
    "LUNES",
    "MARTES",
    "MIERCOLES",
    "JUEVES",
    "VIERNES",
    "SABADO",
    "DOMINGO",
}
DIAS_VISITA_ORDEN = (
    "LUNES",
    "MARTES",
    "MIERCOLES",
    "JUEVES",
    "VIERNES",
    "SABADO",
    "DOMINGO",
)
ROLES_CON_ACCESO_TOTAL = {"GERENTE", "ADMIN"}


def respuesta_error_bd(mensaje_log: str):
    """Registra un error de base de datos y genera una respuesta uniforme."""
    current_app.logger.exception(mensaje_log)
    return jsonify({"mensaje": "Error interno del servidor"}), 500


def convertir_cliente(fila_cliente):
    """Convierte una fila SQL al formato de respuesta de la API."""
    (
        cliente_id,
        nombre_negocio,
        representante,
        telefono,
        direccion,
        ruta,
        latitud,
        longitud,
        foto_url,
        activo,
        dia_visita,
        vendedor_nombre,
        tipo_documento,
        numero_documento,
        razon_social,
        direccion_fiscal,
        estado_sunat,
        condicion_sunat,
        documento_verificado,
        documento_verificado_en,
    ) = fila_cliente
    return {
        "id": cliente_id,
        "nombre_negocio": nombre_negocio,
        "representante": representante,
        "telefono": telefono,
        "direccion": direccion,
        "ruta": ruta,
        "latitud": float(latitud) if latitud is not None else None,
        "longitud": float(longitud) if longitud is not None else None,
        "foto_url": foto_url,
        "activo": activo,
        "dia_visita": dia_visita,
        "vendedor_nombre": vendedor_nombre,
        "tipo_documento": tipo_documento,
        "numero_documento": numero_documento,
        "razon_social": razon_social,
        "direccion_fiscal": direccion_fiscal,
        "estado_sunat": estado_sunat,
        "condicion_sunat": condicion_sunat,
        "documento_verificado": bool(documento_verificado),
        "documento_verificado_en": _fecha_iso(documento_verificado_en),
    }


def es_coordenada_valida(valor):
    """Verifica que una coordenada sea un numero JSON valido."""
    return isinstance(valor, (int, float)) and not isinstance(valor, bool)


def _parsear_filtros_gestion():
    """Valida y normaliza los filtros de la vista de gestion de clientes."""
    estado = request.args.get("estado", "activos").strip().lower()
    if estado not in {"activos", "inactivos", "todos"}:
        return None, "El estado debe ser activos, inactivos o todos"

    vendedor_raw = request.args.get("vendedor_id")
    vendedor_id = None
    sin_asignar = False
    if vendedor_raw is not None:
        vendedor_raw = vendedor_raw.strip()
        if vendedor_raw.lower() == "sin_asignar":
            sin_asignar = True
        else:
            try:
                vendedor_id = int(vendedor_raw)
            except (TypeError, ValueError):
                return None, "vendedor_id debe ser un entero positivo o sin_asignar"
            if vendedor_id <= 0:
                return None, "vendedor_id debe ser un entero positivo o sin_asignar"

    dia_visita = request.args.get("dia_visita")
    if dia_visita is not None:
        dia_visita = dia_visita.strip().upper()
        if dia_visita not in DIAS_VISITA_VALIDOS:
            return None, "dia_visita debe ser un día de LUNES a DOMINGO"

    filtros_ids = {}
    for nombre_filtro in ("zona_id", "ruta_id"):
        valor = request.args.get(nombre_filtro)
        if valor in (None, ""):
            filtros_ids[nombre_filtro] = None
            continue
        try:
            valor = int(valor)
        except (TypeError, ValueError):
            return None, f"{nombre_filtro} debe ser un entero positivo"
        if valor <= 0:
            return None, f"{nombre_filtro} debe ser un entero positivo"
        filtros_ids[nombre_filtro] = valor

    documento = request.args.get("documento", "").strip().lower()
    if documento and documento not in {"sin_documento", "dni", "ruc"}:
        return None, "documento debe ser sin_documento, dni o ruc"

    q = request.args.get("q", "").strip()
    if len(q) > 100:
        return None, "q no puede superar los 100 caracteres"
    q = q or None

    try:
        pagina = int(request.args.get("pagina", "1"))
    except (TypeError, ValueError):
        return None, "pagina debe ser un entero mayor o igual que 1"
    if pagina < 1:
        return None, "pagina debe ser un entero mayor o igual que 1"

    try:
        limite = int(request.args.get("limite", "20"))
    except (TypeError, ValueError):
        return None, "limite debe ser un entero entre 1 y 100"
    if limite < 1 or limite > 100:
        return None, "limite debe ser un entero entre 1 y 100"

    return {
        "estado": estado,
        "vendedor_id": vendedor_id,
        "sin_asignar": sin_asignar,
        "dia_visita": dia_visita,
        **filtros_ids,
        "documento": documento or None,
        "q": q,
        "pagina": pagina,
        "limite": limite,
    }, None


def _condiciones_gestion(filtros, incluir_estado=True):
    """Construye condiciones SQL fijas y parametros totalmente parametrizados."""
    condiciones = []
    parametros = []
    if incluir_estado and filtros["estado"] != "todos":
        condiciones.append("c.activo = %s")
        parametros.append(filtros["estado"] == "activos")
    if filtros["vendedor_id"] is not None:
        condiciones.append("ac.vendedor_id = %s")
        parametros.append(filtros["vendedor_id"])
    elif filtros["sin_asignar"]:
        condiciones.append("ac.id IS NULL")
    if filtros["dia_visita"] is not None:
        condiciones.append("ac.dia_visita = %s")
        parametros.append(filtros["dia_visita"])
    if filtros.get("zona_id") is not None:
        condiciones.append("z.id = %s")
        parametros.append(filtros["zona_id"])
    if filtros.get("ruta_id") is not None:
        condiciones.append("r.id = %s")
        parametros.append(filtros["ruta_id"])
    if filtros.get("documento") is not None:
        valor_documento = filtros["documento"].upper()
        condiciones.append("c.tipo_documento = %s")
        parametros.append(valor_documento)
    if filtros["q"] is not None:
        patron = f"%{filtros['q']}%"
        condiciones.append(
            "(c.nombre_negocio ILIKE %s "
            "OR COALESCE(c.representante, '') ILIKE %s "
            "OR COALESCE(c.telefono, '') ILIKE %s "
            "OR COALESCE(c.numero_documento, '') ILIKE %s "
            "OR COALESCE(c.razon_social, '') ILIKE %s)"
        )
        parametros.extend((patron, patron, patron, patron, patron))
    return condiciones, parametros


def _serializar_cliente_gestion(fila):
    (
        cliente_id,
        nombre_negocio,
        representante,
        telefono,
        direccion,
        ruta,
        activo,
        creado_en,
        latitud,
        longitud,
        vendedor_id,
        vendedor_nombre,
        dia_visita,
        asignacion_id,
        zona_id,
        zona_nombre,
        ruta_id,
        ruta_nombre,
        tipo_documento,
        numero_documento,
        razon_social,
        direccion_fiscal,
        estado_sunat,
        condicion_sunat,
        documento_verificado,
        documento_verificado_en,
    ) = fila
    return {
        "id": cliente_id,
        "nombre_negocio": nombre_negocio,
        "representante": representante,
        "telefono": telefono,
        "direccion": direccion,
        "ruta": ruta,
        "activo": activo,
        "creado_en": creado_en.isoformat() if creado_en is not None else None,
        "latitud": float(latitud) if latitud is not None else None,
        "longitud": float(longitud) if longitud is not None else None,
        "tiene_coordenadas": latitud is not None and longitud is not None,
        "vendedor": (
            {"id": vendedor_id, "nombre": vendedor_nombre}
            if vendedor_id is not None
            else None
        ),
        "dia_visita": dia_visita,
        "asignacion_id": asignacion_id,
        "zona": {"id": zona_id, "nombre": zona_nombre} if zona_id is not None else None,
        "ruta_detalle": {"id": ruta_id, "nombre": ruta_nombre} if ruta_id is not None else None,
        "tipo_documento": tipo_documento,
        "numero_documento": numero_documento,
        "razon_social": razon_social,
        "direccion_fiscal": direccion_fiscal,
        "estado_sunat": estado_sunat,
        "condicion_sunat": condicion_sunat,
        "documento_verificado": bool(documento_verificado),
        "documento_verificado_en": _fecha_iso(documento_verificado_en),
    }


def _importe_cliente(valor):
    """Serializa importes del detalle con dos decimales y sin exponer Decimal."""
    return round(float(valor or 0), 2)


def _fecha_iso(valor):
    return valor.isoformat() if valor is not None else None


def _dia_actual_lima():
    return DIAS_VISITA_ORDEN[ahora_lima().weekday()]


DOCUMENTOS_TIPOS = {"SIN_DOCUMENTO", "DNI", "RUC"}


def _validar_datos_documento(datos, documento_actual=None):
    """Valida y normaliza los campos documentarios recibidos por la API."""
    claves_documento = {
        "tipo_documento",
        "numero_documento",
        "razon_social",
        "direccion_fiscal",
        "confirmar_duplicado",
    }
    if not any(clave in datos for clave in claves_documento):
        if documento_actual is not None:
            return {
                "tipo_documento": documento_actual[0],
                "numero_documento": documento_actual[1],
                "razon_social": documento_actual[2],
                "direccion_fiscal": documento_actual[3],
            }, None
        return {
            "tipo_documento": "SIN_DOCUMENTO",
            "numero_documento": None,
            "razon_social": None,
            "direccion_fiscal": None,
        }, None

    tipo = datos.get(
        "tipo_documento",
        documento_actual[0] if documento_actual is not None else "SIN_DOCUMENTO",
    )
    if not isinstance(tipo, str):
        return None, "tipo_documento debe ser SIN_DOCUMENTO, DNI o RUC"
    tipo = tipo.strip().upper()
    if tipo not in DOCUMENTOS_TIPOS:
        return None, "tipo_documento debe ser SIN_DOCUMENTO, DNI o RUC"

    numero_recibido = datos.get(
        "numero_documento",
        documento_actual[1] if documento_actual is not None else None,
    )
    if numero_recibido is not None and not isinstance(numero_recibido, str):
        return None, "numero_documento debe ser texto"
    numero = normalizar_documento(numero_recibido) if numero_recibido is not None else None

    razon_recibida = datos.get(
        "razon_social",
        documento_actual[2] if documento_actual is not None else None,
    )
    direccion_recibida = datos.get(
        "direccion_fiscal",
        documento_actual[3] if documento_actual is not None else None,
    )
    if razon_recibida is not None and not isinstance(razon_recibida, str):
        return None, "razon_social debe ser texto"
    if direccion_recibida is not None and not isinstance(direccion_recibida, str):
        return None, "direccion_fiscal debe ser texto"
    razon = razon_recibida.strip() if isinstance(razon_recibida, str) else None
    direccion = direccion_recibida.strip() if isinstance(direccion_recibida, str) else None
    if razon is not None and len(razon) > 200:
        return None, "razon_social no puede superar los 200 caracteres"
    if direccion is not None and len(direccion) > 250:
        return None, "direccion_fiscal no puede superar los 250 caracteres"

    if tipo == "SIN_DOCUMENTO":
        return {
            "tipo_documento": tipo,
            "numero_documento": None,
            "razon_social": None,
            "direccion_fiscal": None,
        }, None
    if not numero:
        return None, f"El {tipo} es obligatorio"
    if tipo == "DNI" and not validar_dni(numero):
        return None, "El DNI no es válido: revisa el número"
    if tipo == "RUC":
        if not validar_ruc(numero):
            return None, "El RUC no es válido: revisa el número"
        if not razon:
            return None, "La razón social es obligatoria para un RUC"
    return {
        "tipo_documento": tipo,
        "numero_documento": numero,
        "razon_social": razon,
        "direccion_fiscal": direccion,
    }, None


def _buscar_documento_duplicado(cursor, tipo_documento, numero_documento, excluir_id=None):
    if tipo_documento == "SIN_DOCUMENTO" or not numero_documento:
        return None
    consulta = """
        SELECT id, nombre_negocio
        FROM clientes
        WHERE activo = TRUE
          AND tipo_documento = %s
          AND numero_documento = %s
    """
    parametros = [tipo_documento, numero_documento]
    if excluir_id is not None:
        consulta += " AND id <> %s"
        parametros.append(excluir_id)
    consulta += " ORDER BY id LIMIT 1"
    cursor.execute(consulta, parametros)
    return cursor.fetchone()


@clientes_bp.post("/api/clientes")
@requiere_token
@requiere_rol("VENDEDOR")
def crear_cliente():
    """Registra un cliente y lo asigna al vendedor autenticado."""
    datos = request.get_json(silent=True) or {}
    nombre_negocio = datos.get("nombre_negocio")
    dia_visita = datos.get("dia_visita")
    latitud = datos.get("latitud")
    longitud = datos.get("longitud")
    foto_url = datos.get("foto_url")
    ruta_id = datos.get("ruta_id")
    usa_ruta = "ruta_id" in datos and ruta_id is not None
    if not usa_ruta:
        return jsonify({"codigo": "RUTA_REQUERIDA", "mensaje": "ruta_id es obligatorio: selecciona una ruta asignada"}), 400

    if usa_ruta:
        try:
            if isinstance(ruta_id, bool):
                raise ValueError
            if isinstance(ruta_id, float) and not ruta_id.is_integer():
                raise ValueError
            ruta_id = int(ruta_id)
            if ruta_id <= 0:
                raise ValueError
        except (TypeError, ValueError):
            return jsonify({"mensaje": "ruta_id debe ser un entero positivo"}), 400

    if isinstance(dia_visita, str):
        dia_visita = dia_visita.strip().upper()

    if (
        not isinstance(nombre_negocio, str)
        or not nombre_negocio.strip()
        or (usa_ruta and dia_visita is not None and dia_visita not in DIAS_VISITA_VALIDOS)
        or not es_coordenada_valida(latitud)
        or not es_coordenada_valida(longitud)
        or (foto_url is not None and not isinstance(foto_url, str))
    ):
        return jsonify({"mensaje": "Datos de cliente inválidos"}), 400

    campos_texto_opcionales = ("representante", "telefono", "direccion", "ruta")
    if any(
        datos.get(campo) is not None and not isinstance(datos.get(campo), str)
        for campo in campos_texto_opcionales
    ):
        return jsonify({"mensaje": "Datos de cliente inválidos"}), 400

    if "confirmar_duplicado" in datos and not isinstance(
        datos["confirmar_duplicado"], bool
    ):
        return jsonify({"mensaje": "confirmar_duplicado debe ser booleano"}), 400
    documento, error_documento = _validar_datos_documento(datos)
    if error_documento:
        return jsonify({"mensaje": error_documento}), 400

    vendedor_id = request.usuario_actual["usuario_id"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            ruta_nombre = None
            fecha_inicio = None
            if usa_ruta:
                cursor.execute(
                    """
                    SELECT r.nombre, r.activo, z.activo
                    FROM rutas AS r
                    JOIN zonas AS z ON z.id = r.zona_id
                    WHERE r.id = %s
                    FOR SHARE
                    """,
                    (ruta_id,),
                )
                ruta = cursor.fetchone()
                if ruta is None:
                    return jsonify({
                        "codigo": "RUTA_NO_ASIGNADA",
                        "mensaje": "La ruta no existe o no está asignada a este vendedor",
                    }), 409
                ruta_nombre, ruta_activa, zona_activa = ruta
                if not ruta_activa:
                    return jsonify({
                        "codigo": "RUTA_INACTIVA",
                        "mensaje": "La ruta seleccionada está inactiva",
                    }), 409
                if not zona_activa:
                    return jsonify({
                        "codigo": "ZONA_INACTIVA",
                        "mensaje": "La zona de la ruta seleccionada está inactiva",
                    }), 409

                cursor.execute(
                    """
                    SELECT id, dia_visita
                    FROM ruta_vendedores
                    WHERE ruta_id = %s
                      AND vendedor_id = %s
                      AND activo = TRUE
                    ORDER BY id
                    """,
                    (ruta_id, vendedor_id),
                )
                asignaciones_ruta = cursor.fetchall()
                if not asignaciones_ruta:
                    return jsonify({
                        "codigo": "RUTA_NO_ASIGNADA",
                        "mensaje": "No tienes esa ruta asignada actualmente",
                    }), 409

                dia_hoy = _dia_actual_lima()
                cursor.execute(
                    """
                    SELECT rv.dia_visita
                    FROM ruta_vendedores AS rv
                    JOIN rutas AS r ON r.id = rv.ruta_id AND r.activo = TRUE
                    JOIN zonas AS z ON z.id = r.zona_id AND z.activo = TRUE
                    WHERE rv.vendedor_id = %s AND rv.activo = TRUE
                    """,
                    (vendedor_id,),
                )
                dias_hoy = {fila[0] for fila in cursor.fetchall() if fila[0] == dia_hoy}
                if not dias_hoy:
                    return jsonify({
                        "mensaje": f"Hoy ({dia_hoy}) no tienes una ruta asignada. No puedes registrar clientes hoy.",
                    }), 409
                if not any(fila[1] == dia_hoy for fila in asignaciones_ruta):
                    dia_ruta = asignaciones_ruta[0][1]
                    return jsonify({
                        "codigo": "RUTA_FUERA_DE_DIA",
                        "mensaje": f"Hoy es {dia_hoy} y esa ruta es de {dia_ruta}. Solo puedes registrar clientes en la ruta del día.",
                    }), 409
                if dia_visita is None:
                    dia_visita = dia_hoy
                elif not any(fila[1] == dia_visita for fila in asignaciones_ruta):
                    return jsonify({
                        "codigo": "RUTA_NO_ASIGNADA",
                        "mensaje": f"La ruta no está asignada a este vendedor el día {dia_visita}",
                    }), 409
                if dia_visita != dia_hoy:
                    return jsonify({
                        "codigo": "RUTA_FUERA_DE_DIA",
                        "mensaje": f"Hoy es {dia_hoy} y esa ruta es de {dia_visita}. Solo puedes registrar clientes en la ruta del día.",
                    }), 409
                fecha_inicio = ahora_lima().date()

            duplicado = _buscar_documento_duplicado(
                cursor,
                documento["tipo_documento"],
                documento["numero_documento"],
            )
            if duplicado and not datos.get("confirmar_duplicado", False):
                return jsonify(
                    {
                        "mensaje": (
                            f"Ya existe un cliente con este "
                            f"{documento['tipo_documento']}: {duplicado[1]}"
                        ),
                        "codigo": "DOCUMENTO_DUPLICADO",
                    }
                ), 409
            cursor.execute(
                """
                INSERT INTO clientes (
                    nombre_negocio, representante, telefono, direccion, ruta,
                    latitud, longitud, foto_url, tipo_documento,
                    numero_documento, razon_social, direccion_fiscal
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, nombre_negocio
                """,
                (
                    nombre_negocio.strip(),
                    datos.get("representante"),
                    datos.get("telefono"),
                    datos.get("direccion"),
                    ruta_nombre if usa_ruta else datos.get("ruta"),
                    float(latitud),
                    float(longitud),
                    foto_url,
                    documento["tipo_documento"],
                    documento["numero_documento"],
                    documento["razon_social"],
                    documento["direccion_fiscal"],
                ),
            )
            cliente_id, nombre_creado = cursor.fetchone()
            cursor.execute(
                """
                INSERT INTO asignaciones_clientes (
                    cliente_id, vendedor_id, dia_visita, fecha_inicio, activo, ruta_id
                )
                VALUES (%s, %s, %s, COALESCE(%s, CURRENT_DATE), TRUE, %s)
                """,
                 (cliente_id, vendedor_id, dia_visita, fecha_inicio, ruta_id),
            )
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al crear y asignar el cliente")
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify(
        {
            "cliente_id": cliente_id,
            "nombre_negocio": nombre_creado,
            "dia_visita": dia_visita,
            "ruta_id": ruta_id,
            **documento,
        }
    ), 201


@clientes_bp.get("/api/clientes")
@requiere_token
def listar_clientes():
    """Lista clientes segun el alcance del rol autenticado."""
    rol = request.usuario_actual["rol"]
    vendedor_id = request.usuario_actual["usuario_id"]
    estado = request.args.get("estado", "activos")
    filtros_estado = {
        "activos": "c.activo = TRUE",
        "inactivos": "c.activo = FALSE",
        "todos": "",
    }

    if estado not in filtros_estado:
        return jsonify(
            {"mensaje": "El estado debe ser activos, inactivos o todos"}
        ), 400

    filtro_activo = filtros_estado[estado]
    condicion_activo_vendedor = (
        f" AND {filtro_activo}" if filtro_activo else ""
    )

    if rol == "VENDEDOR":
        consulta = """
            SELECT c.id, c.nombre_negocio, c.representante, c.telefono,
                   c.direccion, c.ruta, c.latitud, c.longitud, c.foto_url, c.activo,
                   ac.dia_visita, u.nombre,
                   c.tipo_documento, c.numero_documento, c.razon_social,
                   c.direccion_fiscal, c.estado_sunat, c.condicion_sunat,
                   c.documento_verificado, c.documento_verificado_en
            FROM clientes AS c
            INNER JOIN asignaciones_clientes AS ac
                ON ac.cliente_id = c.id AND ac.activo = TRUE
            INNER JOIN usuarios AS u ON u.id = ac.vendedor_id
            WHERE ac.vendedor_id = %s""" + condicion_activo_vendedor + """
            ORDER BY c.id
        """
        parametros = (vendedor_id,)
    elif rol in ROLES_CON_ACCESO_TOTAL:
        consulta = """
            SELECT c.id, c.nombre_negocio, c.representante, c.telefono,
                   c.direccion, c.ruta, c.latitud, c.longitud, c.foto_url, c.activo,
                   ac.dia_visita, u.nombre,
                   c.tipo_documento, c.numero_documento, c.razon_social,
                   c.direccion_fiscal, c.estado_sunat, c.condicion_sunat,
                   c.documento_verificado, c.documento_verificado_en
            FROM clientes AS c
            LEFT JOIN asignaciones_clientes AS ac
                ON ac.cliente_id = c.id AND ac.activo = TRUE
            LEFT JOIN usuarios AS u ON u.id = ac.vendedor_id
            """ + (f"WHERE {filtro_activo}" if filtro_activo else "") + """
            ORDER BY c.id
        """
        parametros = ()
    else:
        return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(consulta, parametros)
            filas_clientes = cursor.fetchall()
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al listar los clientes de la base de datos")
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify([convertir_cliente(fila) for fila in filas_clientes])


@clientes_bp.get("/api/clientes/gestion")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def gestionar_clientes():
    """Lista clientes para el panel gerencial con filtros y paginacion."""
    filtros, error = _parsear_filtros_gestion()
    if error:
        return jsonify({"mensaje": error}), 400

    condiciones, parametros = _condiciones_gestion(filtros)
    where = " WHERE " + " AND ".join(condiciones) if condiciones else ""
    consulta_base = """
        FROM clientes AS c
        LEFT JOIN asignaciones_clientes AS ac
            ON ac.cliente_id = c.id AND ac.activo = TRUE
        LEFT JOIN rutas AS r ON r.id = ac.ruta_id
        LEFT JOIN zonas AS z ON z.id = r.zona_id
        LEFT JOIN usuarios AS u ON u.id = ac.vendedor_id
    """
    offset = (filtros["pagina"] - 1) * filtros["limite"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(DISTINCT c.id) " + consulta_base + where,
                parametros,
            )
            total_resultados = cursor.fetchone()[0]

            cursor.execute(
                """
                SELECT c.id, c.nombre_negocio, c.representante, c.telefono,
                       c.direccion, c.ruta, c.activo, c.creado_en,
                       c.latitud, c.longitud, u.id, u.nombre,
                       ac.dia_visita, ac.id,
                        z.id, z.nombre, r.id, r.nombre,
                       c.tipo_documento, c.numero_documento, c.razon_social,
                       c.direccion_fiscal, c.estado_sunat, c.condicion_sunat,
                       c.documento_verificado, c.documento_verificado_en
                """ + consulta_base + where + """
                ORDER BY c.nombre_negocio, c.id, ac.id
                LIMIT %s OFFSET %s
                """,
                [*parametros, filtros["limite"], offset],
            )
            clientes = [
                _serializar_cliente_gestion(fila) for fila in cursor.fetchall()
            ]

            condiciones_resumen, parametros_resumen = _condiciones_gestion(
                filtros, incluir_estado=False
            )
            where_resumen = (
                " WHERE " + " AND ".join(condiciones_resumen)
                if condiciones_resumen
                else ""
            )
            cursor.execute(
                """
                SELECT COUNT(DISTINCT c.id),
                       COUNT(DISTINCT c.id) FILTER (WHERE c.activo = TRUE),
                       COUNT(DISTINCT c.id) FILTER (WHERE c.activo = FALSE),
                       COUNT(DISTINCT c.id) FILTER (WHERE ac.id IS NULL),
                       COUNT(DISTINCT c.id) FILTER (WHERE c.tipo_documento = 'RUC'),
                       COUNT(DISTINCT c.id) FILTER (WHERE c.tipo_documento = 'DNI'),
                       COUNT(DISTINCT c.id) FILTER (WHERE c.tipo_documento = 'SIN_DOCUMENTO')
                """ + consulta_base + where_resumen,
                parametros_resumen,
            )
            (
                total,
                activos,
                desactivados,
                sin_asignar,
                con_ruc,
                con_dni,
                sin_documento,
            ) = cursor.fetchone()

            cursor.execute(
                """
                SELECT ac.dia_visita, COUNT(DISTINCT c.id)
                """ + consulta_base + where_resumen + (" AND ac.id IS NOT NULL" if where_resumen else " WHERE ac.id IS NOT NULL") + """
                GROUP BY ac.dia_visita
                """,
                parametros_resumen,
            )
            conteo_por_dia = {dia: 0 for dia in DIAS_VISITA_ORDEN}
            for dia, cantidad in cursor.fetchall():
                if dia in conteo_por_dia:
                    conteo_por_dia[dia] = cantidad
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al consultar la gestion de clientes")
    finally:
        if conexion is not None:
            conexion.close()

    respuesta = jsonify(
        {
            "clientes": clientes,
            "resumen": {
                "total": total,
                "activos": activos,
                "desactivados": desactivados,
                "sin_asignar": sin_asignar,
                "con_ruc": con_ruc,
                "con_dni": con_dni,
                "sin_documento": sin_documento,
                "conteo_por_dia": conteo_por_dia,
            },
        }
    )
    respuesta.headers["X-Total-Resultados"] = str(total_resultados)
    respuesta.headers["X-Pagina"] = str(filtros["pagina"])
    respuesta.headers["X-Limite"] = str(filtros["limite"])
    return respuesta


@clientes_bp.get("/api/clientes/gestion/por-vendedor")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def gestionar_clientes_por_vendedor():
    """Resume clientes por vendedor, incluyendo vendedores sin clientes."""
    filtros, error = _parsear_filtros_gestion()
    if error:
        return jsonify({"mensaje": error}), 400

    filtro_cliente = ""
    parametros_vendedores = []
    if filtros["estado"] != "todos":
        filtro_cliente = " AND c.activo = %s"
        parametros_vendedores.append(filtros["estado"] == "activos")
    if filtros.get("documento") is not None:
        filtro_cliente += " AND c.tipo_documento = %s"
        parametros_vendedores.append(filtros["documento"].upper())
    if filtros.get("zona_id") is not None:
        filtro_cliente += " AND z.id = %s"
        parametros_vendedores.append(filtros["zona_id"])
    if filtros.get("ruta_id") is not None:
        filtro_cliente += " AND r.id = %s"
        parametros_vendedores.append(filtros["ruta_id"])

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT u.id, u.nombre, u.activo,
                       COUNT(DISTINCT c.id),
                       COUNT(DISTINCT c.id) FILTER (WHERE ac.dia_visita = 'LUNES'),
                       COUNT(DISTINCT c.id) FILTER (WHERE ac.dia_visita = 'MARTES'),
                       COUNT(DISTINCT c.id) FILTER (WHERE ac.dia_visita = 'MIERCOLES'),
                       COUNT(DISTINCT c.id) FILTER (WHERE ac.dia_visita = 'JUEVES'),
                       COUNT(DISTINCT c.id) FILTER (WHERE ac.dia_visita = 'VIERNES'),
                       COUNT(DISTINCT c.id) FILTER (WHERE ac.dia_visita = 'SABADO'),
                       COUNT(DISTINCT c.id) FILTER (WHERE ac.dia_visita = 'DOMINGO')
                FROM usuarios AS u
                LEFT JOIN asignaciones_clientes AS ac
                    ON ac.vendedor_id = u.id AND ac.activo = TRUE
                LEFT JOIN rutas AS r ON r.id = ac.ruta_id
                LEFT JOIN zonas AS z ON z.id = r.zona_id
                LEFT JOIN clientes AS c
                    ON c.id = ac.cliente_id"""
                + filtro_cliente
                + """
                WHERE u.rol = 'VENDEDOR'
                GROUP BY u.id, u.nombre, u.activo
                ORDER BY u.nombre, u.id
                """,
                parametros_vendedores,
            )
            vendedores = []
            for fila in cursor.fetchall():
                vendedores.append(
                    {
                        "id": fila[0],
                        "nombre": fila[1],
                        "usuario_activo": fila[2],
                        "total_clientes": fila[3],
                        "conteo_por_dia": {
                            dia: fila[indice]
                            for dia, indice in zip(DIAS_VISITA_ORDEN, range(4, 11))
                        },
                    }
                )

            condiciones_sin_asignar = []
            parametros_sin_asignar = []
            if filtros["estado"] != "todos":
                condiciones_sin_asignar.append("c.activo = %s")
                parametros_sin_asignar.append(filtros["estado"] == "activos")
            if filtros.get("documento") is not None:
                condiciones_sin_asignar.append("c.tipo_documento = %s")
                parametros_sin_asignar.append(filtros["documento"].upper())
            where_sin_asignar = (
                " WHERE " + " AND ".join(condiciones_sin_asignar)
                if condiciones_sin_asignar
                else ""
            )
            cursor.execute(
                """
                SELECT COUNT(DISTINCT c.id)
                FROM clientes AS c
                """
                + where_sin_asignar
                + (" AND" if where_sin_asignar else " WHERE")
                + " NOT EXISTS ("
                " SELECT 1 FROM asignaciones_clientes AS ac"
                " WHERE ac.cliente_id = c.id AND ac.activo = TRUE"
                ")",
                parametros_sin_asignar,
            )
            total_sin_asignar = cursor.fetchone()[0]
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al consultar clientes por vendedor")
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify(
        {
            "vendedores": vendedores,
            "sin_asignar": {"total_clientes": total_sin_asignar},
        }
    )


@clientes_bp.get("/api/clientes/gestion/<int:cliente_id>")
@requiere_token
@requiere_rol("GERENTE", "ADMIN")
def detalle_gestion_cliente(cliente_id):
    """Devuelve el detalle comercial y de asignaciones de un cliente."""
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, nombre_negocio, representante, telefono, direccion,
                       ruta, activo, creado_en, latitud, longitud, foto_url,
                       tipo_documento, numero_documento, razon_social,
                       direccion_fiscal, estado_sunat, condicion_sunat,
                       documento_verificado, documento_verificado_en
                FROM clientes
                WHERE id = %s
                """,
                (cliente_id,),
            )
            cliente = cursor.fetchone()
            if cliente is None:
                return jsonify({"mensaje": "Cliente no encontrado"}), 404

            cursor.execute(
                """
                SELECT ac.id, ac.dia_visita, ac.fecha_inicio, ac.fecha_fin, ac.activo,
                       u.id, u.nombre, u.activo
                FROM asignaciones_clientes AS ac
                JOIN usuarios AS u ON u.id = ac.vendedor_id
                WHERE ac.cliente_id = %s
                ORDER BY ac.fecha_inicio DESC, ac.id DESC
                """,
                (cliente_id,),
            )
            filas_asignaciones = cursor.fetchall()

            def serializar_asignacion(fila):
                return {
                    "asignacion_id": fila[0],
                    "vendedor": {
                        "id": fila[5],
                        "nombre": fila[6],
                        "usuario_activo": bool(fila[7]),
                    },
                    "dia_visita": fila[1],
                    "desde": _fecha_iso(fila[2]),
                }

            asignaciones_activas = [
                serializar_asignacion(fila)
                for fila in filas_asignaciones
                if fila[4]
            ]
            historial_asignaciones = [
                {
                    "asignacion_id": fila[0],
                    "vendedor": {
                        "id": fila[5],
                        "nombre": fila[6],
                        "usuario_activo": bool(fila[7]),
                    },
                    "dia_visita": fila[1],
                    "fecha_inicio": _fecha_iso(fila[2]),
                    "fecha_fin": _fecha_iso(fila[3]),
                    "activo": bool(fila[4]),
                }
                for fila in filas_asignaciones
            ]

            cursor.execute(
                """
                SELECT COUNT(*) AS total_pedidos,
                       COUNT(*) FILTER (WHERE estado = 'PENDIENTE'),
                       COUNT(*) FILTER (WHERE estado = 'CONFIRMADO'),
                       COUNT(*) FILTER (WHERE estado = 'EN_REPARTO'),
                       COUNT(*) FILTER (WHERE estado = 'ENTREGADO'),
                       COUNT(*) FILTER (WHERE estado = 'CANCELADO'),
                       COALESCE(SUM(total) FILTER (WHERE estado = ANY(%s)), 0)
                FROM pedidos
                WHERE cliente_id = %s
                """,
                (list(ESTADOS_VENTA), cliente_id),
            )
            fila_comercial = cursor.fetchone()

            cursor.execute(
                """
                SELECT id, fecha_creacion, estado, total
                FROM pedidos
                WHERE cliente_id = %s
                ORDER BY fecha_creacion DESC, id DESC
                LIMIT 1
                """,
                (cliente_id,),
            )
            fila_ultimo_pedido = cursor.fetchone()
            ultimo_pedido = (
                {
                    "id": fila_ultimo_pedido[0],
                    "fecha_creacion": _fecha_iso(fila_ultimo_pedido[1]),
                    "estado": fila_ultimo_pedido[2],
                    "total": _importe_cliente(fila_ultimo_pedido[3]),
                }
                if fila_ultimo_pedido
                else None
            )

            cursor.execute(
                """
                SELECT COALESCE(SUM(saldo), 0), COUNT(*)
                FROM cuentas_por_cobrar
                WHERE cliente_id = %s AND estado = 'PENDIENTE' AND saldo > 0
                """,
                (cliente_id,),
            )
            deuda_pendiente, cuentas_pendientes = cursor.fetchone()

            cursor.execute(
                """
                SELECT p.id, p.fecha_creacion, p.estado, p.total,
                       p.condicion_pago, u.nombre
                FROM pedidos AS p
                JOIN usuarios AS u ON u.id = p.vendedor_id
                WHERE p.cliente_id = %s
                ORDER BY p.fecha_creacion DESC, p.id DESC
                LIMIT 5
                """,
                (cliente_id,),
            )
            ultimos_pedidos = [
                {
                    "id": fila[0],
                    "fecha_creacion": _fecha_iso(fila[1]),
                    "estado": fila[2],
                    "total": _importe_cliente(fila[3]),
                    "condicion_pago": fila[4],
                    "vendedor_nombre": fila[5],
                }
                for fila in cursor.fetchall()
            ]

            cursor.execute(
                """
                SELECT fecha, estado
                FROM visitas
                WHERE cliente_id = %s
                  AND estado IN ('VALIDADA', 'NO_VALIDADA')
                ORDER BY fecha DESC, id DESC
                LIMIT 1
                """,
                (cliente_id,),
            )
            fila_visita = cursor.fetchone()

    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al consultar el detalle del cliente")
    finally:
        if conexion is not None:
            conexion.close()

    estados = {
        "PENDIENTE": fila_comercial[1],
        "CONFIRMADO": fila_comercial[2],
        "EN_REPARTO": fila_comercial[3],
        "ENTREGADO": fila_comercial[4],
        "CANCELADO": fila_comercial[5],
    }
    detalle_cliente = {
        "id": cliente[0],
        "nombre_negocio": cliente[1],
        "representante": cliente[2],
        "telefono": cliente[3],
        "direccion": cliente[4],
        "ruta": cliente[5],
        "activo": bool(cliente[6]),
        "creado_en": _fecha_iso(cliente[7]),
        "latitud": float(cliente[8]) if cliente[8] is not None else None,
        "longitud": float(cliente[9]) if cliente[9] is not None else None,
        "tiene_coordenadas": cliente[8] is not None and cliente[9] is not None,
        "foto_url": cliente[10],
        "tipo_documento": cliente[11],
        "numero_documento": cliente[12],
        "razon_social": cliente[13],
        "direccion_fiscal": cliente[14],
        "estado_sunat": cliente[15],
        "condicion_sunat": cliente[16],
        "documento_verificado": bool(cliente[17]),
        "documento_verificado_en": _fecha_iso(cliente[18]),
    }
    comercial = {
        "total_pedidos": fila_comercial[0],
        "pedidos_por_estado": estados,
        "ventas_total": _importe_cliente(fila_comercial[6]),
        "ultimo_pedido": ultimo_pedido,
        "deuda_pendiente": _importe_cliente(deuda_pendiente),
        "cuentas_pendientes": cuentas_pendientes,
    }
    respuesta = {
        "cliente": detalle_cliente,
        "asignacion_actual": asignaciones_activas[0] if asignaciones_activas else None,
        "asignaciones_activas": asignaciones_activas,
        "historial_asignaciones": historial_asignaciones,
        "comercial": comercial,
        "ultimos_pedidos": ultimos_pedidos,
    }
    if fila_visita is not None:
        respuesta["ultima_visita"] = {
            "fecha": _fecha_iso(fila_visita[0]),
            "resultado": fila_visita[1],
        }
    return jsonify(respuesta)


@clientes_bp.get("/api/clientes/hoy")
@requiere_token
@requiere_rol("VENDEDOR")
def listar_clientes_hoy():
    """Lista los clientes del vendedor asignados al dia actual del servidor."""
    nombres_dias = (
        "LUNES",
        "MARTES",
        "MIERCOLES",
        "JUEVES",
        "VIERNES",
        "SABADO",
        "DOMINGO",
    )
    dia_actual = nombres_dias[ahora_lima().weekday()]
    vendedor_id = request.usuario_actual["usuario_id"]
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT c.id, c.nombre_negocio, c.representante, c.telefono,
                       c.direccion, c.ruta, c.latitud, c.longitud, c.foto_url, c.activo,
                       ac.dia_visita, u.nombre,
                       c.tipo_documento, c.numero_documento, c.razon_social,
                       c.direccion_fiscal, c.estado_sunat, c.condicion_sunat,
                       c.documento_verificado, c.documento_verificado_en
                FROM clientes AS c
                INNER JOIN asignaciones_clientes AS ac
                    ON ac.cliente_id = c.id AND ac.activo = TRUE
                INNER JOIN usuarios AS u ON u.id = ac.vendedor_id
                WHERE ac.vendedor_id = %s
                  AND ac.dia_visita = %s
                  AND c.activo = TRUE
                ORDER BY c.id
                """,
                (vendedor_id, dia_actual),
            )
            filas_clientes = cursor.fetchall()
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al listar los clientes del dia")
    finally:
        if conexion is not None:
            conexion.close()

    return jsonify([convertir_cliente(fila) for fila in filas_clientes])


@clientes_bp.get("/api/clientes/<int:cliente_id>")
@requiere_token
def obtener_cliente(cliente_id):
    """Obtiene un cliente si el rol tiene acceso a el."""
    rol = request.usuario_actual["rol"]
    vendedor_id = request.usuario_actual["usuario_id"]

    if rol == "VENDEDOR":
        consulta = """
            SELECT c.id, c.nombre_negocio, c.representante, c.telefono,
                   c.direccion, c.ruta, c.latitud, c.longitud, c.foto_url, c.activo,
                   ac.dia_visita, u.nombre,
                   c.tipo_documento, c.numero_documento, c.razon_social,
                   c.direccion_fiscal, c.estado_sunat, c.condicion_sunat,
                   c.documento_verificado, c.documento_verificado_en
            FROM clientes AS c
            INNER JOIN asignaciones_clientes AS ac
                ON ac.cliente_id = c.id AND ac.activo = TRUE
            INNER JOIN usuarios AS u ON u.id = ac.vendedor_id
            WHERE c.id = %s AND ac.vendedor_id = %s
        """
        parametros = (cliente_id, vendedor_id)
    elif rol in ROLES_CON_ACCESO_TOTAL:
        consulta = """
            SELECT c.id, c.nombre_negocio, c.representante, c.telefono,
                   c.direccion, c.ruta, c.latitud, c.longitud, c.foto_url, c.activo,
                   ac.dia_visita, u.nombre,
                   c.tipo_documento, c.numero_documento, c.razon_social,
                   c.direccion_fiscal, c.estado_sunat, c.condicion_sunat,
                   c.documento_verificado, c.documento_verificado_en
            FROM clientes AS c
            LEFT JOIN asignaciones_clientes AS ac
                ON ac.cliente_id = c.id AND ac.activo = TRUE
            LEFT JOIN usuarios AS u ON u.id = ac.vendedor_id
            WHERE c.id = %s
        """
        parametros = (cliente_id,)
    else:
        return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(consulta, parametros)
            fila_cliente = cursor.fetchone()
    except (ConnectionError, psycopg2.Error):
        return respuesta_error_bd("Error al consultar el cliente")
    finally:
        if conexion is not None:
            conexion.close()

    if fila_cliente is None:
        if rol == "VENDEDOR":
            return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403
        return jsonify({"mensaje": "Cliente no encontrado"}), 404

    return jsonify(convertir_cliente(fila_cliente))


@clientes_bp.put("/api/clientes/<int:cliente_id>")
@requiere_token
def actualizar_cliente(cliente_id):
    """Actualiza datos permitidos de un cliente con control de pertenencia."""
    datos = request.get_json(silent=True) or {}
    campos_actualizables = {
        "nombre_negocio",
        "representante",
        "telefono",
        "direccion",
        "ruta",
        "foto_url",
        "tipo_documento",
        "numero_documento",
        "razon_social",
        "direccion_fiscal",
        "confirmar_duplicado",
    }
    campos_documento = {
        "tipo_documento",
        "numero_documento",
        "razon_social",
        "direccion_fiscal",
    }

    if not datos or not set(datos).issubset(campos_actualizables):
        return jsonify({"mensaje": "Campos de actualización inválidos"}), 400

    if "confirmar_duplicado" in datos and not isinstance(
        datos["confirmar_duplicado"], bool
    ):
        return jsonify({"mensaje": "confirmar_duplicado debe ser booleano"}), 400
    if any(
        clave not in campos_documento
        and clave != "confirmar_duplicado"
        and not isinstance(valor, str)
        for clave, valor in datos.items()
    ):
        return jsonify({"mensaje": "Los campos deben ser texto"}), 400

    if "nombre_negocio" in datos:
        datos["nombre_negocio"] = datos["nombre_negocio"].strip()
        if not datos["nombre_negocio"]:
            return jsonify({"mensaje": "El nombre del negocio es obligatorio"}), 400

    rol = request.usuario_actual["rol"]
    vendedor_id = request.usuario_actual["usuario_id"]
    if rol not in ROLES_CON_ACCESO_TOTAL and rol != "VENDEDOR":
        return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            consulta_actual = """
                SELECT tipo_documento, numero_documento, razon_social,
                       direccion_fiscal
                FROM clientes AS c
                WHERE c.id = %s
            """
            parametros_actual = [cliente_id]
            if rol == "VENDEDOR":
                consulta_actual += """
                    AND EXISTS (
                        SELECT 1
                        FROM asignaciones_clientes AS ac
                        WHERE ac.cliente_id = c.id
                          AND ac.vendedor_id = %s
                          AND ac.activo = TRUE
                    )
                """
                parametros_actual.append(vendedor_id)
            cursor.execute(consulta_actual, parametros_actual)
            fila_actual = cursor.fetchone()
            if fila_actual is None:
                if rol == "VENDEDOR":
                    return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403
                return jsonify({"mensaje": "Cliente no encontrado"}), 404

            documento, error_documento = _validar_datos_documento(
                datos,
                fila_actual,
            )
            if error_documento:
                return jsonify({"mensaje": error_documento}), 400

            duplicado = _buscar_documento_duplicado(
                cursor,
                documento["tipo_documento"],
                documento["numero_documento"],
                excluir_id=cliente_id,
            )
            if duplicado and not datos.get("confirmar_duplicado", False):
                return jsonify(
                    {
                        "mensaje": (
                            f"Ya existe un cliente con este "
                            f"{documento['tipo_documento']}: {duplicado[1]}"
                        ),
                        "codigo": "DOCUMENTO_DUPLICADO",
                    }
                ), 409

            cambios = {
                clave: valor
                for clave, valor in datos.items()
                if clave != "confirmar_duplicado"
            }
            documento_cambio = any(clave in datos for clave in campos_documento)
            documento_identidad_cambio = documento_cambio and (
                documento["tipo_documento"] != fila_actual[0]
                or documento["numero_documento"] != fila_actual[1]
            )
            if documento_cambio:
                cambios.update(documento)
                if documento_identidad_cambio:
                    cambios.update(
                        {
                            "estado_sunat": None,
                            "condicion_sunat": None,
                            "documento_verificado": False,
                            "documento_verificado_en": None,
                        }
                    )

            if not cambios:
                return jsonify({"mensaje": "No hay campos para actualizar"}), 400

            asignaciones_sql = ", ".join(
                f"{campo} = %s" for campo in cambios
            )
            valores = list(cambios.values())
            if rol == "VENDEDOR":
                consulta = f"""
                    UPDATE clientes AS c
                    SET {asignaciones_sql}
                    WHERE c.id = %s
                      AND EXISTS (
                          SELECT 1
                          FROM asignaciones_clientes AS ac
                          WHERE ac.cliente_id = c.id
                            AND ac.vendedor_id = %s
                            AND ac.activo = TRUE
                      )
                """
                valores.extend((cliente_id, vendedor_id))
            else:
                consulta = f"""
                    UPDATE clientes
                    SET {asignaciones_sql}
                    WHERE id = %s
                """
                valores.append(cliente_id)
            cursor.execute(consulta, valores)
            filas_actualizadas = cursor.rowcount
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al actualizar el cliente")
    finally:
        if conexion is not None:
            conexion.close()

    if filas_actualizadas == 0:
        if rol == "VENDEDOR":
            return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403
        return jsonify({"mensaje": "Cliente no encontrado"}), 404

    return jsonify({"mensaje": "Cliente actualizado correctamente"})


def cambiar_estado_cliente(cliente_id, activo, mensaje_exitoso):
    """Activa o desactiva un cliente respetando el alcance del rol."""
    rol = request.usuario_actual["rol"]
    vendedor_id = request.usuario_actual["usuario_id"]

    if rol not in ROLES_CON_ACCESO_TOTAL and rol != "VENDEDOR":
        return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403

    if rol == "VENDEDOR":
        consulta = """
            UPDATE clientes AS c
            SET activo = %s
            WHERE c.id = %s
              AND EXISTS (
                  SELECT 1
                  FROM asignaciones_clientes AS ac
                  WHERE ac.cliente_id = c.id
                    AND ac.vendedor_id = %s
                    AND ac.activo = TRUE
              )
        """
        parametros = (activo, cliente_id, vendedor_id)
    else:
        consulta = """
            UPDATE clientes
            SET activo = %s
            WHERE id = %s
        """
        parametros = (activo, cliente_id)

    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(consulta, parametros)
            filas_actualizadas = cursor.rowcount
        conexion.commit()
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
        return respuesta_error_bd("Error al cambiar el estado del cliente")
    finally:
        if conexion is not None:
            conexion.close()

    if filas_actualizadas == 0:
        if rol == "VENDEDOR":
            return jsonify({"mensaje": "No tienes permisos para esta acción"}), 403
        return jsonify({"mensaje": "Cliente no encontrado"}), 404

    return jsonify({"mensaje": mensaje_exitoso})


@clientes_bp.delete("/api/clientes/<int:cliente_id>")
@requiere_token
def desactivar_cliente(cliente_id):
    """Desactiva un cliente sin eliminar su registro de la base de datos."""
    return cambiar_estado_cliente(
        cliente_id,
        False,
        "Cliente desactivado correctamente",
    )


@clientes_bp.post("/api/clientes/<int:cliente_id>/reactivar")
@requiere_token
def reactivar_cliente(cliente_id):
    """Reactiva un cliente previamente desactivado."""
    return cambiar_estado_cliente(
        cliente_id,
        True,
        "Cliente reactivado correctamente",
    )
