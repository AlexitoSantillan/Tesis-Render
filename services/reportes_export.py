"""Exportación segura de los payloads de reportes a CSV y XLSX."""

import csv
import io
import re
from datetime import date, datetime
from decimal import Decimal

from flask import Response, jsonify

MAX_FILAS_EXPORTACION = 50_000
_FORMULA_PREFIJOS = ("=", "+", "-", "@", "\t", "\r")


def validar_formato(formato):
    formato = (formato or "json").lower()
    if formato not in {"json", "csv", "xlsx", "pdf"}:
        return None, jsonify({"mensaje": "formato debe ser csv, xlsx o pdf"}), 400
    return formato, None, None


def proteger_texto(valor):
    """Evita que Excel interprete texto recibido como fórmula."""
    if isinstance(valor, str) and valor.startswith(_FORMULA_PREFIJOS):
        return "'" + valor
    return valor


def _fecha_legible(valor):
    if valor is None:
        return ""
    if isinstance(valor, (datetime, date)):
        return valor.strftime("%d/%m/%Y %H:%M" if isinstance(valor, datetime) else "%d/%m/%Y")
    texto = str(valor)
    try:
        convertido = datetime.fromisoformat(texto.replace("Z", "+00:00"))
        return convertido.strftime("%d/%m/%Y %H:%M")
    except ValueError:
        try:
            return date.fromisoformat(texto).strftime("%d/%m/%Y")
        except ValueError:
            return texto


def _numero(valor):
    try:
        return Decimal(str(valor or 0)).quantize(Decimal("0.01"))
    except Exception:
        return valor


def _obtener(item, ruta):
    valor = item
    for parte in ruta.split("."):
        if isinstance(valor, dict):
            valor = valor.get(parte)
        else:
            return None
    return valor


def _texto(valor):
    if isinstance(valor, list):
        return " · ".join(_texto(parte) for parte in valor)
    if isinstance(valor, dict):
        if "texto" in valor:
            return valor["texto"]
        return "; ".join(f"{clave}: {_texto(dato)}" for clave, dato in valor.items())
    if isinstance(valor, bool):
        return "Sí" if valor else "No"
    return "" if valor is None else str(valor)


def _valor_exportacion(item, columna):
    encabezado, ruta, tipo = columna
    valor = _obtener(item, ruta)
    if tipo == "fecha":
        return _fecha_legible(valor)
    if tipo == "importe":
        return _numero(valor)
    return _texto(valor)


def _filtros_legibles(filtros):
    if not isinstance(filtros, dict):
        return []
    return [(str(clave), _fecha_legible(valor) if clave in {"desde", "hasta"} else _texto(valor))
            for clave, valor in filtros.items() if valor not in (None, "")]


def _nombre_archivo(slug, filtros, extension):
    desde = filtros.get("desde") if isinstance(filtros, dict) else None
    hasta = filtros.get("hasta") if isinstance(filtros, dict) else None
    desde = str(desde or "todos").replace("/", "-")
    hasta = str(hasta or "todos").replace("/", "-")
    seguro = re.sub(r"[^a-zA-Z0-9_-]", "_", slug)
    return f"reporte_{seguro}_{desde}_{hasta}.{extension}"


def _metadata(titulo, filtros, resumen):
    filas = [[titulo], ["Filtros aplicados"]]
    filas.extend([[clave, valor] for clave, valor in _filtros_legibles(filtros)])
    if resumen:
        filas.append([])
        filas.append(["Resumen"])
        for clave, valor in resumen.items():
            if isinstance(valor, dict):
                valor = "; ".join(f"{k}: {_texto(v)}" for k, v in valor.items())
            filas.append([clave, _texto(valor)])
    filas.append([])
    return filas


def exportar_reporte(slug, titulo, formato, filtros, items, columnas, resumen=None):
    if len(items) > MAX_FILAS_EXPORTACION:
        return jsonify({"mensaje": "La exportación supera 50,000 filas. Acota las fechas o aplica más filtros."}), 413
    nombre = _nombre_archivo(slug, filtros or {}, "csv" if formato == "csv" else "xlsx")
    datos = [[columna[0] for columna in columnas]]
    datos.extend([[_valor_exportacion(item, columna) for columna in columnas] for item in items])
    metadata = _metadata(titulo, filtros, resumen)
    if formato == "csv":
        salida = io.StringIO(newline="")
        escritor = csv.writer(salida, delimiter=",", lineterminator="\r\n")
        for fila in metadata + datos:
            escritor.writerow([proteger_texto(valor) for valor in fila])
        respuesta = Response("\ufeff" + salida.getvalue(), mimetype="text/csv; charset=utf-8")
    else:
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, PatternFill, Alignment
            from openpyxl.utils import get_column_letter
        except ImportError:
            return jsonify({"mensaje": "La exportación Excel no está disponible en este entorno."}), 500
        libro = Workbook()
        hoja = libro.active
        hoja.title = titulo[:31]
        for fila in metadata:
            hoja.append([proteger_texto(valor) for valor in fila])
        encabezado_fila = hoja.max_row + 1
        hoja.append([columna[0] for columna in columnas])
        for celda in hoja[encabezado_fila]:
            celda.font = Font(bold=True, color="FFFFFF")
            celda.fill = PatternFill("solid", fgColor="0E7C86")
            celda.alignment = Alignment(horizontal="center")
        for fila in datos[1:]:
            hoja.append([proteger_texto(valor) if not isinstance(valor, Decimal) else float(valor) for valor in fila])
        if resumen:
            hoja.append([])
            hoja.append(["Resumen"])
            for clave, valor in resumen.items():
                if isinstance(valor, dict):
                    valor = "; ".join(f"{k}: {_texto(v)}" for k, v in valor.items())
                hoja.append([clave, proteger_texto(_texto(valor))])
        for indice, columna in enumerate(columnas, start=1):
            ancho = max(len(str(hoja.cell(fila, indice).value or "")) for fila in range(1, hoja.max_row + 1)) + 2
            hoja.column_dimensions[get_column_letter(indice)].width = min(max(ancho, 12), 42)
            if columna[2] == "importe":
                for fila in range(encabezado_fila + 1, encabezado_fila + 1 + len(items)):
                    hoja.cell(fila, indice).number_format = 'S/ #,##0.00'
        hoja.freeze_panes = f"A{encabezado_fila + 1}"
        hoja.auto_filter.ref = f"A{encabezado_fila}:{get_column_letter(len(columnas))}{encabezado_fila + len(items)}"
        binario = io.BytesIO()
        libro.save(binario)
        respuesta = Response(binario.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    respuesta.headers["Content-Disposition"] = f'attachment; filename="{nombre}"'
    respuesta.headers["Cache-Control"] = "no-store"
    return respuesta
