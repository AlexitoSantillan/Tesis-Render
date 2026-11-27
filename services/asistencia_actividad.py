"""Actividad comercial registrada en el servidor. Nunca consulta ubicación."""
from datetime import datetime, timedelta
from decimal import Decimal
from services.asistencia_horario import LIMA

# Umbral de presentación: no implica presencia física ni conexión permanente.
ACTIVIDAD_RECIENTE_MINUTOS = 30


def eventos_dia(cursor, vendedores, fecha, ahora):
    """Tres fuentes autorizadas; el límite superior evita eventos futuros."""
    inicio=datetime.combine(fecha,datetime.min.time(),tzinfo=LIMA)
    fin=inicio+timedelta(days=1)
    ids=[v["id"] for v in vendedores]
    salida={i:[] for i in ids}
    if not ids:
        return salida
    cursor.execute("""SELECT p.vendedor_id,p.id,p.fecha_creacion,c.id,c.nombre_negocio,p.total,p.origen
                      FROM pedidos p JOIN clientes c ON c.id=p.cliente_id
                      WHERE p.vendedor_id=ANY(%s) AND p.fecha_creacion >= %s
                      AND p.fecha_creacion < %s AND p.fecha_creacion <= %s
                      ORDER BY p.fecha_creacion,p.id""",(ids,inicio,fin,ahora))
    for vendedor,id_,hora,cliente,nombre,total,origen in cursor.fetchall():
        salida[vendedor].append({"tipo":"Pedido","id":id_,"hora":hora.astimezone(LIMA).isoformat(),
                                "cliente":{"id":cliente,"nombre":nombre},
                                "total":str(total.quantize(Decimal("0.01"))),
                                "origen":"OCR" if origen=="OCR" else "Manual"})
    cursor.execute("""SELECT v.vendedor_id,v.id,v.registrado_en,c.id,c.nombre_negocio,
                             v.fecha,v.hora_inicio,v.hora_fin,v.resultado,v.permanencia_segundos
                      FROM visitas v JOIN clientes c ON c.id=v.cliente_id
                      WHERE v.vendedor_id=ANY(%s) AND v.registrado_en >= %s
                      AND v.registrado_en < %s AND v.registrado_en <= %s
                      ORDER BY v.registrado_en,v.id""",(ids,inicio,fin,ahora))
    for vendedor,id_,hora,cliente,nombre,dia,entrada,salida_hora,resultado,permanencia in cursor.fetchall():
        salida[vendedor].append({"tipo":"Visita","id":id_,"hora":hora.astimezone(LIMA).isoformat(),
                                "cliente":{"id":cliente,"nombre":nombre},
                                "hora_inicio":datetime.combine(dia,entrada,tzinfo=LIMA).isoformat() if entrada else None,
                                "hora_fin":datetime.combine(dia,salida_hora,tzinfo=LIMA).isoformat() if salida_hora else None,
                                "resultado":resultado,"permanencia_segundos":permanencia})
    for vendedor in vendedores:
        login=vendedor.get("ultimo_login_en")
        if login is not None:
            login=login.astimezone(LIMA)
            if inicio <= login < fin and login <= ahora:
                salida[vendedor["id"]].append({"tipo":"Ingreso al sistema","hora":login.isoformat()})
        salida[vendedor["id"]].sort(key=lambda e:(e["hora"],e["tipo"],e.get("id",0)))
    return salida


def resumen_eventos(eventos):
    pedidos=[e for e in eventos if e["tipo"]=="Pedido"]
    return {"pedidos":len(pedidos),"visitas":sum(e["tipo"]=="Visita" for e in eventos),
            "total_pedidos":str(sum((Decimal(e["total"]) for e in pedidos),Decimal("0.00")))}


def estado_actividad(eventos, horario, ahora, fin_jornada):
    if not horario["esperado"]:
        return "Hoy no hay atención"
    if ahora > datetime.combine(ahora.date(),fin_jornada,tzinfo=LIMA):
        return "Jornada finalizada"
    comerciales=[e for e in eventos if e["tipo"] in ("Pedido","Visita")]
    if comerciales:
        ultima=max(datetime.fromisoformat(e["hora"]) for e in comerciales)
        return "Actividad reciente" if ahora-ultima <= timedelta(minutes=ACTIVIDAD_RECIENTE_MINUTOS) else "Con actividad hoy"
    return "Ingresó hoy, sin actividad registrada" if eventos else "Sin actividad registrada hoy"
