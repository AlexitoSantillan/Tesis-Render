"""API de zonas, rutas y asignaciones de clientes a rutas."""

from datetime import datetime

import psycopg2
from flask import Blueprint, jsonify, request

from database import get_connection
from utils.decorators import requiere_rol, requiere_token
from utils.tiempo import ahora_lima


rutas_bp = Blueprint("rutas", __name__)
DIAS = ("LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES", "SABADO", "DOMINGO")
ROLES = ("GERENTE", "ADMIN")


def dia_actual_lima():
    """Nombre del día de negocio calculado en America/Lima."""
    return DIAS[ahora_lima().weekday()]


def _texto(datos, clave, maximo, obligatorio=False):
    valor = datos.get(clave)
    if valor is None and not obligatorio:
        return None, None
    if not isinstance(valor, str) or not valor.strip():
        return None, f"{clave} es obligatorio"
    valor = valor.strip()
    if len(valor) > maximo:
        return None, f"{clave} no puede superar los {maximo} caracteres"
    return valor, None


def _entero(valor, nombre):
    if isinstance(valor, bool):
        return None, f"{nombre} debe ser un entero positivo"
    try:
        resultado = int(valor)
    except (TypeError, ValueError):
        return None, f"{nombre} debe ser un entero positivo"
    if resultado <= 0:
        return None, f"{nombre} debe ser un entero positivo"
    return resultado, None


def _dia(valor):
    if not isinstance(valor, str):
        return None, "dia_visita debe ser un día de LUNES a DOMINGO"
    valor = valor.strip().upper()
    if valor not in DIAS:
        return None, "dia_visita debe ser un día de LUNES a DOMINGO"
    return valor, None


def _booleano(datos, clave, defecto=None):
    if clave not in datos:
        return defecto, None
    valor = datos[clave]
    if not isinstance(valor, bool):
        return None, f"{clave} debe ser booleano"
    return valor, None


def _error(mensaje, estado=400):
    return jsonify({"mensaje": mensaje}), estado


def _cerrar(conexion, confirmar):
    if conexion is None:
        return
    if confirmar:
        conexion.commit()
    else:
        conexion.rollback()
    conexion.close()


def _duplicado(error):
    return isinstance(error, psycopg2.IntegrityError) and getattr(error, "pgcode", None) == "23505"


def _serializar_zona(fila):
    return {"id": fila[0], "nombre": fila[1], "activo": bool(fila[2]), "creado_en": fila[3].isoformat()}


def _serializar_ruta(fila):
    return {
        "id": fila[0],
        "nombre": fila[1],
        "activo": bool(fila[2]),
        "zona": {"id": fila[3], "nombre": fila[4], "activo": bool(fila[5])},
        "punto_desde": fila[6],
        "punto_hasta": fila[7],
        "creado_por": fila[8],
        "creado_en": fila[9].isoformat(),
        "actualizado_en": fila[10].isoformat(),
        "vendedores": [],
    }


def _obtener_ruta(cursor, ruta_id, bloquear=False):
    cursor.execute(
        """
        SELECT r.id, r.nombre, r.activo, z.id, z.nombre, z.activo,
               r.punto_desde, r.punto_hasta, r.creado_por,
               r.creado_en, r.actualizado_en
        FROM rutas r JOIN zonas z ON z.id = r.zona_id
        WHERE r.id = %s
        """ + (" FOR UPDATE" if bloquear else ""),
        (ruta_id,),
    )
    return cursor.fetchone()


def _clientes_ruta(cursor, ruta_id, vendedor_id=None):
    condiciones = ["ac.ruta_id = %s", "ac.activo = TRUE"]
    parametros = [ruta_id]
    if vendedor_id is not None:
        condiciones.append("ac.vendedor_id = %s")
        parametros.append(vendedor_id)
    cursor.execute(
        f"""
        SELECT DISTINCT c.id, c.nombre_negocio, c.activo,
               ac.vendedor_id, u.nombre, ac.dia_visita
        FROM asignaciones_clientes ac
        JOIN clientes c ON c.id = ac.cliente_id
        JOIN usuarios u ON u.id = ac.vendedor_id
        WHERE {' AND '.join(condiciones)}
        ORDER BY c.nombre_negocio, c.id
        """,
        parametros,
    )
    return [
        {
            "id": fila[0],
            "nombre_negocio": fila[1],
            "activo": bool(fila[2]),
            "vendedor": {"id": fila[3], "nombre": fila[4]},
            "dia_visita": fila[5],
        }
        for fila in cursor.fetchall()
    ]


