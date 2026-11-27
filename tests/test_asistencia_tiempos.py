from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from services.asistencia_horario import (
    consultar_horario,
    segundos_hasta_apertura_y_cierre,
)


LIMA = ZoneInfo("America/Lima")
FECHA_LUNES = date(2026, 11, 23)
CONFIG = {
    "actual": {
        "hora_entrada_oficial": time(7, 30),
        "tolerancia_minutos": 40,
        "temprano_hasta": time(7, 50),
        "dias_laborales": ("LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES", "SABADO"),
    },
    "historial": [],
    "vigencia": FECHA_LUNES,
    "excepciones": {},
}


def evaluar(hora, fecha=FECHA_LUNES, contexto=None):
    ahora = datetime.combine(fecha, hora).replace(tzinfo=LIMA)
    horario = consultar_horario(None, fecha, ahora, contexto or CONFIG)
    apertura, cierre = segundos_hasta_apertura_y_cierre(
        horario["estado"], ahora, horario["apertura"], horario["fin_exclusivo"]
    )
    return horario, apertura, cierre


def test_apertura_y_cierre_en_hora_lima():
    horario, hasta_apertura, hasta_cierre = evaluar(time(6, 0))
    assert horario["estado"] == "SIN_ABRIR"
    assert hasta_apertura == 5400
    assert hasta_cierre == 0

    horario, hasta_apertura, hasta_cierre = evaluar(time(7, 29, 59))
    assert horario["estado"] == "SIN_ABRIR"
    assert hasta_apertura == 1
    assert hasta_cierre == 0

    horario, hasta_apertura, hasta_cierre = evaluar(time(7, 30))
    assert horario["estado"] == "ABIERTA"
    assert hasta_apertura == 0
    assert hasta_cierre == 2460

    horario, hasta_apertura, hasta_cierre = evaluar(time(8, 10, 59))
    assert horario["estado"] == "ABIERTA"
    assert hasta_apertura == 0
    assert hasta_cierre == 1

    horario, hasta_apertura, hasta_cierre = evaluar(time(8, 11))
    assert horario["estado"] == "VENCIDA"
    assert hasta_apertura == 0
    assert hasta_cierre == 0


def test_domingo_y_dia_sin_atencion_devuelven_cero():
    domingo = date(2026, 11, 22)
    horario, hasta_apertura, hasta_cierre = evaluar(time(6), domingo)
    assert horario["estado"] == "SIN_ATENCION"
    assert (hasta_apertura, hasta_cierre) == (0, 0)

    feriado = dict(CONFIG)
    feriado["excepciones"] = {FECHA_LUNES: "Feriado de prueba"}
    horario, hasta_apertura, hasta_cierre = evaluar(time(6), contexto=feriado)
    assert horario["estado"] == "SIN_ATENCION"
    assert (hasta_apertura, hasta_cierre) == (0, 0)
