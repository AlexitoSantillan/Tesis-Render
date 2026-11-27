"""Reportes de asistencia de solo lectura; comparten el horario del servidor."""
from datetime import date, datetime, time, timedelta
from statistics import mean
from zoneinfo import ZoneInfo
import psycopg2
from flask import Blueprint, jsonify, request
from database import get_connection
from utils.decorators import requiere_rol, requiere_token
from utils.tiempo import ahora_lima
from services.asistencia_horario import contexto_horario, consultar_horario, evaluar_marca

asistencia_dashboard_bp = Blueprint("asistencia_dashboard", __name__)
ROLES_TRABAJADORES = ("VENDEDOR","REPARTIDOR")
ROLES_HOY = ("GERENTE","ADMIN","SECRETARIA")
ROLES_GESTION = ("GERENTE","ADMIN")
LIMA = ZoneInfo("America/Lima")


def _error_interno(mensaje):
    from flask import current_app
    current_app.logger.exception(mensaje)
    return jsonify({"mensaje":"No se pudo consultar la asistencia. Intenta nuevamente"}),500


def _a_lima(valor):
    if valor is None:
        return None
    return valor.replace(tzinfo=LIMA) if valor.tzinfo is None else valor.astimezone(LIMA)


def _iso(valor):
    return _a_lima(valor).isoformat() if valor is not None else None


def _configuracion(cursor):
    return contexto_horario(cursor,date.min,date.max)["actual"]


def _limite(config):
    base = datetime.combine(date(2000, 1, 1), config["hora_entrada_oficial"])
    return (base + timedelta(minutes=config["tolerancia_minutos"])).time()


def _margen_y_categoria(marca, config):
    """Devuelve margen positivo antes del límite y categoría legible."""
    local = _a_lima(marca)
    hora = local.time().replace(tzinfo=None)
    fecha_base = datetime.combine(date(2000, 1, 1), hora)
    limite = _limite(config)
    limite_base = datetime.combine(date(2000, 1, 1), limite)
    margen = round((limite_base - fecha_base).total_seconds() / 60, 2)
    if hora <= config["temprano_hasta"]:
        categoria = "Temprano"
    elif hora <= limite:
        categoria = "Puntual"
    else:
        categoria = "Tarde"
    return margen, categoria


def _ventana_estado(fila, ahora):
    if fila is None:
        return "SIN_ABRIR"
    if fila[4] is not None:
        return "CERRADA"
    if ahora >= _a_lima(fila[3]):
        return "VENCIDA"
    return "ABIERTA"


def _marca_datetime(fecha,hora,registrado_en):
    return datetime.combine(fecha,hora,tzinfo=LIMA) if hora is not None else _a_lima(registrado_en)


def _trabajadores(cursor):
    cursor.execute("SELECT id,nombre,rol FROM usuarios WHERE activo AND rol=ANY(%s) ORDER BY nombre,id",(list(ROLES_TRABAJADORES),))
    return [dict(zip(("id","nombre","rol"),fila)) for fila in cursor.fetchall()]


def _marcas(cursor,desde,hasta):
    cursor.execute("""SELECT a.usuario_id,a.fecha,a.hora,a.metodo,a.registrado_en,
                             a.motivo_manual,a.marcado_por,u.nombre,u.rol
                      FROM asistencias a LEFT JOIN usuarios u ON u.id=a.marcado_por
                      WHERE a.tipo='ENTRADA' AND a.fecha BETWEEN %s AND %s
                      ORDER BY a.fecha,a.usuario_id,a.id""",(desde,hasta))
    return {(f[0],f[1]):{"marca":_marca_datetime(f[1],f[2],f[4]),"metodo":f[3],
                         "motivo_manual":f[5],"marcado_por":f[6],"nombre_autor":f[7],"rol_autor":f[8]}
            for f in cursor.fetchall()}


def _fuera_de_ventana(cursor,desde,hasta):
    cursor.execute("""SELECT usuario_id,(creado_en AT TIME ZONE 'America/Lima')::date,count(*)
                      FROM asistencia_verificaciones WHERE resultado='FUERA_DE_VENTANA'
                      AND (creado_en AT TIME ZONE 'America/Lima')::date BETWEEN %s AND %s
                      GROUP BY usuario_id,(creado_en AT TIME ZONE 'America/Lima')::date""",(desde,hasta))
    return {(f[0],f[1]):int(f[2]) for f in cursor.fetchall()}