@rutas_bp.get("/api/rutas/mis-rutas")
@requiere_token
@requiere_rol("VENDEDOR")
def mis_rutas():
    """Devuelve únicamente las rutas activas asignadas al vendedor autenticado."""
    conexion = None
    vendedor_id = request.usuario_actual["usuario_id"]
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT z.id, z.nombre,
                       r.id, r.nombre, r.punto_desde, r.punto_hasta,
                       rv.dia_visita, rv.id,
                       COUNT(DISTINCT ac.cliente_id)
                FROM ruta_vendedores AS rv
                JOIN rutas AS r
                  ON r.id = rv.ruta_id AND r.activo = TRUE
                JOIN zonas AS z
                  ON z.id = r.zona_id AND z.activo = TRUE
                LEFT JOIN asignaciones_clientes AS ac
                  ON ac.ruta_id = r.id
                 AND ac.vendedor_id = rv.vendedor_id
                 AND ac.dia_visita = rv.dia_visita
                 AND ac.activo = TRUE
                WHERE rv.vendedor_id = %s
                  AND rv.activo = TRUE
                GROUP BY z.id, z.nombre, r.id, r.nombre,
                         r.punto_desde, r.punto_hasta,
                         rv.dia_visita, rv.id
                ORDER BY z.nombre,
                         CASE rv.dia_visita
                           WHEN 'LUNES' THEN 1
                           WHEN 'MARTES' THEN 2
                           WHEN 'MIERCOLES' THEN 3
                           WHEN 'JUEVES' THEN 4
                           WHEN 'VIERNES' THEN 5
                           WHEN 'SABADO' THEN 6
                           WHEN 'DOMINGO' THEN 7
                         END,
                         r.nombre, rv.id
                """,
                (vendedor_id,),
            )
            filas = cursor.fetchall()
        hoy = dia_actual_lima()
        _cerrar(conexion, True)
        return jsonify({"hoy": hoy, "rutas": [
            {
                "zona": {"id": fila[0], "nombre": fila[1]},
                "ruta": {
                    "id": fila[2],
                    "nombre": fila[3],
                    "punto_desde": fila[4],
                    "punto_hasta": fila[5],
                },
                "dia_visita": fila[6],
                "ruta_vendedor_id": fila[7],
                "clientes_suyos": int(fila[8] or 0),
                "es_hoy": fila[6] == hoy,
            }
            for fila in filas
        ]})
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback()
            conexion.close()
        return _error("No se pudieron cargar tus rutas", 500)


@rutas_bp.get("/api/rutas/zonas")
@requiere_token
@requiere_rol(*ROLES)
def listar_zonas():
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT id, nombre, activo, creado_en FROM zonas ORDER BY nombre, id")
            zonas = [_serializar_zona(fila) for fila in cursor.fetchall()]
        _cerrar(conexion, True)
        return jsonify(zonas)
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback(); conexion.close()
        return _error("No se pudieron cargar las zonas", 500)


@rutas_bp.post("/api/rutas/zonas")
@requiere_token
@requiere_rol(*ROLES)
def crear_zona():
    datos = request.get_json(silent=True) or {}
    nombre, error = _texto(datos, "nombre", 120, obligatorio=True)
    if error:
        return _error(error)
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("INSERT INTO zonas (nombre, creado_en) VALUES (%s, %s) RETURNING id, nombre, activo, creado_en", (nombre, ahora_lima()))
            zona = _serializar_zona(cursor.fetchone())
        _cerrar(conexion, True)
        return jsonify(zona), 201
    except (ConnectionError, psycopg2.IntegrityError) as error_bd:
        if conexion is not None:
            conexion.rollback(); conexion.close()
        if _duplicado(error_bd):
            return _error("Ya existe una zona con ese nombre", 409)
        return _error("No se pudo crear la zona", 500)
    except psycopg2.Error:
        if conexion is not None:
            conexion.rollback(); conexion.close()
        return _error("No se pudo crear la zona", 500)


@rutas_bp.put("/api/rutas/zonas/<int:zona_id>")
@requiere_token
@requiere_rol(*ROLES)
def actualizar_zona(zona_id):
    datos = request.get_json(silent=True) or {}
    nombre, error = _texto(datos, "nombre", 120)
    if error:
        return _error(error)
    activo, error = _booleano(datos, "activo")
    if error:
        return _error(error)
    if nombre is None and activo is None:
        return _error("Envía nombre o activo para actualizar")
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT id, nombre, activo, creado_en FROM zonas WHERE id=%s FOR UPDATE", (zona_id,))
            actual = cursor.fetchone()
            if actual is None:
                _cerrar(conexion, False)
                return _error("Zona no encontrada", 404)
            if activo is False:
                cursor.execute("SELECT COUNT(DISTINCT ac.cliente_id) FROM asignaciones_clientes ac JOIN rutas r ON r.id=ac.ruta_id WHERE r.zona_id=%s AND ac.activo=TRUE", (zona_id,))
                cantidad = cursor.fetchone()[0]
                if cantidad:
                    _cerrar(conexion, False)
                    return _error(f"Tiene {cantidad} clientes registrados. No se puede desactivar mientras tenga clientes.", 409)
            cursor.execute("UPDATE zonas SET nombre=COALESCE(%s,nombre), activo=COALESCE(%s,activo) WHERE id=%s RETURNING id,nombre,activo,creado_en", (nombre, activo, zona_id))
            resultado = _serializar_zona(cursor.fetchone())
        _cerrar(conexion, True)
        return jsonify(resultado)
    except (ConnectionError, psycopg2.IntegrityError) as error_bd:
        if conexion is not None:
            conexion.rollback(); conexion.close()
        return _error("Ya existe una zona con ese nombre", 409) if _duplicado(error_bd) else _error("No se pudo actualizar la zona", 500)
    except psycopg2.Error:
        if conexion is not None:
            conexion.rollback(); conexion.close()
        return _error("No se pudo actualizar la zona", 500)


@rutas_bp.get("/api/rutas")
@requiere_token
@requiere_rol(*ROLES)
def listar_rutas():
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute(
                """
                SELECT r.id,r.nombre,r.activo,z.id,z.nombre,z.activo,
                       r.punto_desde,r.punto_hasta,r.creado_por,r.creado_en,r.actualizado_en,
                       rv.id,rv.vendedor_id,u.nombre,rv.dia_visita,rv.activo,
                       COUNT(DISTINCT ac.cliente_id)
                FROM rutas r JOIN zonas z ON z.id=r.zona_id
                LEFT JOIN ruta_vendedores rv ON rv.ruta_id=r.id
                LEFT JOIN usuarios u ON u.id=rv.vendedor_id
                LEFT JOIN asignaciones_clientes ac
                  ON ac.ruta_id=r.id AND ac.vendedor_id=rv.vendedor_id
                 AND ac.dia_visita=rv.dia_visita AND ac.activo=TRUE
                GROUP BY r.id,r.nombre,r.activo,z.id,z.nombre,z.activo,
                         r.punto_desde,r.punto_hasta,r.creado_por,r.creado_en,r.actualizado_en,
                         rv.id,rv.vendedor_id,u.nombre,rv.dia_visita,rv.activo
                ORDER BY z.nombre,r.nombre,rv.dia_visita,rv.id
                """
            )
            rutas = {}
            for fila in cursor.fetchall():
                ruta = rutas.setdefault(fila[0], _serializar_ruta(fila[:11]))
                if fila[11] is not None:
                    ruta["vendedores"].append({
                        "id": fila[11], "vendedor_id": fila[12], "vendedor": fila[13],
                        "dia_visita": fila[14], "activo": bool(fila[15]),
                        "clientes": int(fila[16] or 0),
                    })
        _cerrar(conexion, True)
        return jsonify(list(rutas.values()))
    except (ConnectionError, psycopg2.Error):
        if conexion is not None:
            conexion.rollback(); conexion.close()
        return _error("No se pudieron cargar las rutas", 500)


@rutas_bp.post("/api/rutas")
@requiere_token
@requiere_rol(*ROLES)
def crear_ruta():
    datos = request.get_json(silent=True) or {}
    zona_id, error = _entero(datos.get("zona_id"), "zona_id")
    if error:
        return _error(error)
    nombre, error = _texto(datos, "nombre", 120, obligatorio=True)
    if error:
        return _error(error)
    punto_desde, error = _texto(datos, "punto_desde", 200, obligatorio=True)
    if error:
        return _error(error)
    punto_hasta, error = _texto(datos, "punto_hasta", 200, obligatorio=True)
    if error:
        return _error(error)
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT activo FROM zonas WHERE id=%s", (zona_id,))
            zona = cursor.fetchone()
            if zona is None:
                _cerrar(conexion, False); return _error("La zona no existe", 404)
            if not zona[0]:
                _cerrar(conexion, False); return _error("La zona está desactivada", 409)
            ahora = ahora_lima()
            cursor.execute("INSERT INTO rutas (zona_id,nombre,punto_desde,punto_hasta,creado_por,creado_en,actualizado_en) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id", (zona_id,nombre,punto_desde,punto_hasta,request.usuario_actual["usuario_id"],ahora,ahora))
            ruta_id = cursor.fetchone()[0]
            fila = _obtener_ruta(cursor, ruta_id)
        _cerrar(conexion, True)
        ruta = _serializar_ruta(fila)
        return jsonify(ruta), 201
    except (ConnectionError, psycopg2.IntegrityError) as error_bd:
        if conexion is not None:
            conexion.rollback(); conexion.close()
        return _error("Ya existe una ruta con ese nombre en la zona", 409) if _duplicado(error_bd) else _error("No se pudo crear la ruta", 500)
    except psycopg2.Error:
        if conexion is not None:
            conexion.rollback(); conexion.close()
        return _error("No se pudo crear la ruta", 500)


@rutas_bp.put("/api/rutas/<int:ruta_id>")
@requiere_token
@requiere_rol(*ROLES)
def actualizar_ruta(ruta_id):
    datos = request.get_json(silent=True) or {}
    zona_id, error = _entero(datos.get("zona_id"), "zona_id") if "zona_id" in datos else (None, None)
    if error:
        return _error(error)
    nombre, error = _texto(datos, "nombre", 120)
    if error:
        return _error(error)
    punto_desde, error = _texto(datos, "punto_desde", 200)
    if error:
        return _error(error)
    punto_hasta, error = _texto(datos, "punto_hasta", 200)
    if error:
        return _error(error)
    activo, error = _booleano(datos, "activo")
    if error:
        return _error(error)
    if all(valor is None for valor in (zona_id, nombre, punto_desde, punto_hasta, activo)):
        return _error("No hay campos para actualizar")
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            actual = _obtener_ruta(cursor, ruta_id, bloquear=True)
            if actual is None:
                _cerrar(conexion, False); return _error("Ruta no encontrada", 404)
            if activo is False:
                cursor.execute("SELECT COUNT(DISTINCT cliente_id) FROM asignaciones_clientes WHERE ruta_id=%s AND activo=TRUE", (ruta_id,))
                cantidad = cursor.fetchone()[0]
                if cantidad:
                    _cerrar(conexion, False); return _error(f"Tiene {cantidad} clientes registrados. No se puede desactivar mientras tenga clientes.", 409)
            if zona_id is not None:
                cursor.execute("SELECT activo FROM zonas WHERE id=%s", (zona_id,))
                zona = cursor.fetchone()
                if zona is None: _cerrar(conexion, False); return _error("La zona no existe", 404)
                if not zona[0]: _cerrar(conexion, False); return _error("La zona está desactivada", 409)
            elif activo is True and not actual[5]:
                _cerrar(conexion, False)
                return _error("No se puede reactivar la ruta porque su zona está desactivada", 409)
            cursor.execute("""
                UPDATE rutas SET zona_id=COALESCE(%s,zona_id), nombre=COALESCE(%s,nombre),
                    punto_desde=COALESCE(%s,punto_desde), punto_hasta=COALESCE(%s,punto_hasta),
                    activo=COALESCE(%s,activo), actualizado_en=%s
                WHERE id=%s
                """, (zona_id,nombre,punto_desde,punto_hasta,activo,ahora_lima(),ruta_id))
            resultado = _serializar_ruta(_obtener_ruta(cursor, ruta_id))
        _cerrar(conexion, True)
        return jsonify(resultado)
    except (ConnectionError, psycopg2.IntegrityError) as error_bd:
        if conexion is not None:
            conexion.rollback(); conexion.close()
        return _error("Ya existe una ruta con ese nombre en la zona", 409) if _duplicado(error_bd) else _error("No se pudo actualizar la ruta", 500)
    except psycopg2.Error:
        if conexion is not None:
            conexion.rollback(); conexion.close()
        return _error("No se pudo actualizar la ruta", 500)


def _validar_vendedor(cursor, vendedor_id):
    cursor.execute("SELECT id,nombre FROM usuarios WHERE id=%s AND rol='VENDEDOR' AND activo=TRUE", (vendedor_id,))
    return cursor.fetchone()


@rutas_bp.post("/api/rutas/<int:ruta_id>/vendedores")
@requiere_token
@requiere_rol(*ROLES)
def agregar_vendedor_ruta(ruta_id):
    datos = request.get_json(silent=True) or {}
    vendedor_id, error = _entero(datos.get("vendedor_id"), "vendedor_id")
    if error: return _error(error)
    dia, error = _dia(datos.get("dia_visita"))
    if error: return _error(error)
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            ruta = _obtener_ruta(cursor, ruta_id)
            if ruta is None: _cerrar(conexion, False); return _error("Ruta no encontrada", 404)
            if not ruta[2]: _cerrar(conexion, False); return _error("La ruta está desactivada", 409)
            vendedor = _validar_vendedor(cursor, vendedor_id)
            if vendedor is None: _cerrar(conexion, False); return _error("El vendedor no existe, no está activo o no tiene rol VENDEDOR", 400)
            cursor.execute("SELECT 1 FROM ruta_vendedores WHERE ruta_id=%s AND dia_visita=%s AND activo=TRUE", (ruta_id,dia))
            if cursor.fetchone(): _cerrar(conexion, False); return _error("La ruta ya tiene un vendedor ese día", 409)
            cursor.execute("SELECT 1 FROM ruta_vendedores WHERE vendedor_id=%s AND dia_visita=%s AND activo=TRUE", (vendedor_id,dia))
            if cursor.fetchone(): _cerrar(conexion, False); return _error("El vendedor ya tiene otra ruta ese día", 409)
            cursor.execute("INSERT INTO ruta_vendedores (ruta_id,vendedor_id,dia_visita,creado_en) VALUES (%s,%s,%s,%s) RETURNING id", (ruta_id,vendedor_id,dia,ahora_lima()))
            resultado = {"id":cursor.fetchone()[0],"ruta_id":ruta_id,"vendedor_id":vendedor_id,"vendedor":vendedor[1],"dia_visita":dia,"activo":True,"clientes":0}
        _cerrar(conexion, True)
        return jsonify(resultado), 201
    except (ConnectionError, psycopg2.IntegrityError) as error_bd:
        if conexion is not None: conexion.rollback(); conexion.close()
        return _error("La ruta o el vendedor ya tienen una asignación activa ese día", 409) if _duplicado(error_bd) else _error("No se pudo agregar el vendedor a la ruta", 500)
    except psycopg2.Error:
        if conexion is not None: conexion.rollback(); conexion.close()
        return _error("No se pudo agregar el vendedor a la ruta", 500)


def _cambiar_vendedor_ruta(ruta_id, asignacion_id, borrar=False):
    datos = request.get_json(silent=True) or {}
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("SELECT id,ruta_id,vendedor_id,dia_visita,activo FROM ruta_vendedores WHERE id=%s AND ruta_id=%s FOR UPDATE", (asignacion_id,ruta_id))
            actual = cursor.fetchone()
            if actual is None: _cerrar(conexion, False); return _error("Asignación de vendedor no encontrada", 404)
            if borrar:
                cursor.execute("SELECT COUNT(DISTINCT cliente_id) FROM asignaciones_clientes WHERE ruta_id=%s AND vendedor_id=%s AND dia_visita=%s AND activo=TRUE", (ruta_id,actual[2],actual[3]))
                cantidad = cursor.fetchone()[0]
                if cantidad: _cerrar(conexion, False); return _error(f"Tiene {cantidad} clientes registrados. No se puede desactivar mientras tenga clientes.", 409)
                cursor.execute("UPDATE ruta_vendedores SET activo=FALSE WHERE id=%s", (asignacion_id,))
            else:
                activo_nuevo, error = _booleano(datos, "activo", True)
                if error: _cerrar(conexion, False); return _error(error)
                if activo_nuevo is False:
                    cursor.execute("SELECT COUNT(*) FROM asignaciones_clientes WHERE ruta_id=%s AND vendedor_id=%s AND dia_visita=%s AND activo=TRUE", (ruta_id,actual[2],actual[3]))
                    cantidad = cursor.fetchone()[0]
                    if cantidad:
                        _cerrar(conexion, False)
                        return _error(f"Tiene {cantidad} clientes registrados. No se puede desactivar mientras tenga clientes.", 409)
                    cursor.execute("UPDATE ruta_vendedores SET activo=FALSE WHERE id=%s", (asignacion_id,))
                else:
                    vendedor_id, error = _entero(datos.get("vendedor_id", actual[2]), "vendedor_id")
                    if error: _cerrar(conexion, False); return _error(error)
                    dia, error = _dia(datos.get("dia_visita", actual[3]))
                    if error: _cerrar(conexion, False); return _error(error)
                    if vendedor_id != actual[2] or dia != actual[3]:
                        cursor.execute("SELECT COUNT(*) FROM asignaciones_clientes WHERE ruta_id=%s AND vendedor_id=%s AND dia_visita=%s AND activo=TRUE", (ruta_id,actual[2],actual[3]))
                        cantidad = cursor.fetchone()[0]
                        if cantidad:
                            _cerrar(conexion, False)
                            return _error(f"No se puede cambiar la asignación: tiene {cantidad} clientes asignados; quítalos de la ruta primero", 409)
                    ruta = _obtener_ruta(cursor, ruta_id)
                    if ruta is None or not ruta[2]: _cerrar(conexion, False); return _error("La ruta está desactivada", 409)
                    vendedor = _validar_vendedor(cursor, vendedor_id)
                    if vendedor is None: _cerrar(conexion, False); return _error("El vendedor no existe, no está activo o no tiene rol VENDEDOR", 400)
                    cursor.execute("SELECT r.nombre FROM ruta_vendedores rv JOIN rutas r ON r.id=rv.ruta_id WHERE rv.id<>%s AND rv.activo=TRUE AND rv.ruta_id=%s AND rv.dia_visita=%s", (asignacion_id,ruta_id,dia))
                    bloquea_ruta = cursor.fetchone()
                    if bloquea_ruta:
                        _cerrar(conexion, False); return _error(f"La ruta ya tiene un vendedor activo el día {dia} (conflicto en {bloquea_ruta[0]})", 409)
                    cursor.execute("SELECT r.nombre FROM ruta_vendedores rv JOIN rutas r ON r.id=rv.ruta_id WHERE rv.id<>%s AND rv.activo=TRUE AND rv.vendedor_id=%s AND rv.dia_visita=%s", (asignacion_id,vendedor_id,dia))
                    bloquea_vendedor = cursor.fetchone()
                    if bloquea_vendedor:
                        _cerrar(conexion, False); return _error(f"El vendedor {vendedor[1]} ya está en la ruta {bloquea_vendedor[0]} el día {dia}", 409)
                    cursor.execute("UPDATE ruta_vendedores SET vendedor_id=%s,dia_visita=%s,activo=TRUE WHERE id=%s", (vendedor_id,dia,asignacion_id))
            cursor.execute("SELECT rv.id,rv.ruta_id,rv.vendedor_id,u.nombre,rv.dia_visita,rv.activo,COUNT(DISTINCT ac.cliente_id) FROM ruta_vendedores rv JOIN usuarios u ON u.id=rv.vendedor_id LEFT JOIN asignaciones_clientes ac ON ac.ruta_id=rv.ruta_id AND ac.vendedor_id=rv.vendedor_id AND ac.dia_visita=rv.dia_visita AND ac.activo=TRUE WHERE rv.id=%s GROUP BY rv.id,u.nombre", (asignacion_id,))
            fila = cursor.fetchone()
        _cerrar(conexion, True)
        return jsonify({"id":fila[0],"ruta_id":fila[1],"vendedor_id":fila[2],"vendedor":fila[3],"dia_visita":fila[4],"activo":bool(fila[5]),"clientes":int(fila[6] or 0)})
    except (ConnectionError, psycopg2.IntegrityError) as error_bd:
        if conexion is not None: conexion.rollback(); conexion.close()
        return _error("La ruta o el vendedor ya tienen una asignación activa ese día", 409) if _duplicado(error_bd) else _error("No se pudo actualizar la asignación", 500)
    except psycopg2.Error:
        if conexion is not None: conexion.rollback(); conexion.close()
        return _error("No se pudo actualizar la asignación", 500)


@rutas_bp.put("/api/rutas/<int:ruta_id>/vendedores/<int:asignacion_id>")
@requiere_token
@requiere_rol(*ROLES)
def actualizar_vendedor_ruta(ruta_id, asignacion_id):
    return _cambiar_vendedor_ruta(ruta_id, asignacion_id)


@rutas_bp.delete("/api/rutas/<int:ruta_id>/vendedores/<int:asignacion_id>")
@requiere_token
@requiere_rol(*ROLES)
def desactivar_vendedor_ruta(ruta_id, asignacion_id):
    return _cambiar_vendedor_ruta(ruta_id, asignacion_id, borrar=True)


@rutas_bp.get("/api/rutas/semana")
@requiere_token
@requiere_rol(*ROLES)
def semana_rutas():
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            cursor.execute("""
                SELECT rv.dia_visita,z.id,z.nombre,r.id,r.nombre,r.punto_desde,r.punto_hasta,
                       rv.id,rv.vendedor_id,u.nombre,COUNT(DISTINCT ac.cliente_id)
                FROM ruta_vendedores rv JOIN rutas r ON r.id=rv.ruta_id AND r.activo=TRUE
                JOIN zonas z ON z.id=r.zona_id AND z.activo=TRUE
                JOIN usuarios u ON u.id=rv.vendedor_id
                LEFT JOIN asignaciones_clientes ac ON ac.ruta_id=r.id AND ac.vendedor_id=rv.vendedor_id AND ac.dia_visita=rv.dia_visita AND ac.activo=TRUE
                WHERE rv.activo=TRUE
                GROUP BY rv.dia_visita,z.id,z.nombre,r.id,r.nombre,r.punto_desde,r.punto_hasta,rv.id,rv.vendedor_id,u.nombre
                ORDER BY z.nombre,r.nombre,rv.id
            """)
            dias = {dia: {"dia":dia,"zonas":{}} for dia in DIAS}
            for fila in cursor.fetchall():
                dia = dias[fila[0]]
                zona = dia["zonas"].setdefault(fila[1], {"id":fila[1],"nombre":fila[2],"rutas":{}})
                ruta = zona["rutas"].setdefault(fila[3], {"id":fila[3],"nombre":fila[4],"punto_desde":fila[5],"punto_hasta":fila[6],"vendedores":[]})
                ruta["vendedores"].append({"id":fila[7],"vendedor_id":fila[8],"vendedor":fila[9],"clientes":int(fila[10] or 0)})
            respuesta = []
            for dia in DIAS:
                item = dias[dia]; item["zonas"] = list(item["zonas"].values())
                for zona in item["zonas"]: zona["rutas"] = list(zona["rutas"].values())
                respuesta.append(item)
        _cerrar(conexion, True)
        return jsonify({"dias":respuesta})
    except (ConnectionError, psycopg2.Error):
        if conexion is not None: conexion.rollback(); conexion.close()
        return _error("No se pudo cargar la semana de rutas", 500)


@rutas_bp.get("/api/rutas/<int:ruta_id>/clientes")
@requiere_token
@requiere_rol(*ROLES)
def clientes_de_ruta(ruta_id):
    vendedor_id, error = _entero(request.args.get("vendedor_id"), "vendedor_id") if request.args.get("vendedor_id") else (None, None)
    if error: return _error(error)
    conexion = None
    try:
        conexion = get_connection()
        with conexion.cursor() as cursor:
            if _obtener_ruta(cursor, ruta_id) is None: _cerrar(conexion, False); return _error("Ruta no encontrada", 404)
            resultado = _clientes_ruta(cursor, ruta_id, vendedor_id)
        _cerrar(conexion, True)
        return jsonify({"ruta_id":ruta_id,"clientes":resultado})
    except (ConnectionError, psycopg2.Error):
        if conexion is not None: conexion.rollback(); conexion.close()
        return _error("No se pudieron cargar los clientes de la ruta", 500)
