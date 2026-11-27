from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from routes.asistencia_dashboard_routes import (
    _margen_y_categoria,
    _riesgo_fila,
    _ventana_estado,
)


LIMA = ZoneInfo("America/Lima")
CONFIG = {
    "hora_entrada_oficial": time(7, 30),
    "tolerancia_minutos": 40,
    "temprano_hasta": time(7, 45),
    "dias_laborales": ("LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES", "SABADO"),
}


def marca(fecha, hora):
    return {"marca": datetime.combine(fecha, hora).replace(tzinfo=LIMA), "metodo": "FACIAL"}


def test_categorias_y_margen():
    fecha = date(2026, 11, 10)
    margen, categoria = _margen_y_categoria(marca(fecha, time(7, 45))["marca"], CONFIG)
    assert margen == 25
    assert categoria == "Temprano"
    assert _margen_y_categoria(marca(fecha, time(8, 10))["marca"], CONFIG)[1] == "Puntual"
    assert _margen_y_categoria(marca(fecha, time(8, 11))["marca"], CONFIG)[1] == "Tarde"


def test_sin_ventana():
    ahora = datetime(2026, 11, 26, 15, 0, tzinfo=LIMA)
    assert _ventana_estado(None, ahora) == "SIN_ABRIR"


def test_riesgo_conocido_y_fuera_de_ventana_sin_marca():
    trabajador = {"id": 7, "nombre": "Prueba", "rol": "VENDEDOR"}
    fechas = [date(2026, 11, 3) + timedelta(days=i) for i in range(5)]
    marcas = {(7, fecha): marca(fecha, time(8, 0)) for fecha in fechas}
    fuera = {(7, fechas[-1]): 1}
    marcas.pop((7, fechas[-1]))
    resultado = _riesgo_fila(trabajador, fechas, marcas, fuera, CONFIG)
    assert resultado["dias_observados"] == 5
    assert resultado["puntaje"] is not None
    assert resultado["nivel"] == "ambar"
    assert resultado["factores"]["sin_evidencia_suficiente"] is True


def test_datos_insuficientes():
    trabajador = {"id": 8, "nombre": "Prueba", "rol": "VENDEDOR"}
    fechas = [date(2026, 11, 3) + timedelta(days=i) for i in range(4)]
    marcas = {(8, fecha): marca(fecha, time(7, 40)) for fecha in fechas}
    resultado = _riesgo_fila(trabajador, fechas, marcas, {}, CONFIG)
    assert resultado["puntaje"] is None
    assert resultado["nivel"] == "datos_insuficientes"
