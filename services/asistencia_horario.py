"""Horario único de asistencia; el llamador aporta una sola hora del servidor."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

LIMA = ZoneInfo("America/Lima")
DIAS = ("LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES", "SABADO", "DOMINGO")


def bloquear_dia(cursor, fecha):
    """Serializa marcas y excepciones de la misma fecha, incluso sin ventana."""
    cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", (25025, fecha.toordinal()))


def categoria_marcacion(marca, temprano, cierre):
    """Los límites publicados incluyen todo su minuto, también al consultar una marca."""
    fin = cierre.replace(second=0, microsecond=0) + timedelta(minutes=1)
    fin_temprano = temprano.replace(second=0, microsecond=0) + timedelta(minutes=1)
    if marca < fin_temprano:
        return "Temprano"
    return "Puntual" if marca < fin else "Tarde"


def contexto_horario(cursor, desde, hasta):
    """Carga parámetros e historial una vez. Solo SELECT; no crea ventanas."""
    cursor.execute("""SELECT hora_entrada_oficial,tolerancia_minutos,temprano_hasta,
                             dias_laborales,horario_automatico_desde
                      FROM parametros_asistencia WHERE id=1""")
    fila = cursor.fetchone()
    if fila is None:
        raise RuntimeError("Falta configurar el horario de asistencia")
    claves = ("hora_entrada_oficial","tolerancia_minutos","temprano_hasta","dias_laborales")
    actual = dict(zip(claves,fila[:4]))
    cursor.execute("""SELECT hora_entrada_oficial,tolerancia_minutos,temprano_hasta,
                             dias_laborales,cambiado_en
                      FROM parametros_asistencia_historial ORDER BY cambiado_en,id""")
    historial = [(r[4].astimezone(LIMA),dict(zip(claves,r[:4]))) for r in cursor.fetchall()]
    cursor.execute("""SELECT fecha,motivo FROM asistencia_dias_sin_atencion
                      WHERE activo AND fecha BETWEEN %s AND %s""",(desde,hasta))
    return {"actual":actual,"historial":historial,"vigencia":fila[4],
            "excepciones":dict(cursor.fetchall())}


def consultar_horario(cursor, fecha, ahora, contexto=None):
    """Calcula cualquier día sin escrituras, usando el historial anterior a la vigencia.

    La primera instantánea sirve para fechas anteriores al primer historial:
    es la configuración anterior conservada por la 025, nunca la nueva 07:50.
    Los cambios de parámetros se interpretan por fecha local de vigencia.
    """
    contexto = contexto or contexto_horario(cursor,fecha,fecha)
    automatico = fecha >= contexto["vigencia"]
    config = contexto["actual"]
    if not automatico and contexto["historial"]:
        anteriores = [c for instante,c in contexto["historial"] if instante.date() <= fecha
                      and instante.date() < contexto["vigencia"]]
        config = anteriores[-1] if anteriores else contexto["historial"][0][1]
    apertura = datetime.combine(fecha,config["hora_entrada_oficial"],tzinfo=LIMA)
    cierre = apertura + timedelta(minutes=config["tolerancia_minutos"])
    temprano = datetime.combine(fecha,config["temprano_hasta"],tzinfo=LIMA)
    fin = cierre.replace(second=0,microsecond=0)+timedelta(minutes=1) if automatico else cierre
    motivo = contexto["excepciones"].get(fecha)
    if motivo is None and (fecha.weekday()==6 or DIAS[fecha.weekday()] not in config["dias_laborales"]):
        motivo = "Hoy no es un día de atención"
    ahora = ahora.astimezone(LIMA)
    if motivo:
        estado,mensaje = "SIN_ATENCION","Hoy no hay atención: "+motivo
    elif ahora < apertura:
        estado,mensaje = "SIN_ABRIR","La asistencia abre a las "+apertura.strftime("%H:%M")
    elif ahora < fin:
        estado,mensaje = "ABIERTA","Puedes marcar hasta las "+cierre.strftime("%H:%M")
    else:
        estado,mensaje = "VENCIDA","La asistencia terminó. Solicita al gerente una marca manual con motivo"
    return {"fecha":fecha,"config":config,"automatica":automatico,"esperado":motivo is None,
            "estado":estado,"motivo":motivo,"mensaje":mensaje,"apertura":apertura,
            "cierre":cierre,"temprano":temprano,"fin_exclusivo":fin,
            "terminado":motivo is None and ahora >= fin}


def evaluar_marca(marca, horario):
    """Clasifica evidencia existente, sin convertir intentos o marcas irregulares en tardanzas."""
    instante = marca["marca"].astimezone(LIMA)
    margen = round((horario["cierre"]-instante).total_seconds()/60,2)
    if not horario["automatica"]:
        categoria = "Temprano" if instante <= horario["temprano"] else ("Puntual" if instante <= horario["cierre"] else "Tarde")
        return margen,categoria,True
    categoria = categoria_marcacion(instante,horario["temprano"],horario["cierre"])
    valida = horario["esperado"] and horario["apertura"] <= instante < horario["fin_exclusivo"] and marca["metodo"] == "FACIAL"
    if instante >= horario["fin_exclusivo"]:
        valida = (horario["esperado"] and marca["metodo"] == "MANUAL"
                  and marca.get("rol_autor") in ("GERENTE","ADMIN")
                  and bool(marca.get("motivo_manual")) and marca.get("marcado_por") is not None)
    return margen,categoria if valida else "Marca por revisar",bool(valida)


def segundos_hasta_apertura_y_cierre(estado, ahora, apertura, fin_exclusivo):
    """Cuenta regresiva calculada en el servidor; devuelve 0 si no aplica.

    ``segundos_hasta_cierre`` usa ``fin_exclusivo`` para coincidir exactamente
    con el instante en que el estado pasa de ABIERTA a VENCIDA, incluido el
    minuto completo publicado por la regla de asistencia automática.
    """
    ahora = ahora.astimezone(LIMA)
    if estado == "SIN_ABRIR":
        return max(0, int((apertura - ahora).total_seconds())), 0
    if estado == "ABIERTA":
        return 0, max(0, int((fin_exclusivo - ahora).total_seconds()))
    return 0, 0


def horario_asistencia(cursor, ahora):
    """Usa el mismo cálculo de los reportes y crea la fila solo para marcación.

    El llamador captura el reloj una vez y confirma la transacción. El minuto
    de cierre completo está admitido. No depende de tareas programadas.
    """
    ahora = ahora.astimezone(LIMA)
    fecha = ahora.date()
    bloquear_dia(cursor,fecha)
    contexto = contexto_horario(cursor,fecha,fecha)
    horario = consultar_horario(cursor,fecha,ahora,contexto)
    if not horario["automatica"]:
        horario.update(estado="SIN_ATENCION",motivo="El horario automático todavía no regía en esta fecha",
                       mensaje="El horario automático todavía no regía en esta fecha")
    ventana = None
    if horario["estado"] != "SIN_ATENCION":
        cursor.execute("""INSERT INTO asistencia_ventanas
                          (fecha,abierta_en,cierra_en,abierta_por,automatica)
                          VALUES (%s,%s,%s,NULL,TRUE) ON CONFLICT (fecha) DO NOTHING""",
                       (fecha,horario["apertura"],horario["cierre"]))
        cursor.execute("""SELECT id,fecha,abierta_en,cierra_en,cerrada_en,abierta_por
                          FROM asistencia_ventanas WHERE fecha=%s FOR UPDATE""",(fecha,))
        ventana = cursor.fetchone()
    estado = horario["estado"]
    segundos_apertura, segundos_cierre = segundos_hasta_apertura_y_cierre(
        estado, ahora, horario["apertura"], horario["fin_exclusivo"]
    )
    return {"estado":estado,"hora_actual":ahora.isoformat(),
            "apertura":horario["apertura"].isoformat(),"cierre":horario["cierre"].isoformat(),
            "temprano_hasta":horario["temprano"].isoformat(),
            "abierta_en":horario["apertura"].isoformat(),"cierra_en":horario["cierre"].isoformat(),
            "cerrada_en":None,"abierta_por":None,"automatica":True,
            "motivo":horario["motivo"],"mensaje":horario["mensaje"],
            "categoria":categoria_marcacion(ahora,horario["temprano"],horario["cierre"]),
            "segundos_restantes":max(0,int((horario["fin_exclusivo"]-ahora).total_seconds())) if estado=="ABIERTA" else 0,
            "segundos_hasta_apertura":segundos_apertura,
            "segundos_hasta_cierre":segundos_cierre,
            "ventana_id":ventana[0] if ventana else None},ventana