def _horarios(cursor,desde,hasta,ahora):
    contexto=contexto_horario(cursor,desde,hasta)
    salida={}
    fecha=desde
    while fecha<=min(hasta,ahora.date()):
        salida[fecha]=consultar_horario(cursor,fecha,ahora,contexto)
        fecha+=timedelta(days=1)
    return contexto,salida


def _evaluadas(marcas,horarios,ahora):
    salida={}
    for clave,marca in marcas.items():
        horario=horarios.get(clave[1])
        if horario is None or not horario["esperado"] or marca["marca"] is None or marca["marca"]>ahora:
            continue
        margen,categoria,valida=evaluar_marca(marca,horario)
        if valida:
            salida[clave]={**marca,"margen":margen,"categoria":categoria}
    return salida


def _fila_hoy(trabajador,marca,horario):
    categoria="No corresponde" if not horario["esperado"] else ("Sin marcar" if horario["terminado"] else "Pendiente")
    return {"usuario_id":trabajador["id"],"trabajador":trabajador["nombre"],"rol":trabajador["rol"],
            "hora":_iso(marca["marca"]) if marca else None,"metodo":marca["metodo"] if marca else None,
            "categoria":marca["categoria"] if marca else categoria,"margen_minutos":marca["margen"] if marca else None}


def _ventana_json(horario):
    return {"fecha":horario["fecha"].isoformat(),"estado":horario["estado"],
            "abierta_en":_iso(horario["apertura"]),"cierra_en":_iso(horario["cierre"]),
            "cerrada_en":None,"motivo":horario["motivo"],"automatica":horario["automatica"]}


@asistencia_dashboard_bp.get("/api/asistencia/dashboard/hoy")
@requiere_token
@requiere_rol(*ROLES_HOY)
def asistencia_hoy():
    ahora=ahora_lima()
    conexion=None
    try:
        conexion=get_connection()
        with conexion.cursor() as cursor:
            horario=consultar_horario(cursor,ahora.date(),ahora)
            trabajadores=_trabajadores(cursor)
            marcas=_evaluadas(_marcas(cursor,ahora.date(),ahora.date()),{ahora.date():horario},ahora)
        filas=[_fila_hoy(t,marcas.get((t["id"],ahora.date())),horario) for t in trabajadores]
        presentes=len(marcas.keys() & {(t["id"],ahora.date()) for t in trabajadores})
        return jsonify({"fecha":str(ahora.date()),"hora_actual":_iso(ahora),"ventana":_ventana_json(horario),
                        "presentes":presentes,"esperados":len(trabajadores) if horario["esperado"] else 0,
                        "faltas":len(trabajadores)-presentes if horario["terminado"] else (0 if not horario["esperado"] else None),
                        "llegadas_hoy":filas,"parametros":{
                        "hora_entrada_oficial":horario["config"]["hora_entrada_oficial"].isoformat(),
                        "limite_entrada":horario["cierre"].time().isoformat(),
                        "temprano_hasta":horario["config"]["temprano_hasta"].isoformat()}})
    except (ConnectionError,psycopg2.Error,RuntimeError):
        return _error_interno("No se pudo consultar la asistencia de hoy")
    finally:
        if conexion is not None: conexion.close()


def _porcentaje(parte,total):
    return round(parte*100/total,2) if total else 0.0


def _validar_rango(args,ahora):
    try:
        desde=date.fromisoformat(args["desde"]) if args.get("desde") else ahora.date()-timedelta(days=30)
        hasta=date.fromisoformat(args["hasta"]) if args.get("hasta") else ahora.date()
    except (ValueError,TypeError):
        return None,None,"Las fechas deben tener formato AAAA-MM-DD"
    if desde>hasta or hasta>ahora.date():
        return None,None,"Elige un periodo ordenado que no termine en una fecha futura"
    return desde,hasta,None


