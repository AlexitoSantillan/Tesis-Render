"""Consulta y serialización común del bloque de entrega de un pedido."""

from datetime import timezone
from zoneinfo import ZoneInfo

from utils.privacidad import enmascarar_dni


ROLES_GESTION = {"GERENTE", "ADMIN"}
ZONA_LIMA = ZoneInfo("America/Lima")


def fecha_lima_iso(valor):
    """Serializa una fecha siempre con la zona America/Lima."""
    if valor is None:
        return None
    if valor.tzinfo is None:
        valor = valor.replace(tzinfo=timezone.utc)
    return valor.astimezone(ZONA_LIMA).isoformat()


def usuario_puede_ver_entrega(rol, usuario_id, vendedor_id, repartidor_id):
    """Aplica la lista explícita de roles y la propiedad del recurso."""
    if rol in ROLES_GESTION:
        return True
    if rol == "VENDEDOR":
        return vendedor_id == usuario_id
    if rol == "REPARTIDOR":
        return repartidor_id == usuario_id
    return False


def construir_bloque_entrega(cursor, pedido_id, rol, usuario_id):
    """Devuelve (estado, bloque), donde estado es OK, NOT_FOUND o FORBIDDEN."""
    cursor.execute(
        "SELECT p.vendedor_id FROM pedidos p WHERE p.id=%s",
        (pedido_id,),
    )
    pedido = cursor.fetchone()
    if pedido is None:
        return "NOT_FOUND", None
    vendedor_id = pedido[0]

    cursor.execute(
        """
        SELECT e.id,e.estado,e.fecha_hora_entrega,e.repartidor_id,r.nombre,
               COALESCE(e.motivo_codigo,e.motivo_no_entrega),
               e.foto_url IS NOT NULL,e.firma_url IS NOT NULL,
               e.receptor_es_cliente,e.receptor_nombre,e.receptor_dni,
               e.receptor_relacion,e.saldo_al_firmar,p.condicion_pago
        FROM entregas e
        JOIN pedidos p ON p.id=e.pedido_id
        LEFT JOIN usuarios r ON r.id=e.repartidor_id
        WHERE e.pedido_id=%s
        ORDER BY COALESCE(e.fecha_hora_entrega,e.inicio_reparto_en) DESC,e.id DESC
        LIMIT 1
        """,
        (pedido_id,),
    )
    fila = cursor.fetchone()
    if fila is None:
        if rol in ROLES_GESTION or (rol == "VENDEDOR" and vendedor_id == usuario_id):
            return "OK", None
        return "FORBIDDEN", None

    entrega_id, estado, fecha_entrega, repartidor_id, repartidor_nombre, motivo, tiene_foto, tiene_firma, es_cliente, nombre, dni, relacion, saldo_firmar, condicion = fila
    if not usuario_puede_ver_entrega(rol, usuario_id, vendedor_id, repartidor_id):
        return "FORBIDDEN", None

    base = {
        "id": entrega_id,
        "estado": estado,
        "fecha_hora_entrega": fecha_lima_iso(fecha_entrega) if estado != "PENDIENTE" else None,
        "repartidor": {"id": repartidor_id, "nombre": repartidor_nombre} if repartidor_id else None,
        "motivo": motivo if estado != "PENDIENTE" else None,
        "tiene_foto": bool(tiene_foto),
        "tiene_firma": bool(tiene_firma),
        "condicion_pago": condicion,
        "saldo_al_firmar": float(saldo_firmar or 0) if estado != "PENDIENTE" else None,
        "saldo_actual": None,
        "adelanto": None,
        "pagos_entrega": None,
        "cobros_posteriores": None,
    }
    if estado == "PENDIENTE":
        base["receptor"] = None
        return "OK", base

    dni_visible = dni if rol in ROLES_GESTION else enmascarar_dni(dni)
    base["receptor"] = {
        "es_cliente": bool(es_cliente),
        "nombre": None if es_cliente else nombre,
        "relacion": None if es_cliente else relacion,
        "dni": None if es_cliente else dni_visible,
    }

    cursor.execute(
        """
        SELECT saldo,estado
        FROM cuentas_por_cobrar
        WHERE pedido_id=%s
        ORDER BY id DESC
        LIMIT 1
        """,
        (pedido_id,),
    )
    cuenta = cursor.fetchone()
    base["saldo_actual"] = float(cuenta[0]) if cuenta and cuenta[1] == "PENDIENTE" else 0.0

    cursor.execute(
        """
        SELECT monto,metodo,estado_verificacion,registrado_en,contexto
        FROM pagos
        WHERE pedido_id=%s
          AND ((contexto='ENTREGA' AND entrega_id=%s) OR contexto='COBRANZA')
        ORDER BY registrado_en,id
        """,
        (pedido_id, entrega_id),
    )
    pagos_entrega = []
    cobros_posteriores = []
    adelanto = 0.0
    for monto, metodo, estado_verificacion, registrado_en, contexto in cursor.fetchall():
        pago = {
            "monto": float(monto),
            "metodo": metodo,
            "estado_verificacion": estado_verificacion,
            "registrado_en": fecha_lima_iso(registrado_en),
        }
        if contexto == "ENTREGA":
            pagos_entrega.append(pago)
            if estado_verificacion != "OBSERVADO":
                adelanto += float(monto)
        elif contexto == "COBRANZA":
            cobros_posteriores.append(pago)
    base["adelanto"] = round(adelanto, 2)
    base["pagos_entrega"] = pagos_entrega
    base["cobros_posteriores"] = cobros_posteriores
    return "OK", base