@asistencia_dashboard_bp.get("/api/asistencia/dashboard/puntualidad")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def puntualidad():
    ahora=ahora_lima()
    desde,hasta,error=_validar_rango(request.args,ahora)
    if error: return jsonify({"mensaje":error}),400
    conexion=None
    try:
        conexion=get_connection()
        with conexion.cursor() as cursor:
            _,horarios=_horarios(cursor,desde,hasta,ahora)
            fechas=[f for f,h in horarios.items() if h["terminado"]]
            trabajadores=_trabajadores(cursor)
            marcas=_evaluadas(_marcas(cursor,desde,hasta),horarios,ahora)
            fuera=_fuera_de_ventana(cursor,desde,hasta)
        filas=[]
        for t in trabajadores:
            resumen={"Temprano":0,"Puntual":0,"Tarde":0}
            margenes=[];sin_marcar=sin_evidencia=intentos=0
            for fecha in fechas:
                marca=marcas.get((t["id"],fecha));intento=fuera.get((t["id"],fecha),0)
                intentos+=intento
                if marca:
                    resumen[marca["categoria"]]+=1;margenes.append(marca["margen"])
                else:
                    sin_marcar+=1;sin_evidencia+=int(intento>0)
            filas.append({"usuario_id":t["id"],"trabajador":t["nombre"],"rol":t["rol"],
                          "dias_observados":len(fechas),"dias_con_marca":len(margenes),
                          "promedio_margen_minutos":round(mean(margenes),2) if margenes else None,
                          "porcentaje_temprano":_porcentaje(resumen["Temprano"],len(fechas)),
                          "porcentaje_puntual":_porcentaje(resumen["Puntual"],len(fechas)),
                          "porcentaje_tarde":_porcentaje(resumen["Tarde"],len(fechas)),
                          "intentos_fuera_de_ventana":intentos,"dias_sin_marcar":sin_marcar,
                          "dias_sin_evidencia_suficiente":sin_evidencia})
        return jsonify({"desde":str(desde),"hasta":str(hasta),"trabajadores":filas})
    except (ConnectionError,psycopg2.Error,RuntimeError):
        return _error_interno("No se pudo consultar la puntualidad")
    finally:
        if conexion is not None: conexion.close()


def _riesgo_fila(trabajador, fechas, marcas, fuera, config):
    observados = []
    for fecha in fechas:
        marca = marcas.get((trabajador["id"], fecha))
        if marca is None:
            observados.append({"fecha": fecha, "margen": None, "categoria": None,
                               "fuera": fuera.get((trabajador["id"], fecha), 0)})
            continue
        margen, categoria = (marca["margen"],marca["categoria"]) if "margen" in marca else _margen_y_categoria(marca["marca"], config)
        observados.append({"fecha": fecha, "margen": margen, "categoria": categoria,
                           "fuera": fuera.get((trabajador["id"], fecha), 0)})
    observados.sort(key=lambda fila: fila["fecha"], reverse=True)
    dias_con_evidencia = sum(
        fila["margen"] is not None or fila["fuera"] > 0 for fila in observados
    )
    observados_10 = observados[:10]
    recent3 = [fila["margen"] for fila in observados[:3] if fila["margen"] is not None]
    previous10 = [fila["margen"] for fila in observados[3:13] if fila["margen"] is not None]
    margen_reciente = round(mean(recent3), 2) if recent3 else None
    margen_anterior = round(mean(previous10), 2) if previous10 else None
    if margen_reciente is not None and margen_anterior is not None:
        empeoramiento_minutos = round(margen_anterior - margen_reciente, 2)
        factor_empeoramiento = max(0.0, min(1.0, empeoramiento_minutos / config["tolerancia_minutos"]))
    else:
        empeoramiento_minutos = None
        factor_empeoramiento = 0.0
    margen_cercano = [fila for fila in observados if fila["margen"] is not None and fila["margen"] < 15]
    margen_cercano_10 = [fila for fila in observados_10 if fila["margen"] is not None and fila["margen"] < 15]
    incidencias = [
        fila for fila in observados_10
        if fila["categoria"] == "Tarde" or fila["fuera"] > 0 or fila["margen"] is None
    ]
    tardias = sum(fila["categoria"] == "Tarde" for fila in observados_10)
    fuera_count = sum(fila["fuera"] > 0 for fila in observados_10)
    sin_marcar = sum(fila["margen"] is None for fila in observados_10)
    factor_cercano = len(margen_cercano) / len(observados) if observados else 0.0
    factor_incidencias = len(incidencias) / len(observados_10) if observados_10 else 0.0
    puntaje = round(100 * (
        0.40 * factor_cercano
        + 0.30 * factor_empeoramiento
        + 0.30 * factor_incidencias
    ), 2)
    if dias_con_evidencia < 5:
        nivel = "datos_insuficientes"
        texto_nivel = "Datos insuficientes"
        puntaje_respuesta = None
    elif puntaje < 30:
        nivel = "verde"
        texto_nivel = "Verde"
        puntaje_respuesta = puntaje
    elif puntaje < 60:
        nivel = "ambar"
        texto_nivel = "Ámbar"
        puntaje_respuesta = puntaje
    else:
        nivel = "rojo"
        texto_nivel = "Rojo"
        puntaje_respuesta = puntaje
    if dias_con_evidencia < 5:
        razon = (
            f"Datos insuficientes: solo {dias_con_evidencia} días con evidencia "
            f"de los últimos {len(observados)} esperados"
        )
    elif len(margen_cercano_10) > 0:
        razon = (
            f"Marcó con menos de 15 minutos de margen "
            f"{len(margen_cercano_10)} de los últimos {len(observados_10)} días"
        )
    elif factor_empeoramiento > 0:
        razon = f"Su margen promedio empeoró {empeoramiento_minutos:.1f} minutos frente al período anterior"
    elif len(incidencias) > 0:
        razon = f"Tuvo incidencias en {len(incidencias)} de los últimos {len(observados_10)} días"
    else:
        razon = "Mantiene márgenes amplios y sin incidencias recientes"
    sin_evidencia = any(fila["margen"] is None and fila["fuera"] > 0 for fila in observados_10)
    if sin_evidencia:
        razon += "; existe al menos un intento fuera de ventana sin evidencia de hora de llegada"
    return {
        "usuario_id": trabajador["id"],
        "trabajador": trabajador["nombre"],
        "rol": trabajador["rol"],
        "dias_observados": dias_con_evidencia,
        "dias_con_ventana": len(observados),
        "puntaje": puntaje_respuesta,
        "nivel": nivel,
        "nivel_texto": texto_nivel,
        "razon_principal": razon,
        "factores": {
            "margen_menor_15_dias": len(margen_cercano),
            "margen_menor_15_proporcion": round(factor_cercano, 4),
            "margen_promedio_ultimos_3": margen_reciente,
            "margen_promedio_10_anteriores": margen_anterior,
            "empeoramiento_minutos": empeoramiento_minutos,
            "incidencias_ultimos_10_dias": len(incidencias),
            "tardias_confirmadas_ultimos_10_dias": tardias,
            "fuera_de_ventana_ultimos_10_dias": fuera_count,
            "dias_sin_marcar_ultimos_10_dias": sin_marcar,
            "dias_evaluados_ultimos_10": len(observados_10),
            "sin_evidencia_suficiente": bool(sin_evidencia),
        },
    }


@asistencia_dashboard_bp.get("/api/asistencia/dashboard/riesgo-manana")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def riesgo_manana():
    ahora=ahora_lima()
    conexion=None
    try:
        conexion=get_connection()
        with conexion.cursor() as cursor:
            contexto,horarios=_horarios(cursor,ahora.date()-timedelta(days=120),ahora.date(),ahora)
            fechas=sorted((f for f,h in horarios.items() if h["terminado"]),reverse=True)[:20]
            trabajadores=_trabajadores(cursor)
            desde=min(fechas) if fechas else ahora.date()
            marcas=_evaluadas(_marcas(cursor,desde,ahora.date()),horarios,ahora)
            fuera=_fuera_de_ventana(cursor,desde,ahora.date())
        return jsonify({"fecha_consulta":str(ahora.date()),
                        "criterio":"Últimos 20 días esperados ya terminados, sin domingos ni días sin atención",
                        "trabajadores":[_riesgo_fila(t,fechas,marcas,fuera,contexto["actual"]) for t in trabajadores]})
    except (ConnectionError,psycopg2.Error,RuntimeError):
        return _error_interno("No se pudo calcular el riesgo")
    finally:
        if conexion is not None: conexion.close()


# La constante documentada vive en el servicio para compartirla entre consultas.
from services.asistencia_actividad import eventos_dia, resumen_eventos, estado_actividad, ACTIVIDAD_RECIENTE_MINUTOS


def _vendedores(cursor, usuario_id=None):
    consulta="SELECT id,nombre,rol,ultimo_login_en FROM usuarios WHERE rol='VENDEDOR'"
    parametros=[]
    if usuario_id is None:
        consulta+=" AND activo"
    else:
        consulta+=" AND id=%s";parametros.append(usuario_id)
    cursor.execute(consulta+" ORDER BY nombre,id",parametros)
    return [dict(zip(("id","nombre","rol","ultimo_login_en"),fila)) for fila in cursor.fetchall()]


def _asistencia_json(marca, horario):
    if marca is None:
        categoria="No corresponde" if not horario["esperado"] else ("Sin marcar" if horario["terminado"] else "Pendiente")
        return {"ya_marco":False,"categoria":categoria,"hora":None,"metodo":None}
    _,categoria,valida=evaluar_marca(marca,horario)
    return {"ya_marco":valida,"categoria":categoria,"hora":_iso(marca["marca"]),"metodo":marca["metodo"],
            "marcado_por":{"id":marca["marcado_por"],"nombre":marca["nombre_autor"]} if marca["marcado_por"] is not None else None,
            "motivo":marca["motivo_manual"]}


@asistencia_dashboard_bp.get("/api/asistencia/dashboard/actividad")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def actividad():
    ahora=ahora_lima()
    conexion=None
    try:
        conexion=get_connection()
        with conexion.cursor() as cursor:
            horario=consultar_horario(cursor,ahora.date(),ahora)
            vendedores=_vendedores(cursor)
            eventos=eventos_dia(cursor,vendedores,ahora.date(),ahora)
            marcas=_marcas(cursor,ahora.date(),ahora.date())
            cursor.execute("SELECT hora_fin FROM parametros_monitoreo WHERE id=1")
            fila=cursor.fetchone()
            if fila is None: raise RuntimeError("Falta configurar el fin de jornada")
            fin_jornada=fila[0]
        filas=[]
        for vendedor in vendedores:
            dia=eventos[vendedor["id"]]
            marca=marcas.get((vendedor["id"],ahora.date()))
            if marca and marca["marca"]>ahora: marca=None
            filas.append({"usuario_id":vendedor["id"],"vendedor":vendedor["nombre"],
                          "estado":estado_actividad(dia,horario,ahora,fin_jornada),
                          "ultima_actividad":{"tipo":dia[-1]["tipo"],"hora":dia[-1]["hora"]} if dia else None,
                          "totales":resumen_eventos(dia),"asistencia":_asistencia_json(marca,horario)})
        return jsonify({"fecha":str(ahora.date()),"hora_actual":_iso(ahora),"fin_jornada":fin_jornada.isoformat(),
                        "actividad_reciente_minutos":ACTIVIDAD_RECIENTE_MINUTOS,"vendedores":filas})
    except (ConnectionError,psycopg2.Error,RuntimeError):
        return _error_interno("No se pudo consultar la actividad de vendedores")
    finally:
        if conexion is not None: conexion.close()


@asistencia_dashboard_bp.get("/api/asistencia/dashboard/vendedores/<int:usuario_id>/actividad")
@requiere_token
@requiere_rol(*ROLES_GESTION)
def detalle_actividad(usuario_id):
    ahora=ahora_lima()
    try:
        fecha=date.fromisoformat(request.args["fecha"]) if "fecha" in request.args else ahora.date()
    except (ValueError,TypeError):
        return jsonify({"mensaje":"La fecha debe tener formato AAAA-MM-DD"}),400
    if fecha>ahora.date():
        return jsonify({"mensaje":"No se puede consultar una fecha futura"}),400
    conexion=None
    try:
        conexion=get_connection()
        with conexion.cursor() as cursor:
            vendedores=_vendedores(cursor,usuario_id)
            if not vendedores:
                return jsonify({"mensaje":"No se encontró ese vendedor"}),404
            horario=consultar_horario(cursor,fecha,ahora)
            eventos=eventos_dia(cursor,vendedores,fecha,ahora)[usuario_id]
            marca=_marcas(cursor,fecha,fecha).get((usuario_id,fecha))
            if marca and marca["marca"]>ahora: marca=None
        asistencia=_asistencia_json(marca,horario)
        totales=resumen_eventos(eventos)
        if marca:
            eventos.append({"tipo":"Asistencia",**asistencia})
        eventos.sort(key=lambda e:(e["hora"],e["tipo"],e.get("id",0)))
        return jsonify({"fecha":str(fecha),"usuario_id":usuario_id,"vendedor":vendedores[0]["nombre"],
                        "dia_esperado":horario["esperado"],"motivo":horario["motivo"],
                        "asistencia":asistencia,"eventos":eventos,"totales":totales,
                        "aclaracion_login":"Solo se conserva el último ingreso al sistema; no hay un historial de ingresos"})
    except (ConnectionError,psycopg2.Error,RuntimeError):
        return _error_interno("No se pudo consultar el detalle del día")
    finally:
        if conexion is not None: conexion.close()
