"""Generación de reportes PDF con el mismo payload que JSON/CSV/XLSX."""

import html
import io
import threading
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import current_app, jsonify
from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from services.reportes_export import _fecha_legible, _nombre_archivo, _texto, _valor_exportacion


MAX_FILAS_PDF = 2_000
TEAL = "#0e7c86"
AMARILLO = "#f2b705"
GRIS_FILA = "#f5f7f8"
_LOGO_NO_DISPONIBLE = object()
_LOGO_CACHE = _LOGO_NO_DISPONIBLE
_LOGO_LOCK = threading.Lock()

_ETIQUETAS_FILTROS = {
    "desde": "Desde", "hasta": "Hasta", "vendedor_id": "Vendedor",
    "cliente": "Cliente", "estado": "Estado", "metodo": "Método",
    "contexto": "Contexto", "estado_verificacion": "Verificación",
    "repartidor_id": "Repartidor", "dias": "Días", "categoria": "Categoría",
    "q": "Búsqueda", "condicion_pago": "Condición de pago",
    "tipo_precio": "Tipo de precio", "motivo": "Motivo", "tipo": "Tipo de visita",
}
_ETIQUETAS_RESUMEN = {
    "venta_total": "Venta total", "cantidad_pedidos": "Pedidos",
    "ticket_promedio": "Ticket promedio", "total_contado": "Total contado",
    "total_credito": "Total crédito", "total_menor": "Total menor",
    "total_mayor": "Total mayor", "total_vendido": "Total vendido",
    "productos_distintos": "Productos distintos", "productos": "Productos",
    "agotados": "Agotados", "bajo_minimo": "Bajo mínimo", "a_reponer": "Pedir ya",
    "vencidos": "Vencidos", "por_vencer": "Por vencer",
    "total_cajas_afectadas": "Cajas afectadas", "deuda_total": "Deuda total",
    "deuda_vencida": "Deuda vencida", "clientes_con_deuda": "Clientes con deuda",
    "clientes_con_deuda_vencida": "Clientes con deuda vencida",
    "total_cobrado_verificado": "Cobrado verificado", "por_verificar": "Por verificar",
    "observado": "Observado", "total_cobrado_entrega": "Cobrado en entrega",
    "total_cobrado_cobranza": "Cobrado en cobranza", "entregas": "Entregas",
    "entregadas": "Entregadas", "no_entregadas": "No entregadas",
    "total_entregado": "Total entregado", "devoluciones_por_recibir": "Devoluciones por recibir",
    "total_visitas": "Visitas", "con_pedido": "Con pedido", "sin_pedido": "Sin pedido",
    "permanencia_promedio_segundos": "Permanencia promedio (segundos)",
    "total_clientes": "Total de clientes", "activos": "Activos",
    "desactivados": "Desactivados", "sin_vendedor": "Sin vendedor",
    "registrados_en_rango": "Registrados en el rango",
}
_ESTADOS_COLOR = {
    "VENCIDA": "#b42318", "AGOTADO": "#b42318", "VENCIDO": "#b42318",
    "NO_ENTREGADO": "#b42318", "BAJO_MINIMO": "#b54708", "REPONER": "#b54708",
    "POR_VENCER": "#8a5a00", "PENDIENTE": "#8a5a00", "POR VERIFICAR": "#8a5a00",
    "VIGENTE": "#137333", "OK": "#137333", "ENTREGADO": "#137333",
    "VERIFICADO": "#137333", "NO_REQUIERE": "#137333",
}


def _logo_en_memoria():
    """Lee y reduce el logo una sola vez; devuelve None si no existe."""
    global _LOGO_CACHE
    if _LOGO_CACHE is not _LOGO_NO_DISPONIBLE:
        return _LOGO_CACHE
    with _LOGO_LOCK:
        if _LOGO_CACHE is not _LOGO_NO_DISPONIBLE:
            return _LOGO_CACHE
        ruta = Path(current_app.root_path) / "static" / "img" / "logo.png"
        if not ruta.is_file():
            _LOGO_CACHE = None
            return None
        try:
            from PIL import Image

            with Image.open(ruta) as original:
                original.load()
                logo = original.copy()
            logo.thumbnail((300, 300), Image.Resampling.LANCZOS)
            buffer = io.BytesIO()
            logo.save(buffer, format="PNG", optimize=True)
            buffer.seek(0)
            _LOGO_CACHE = (ImageReader(buffer), logo.width, logo.height, buffer)
        except Exception:
            current_app.logger.exception("No se pudo preparar el logo para PDF")
            _LOGO_CACHE = None
        return _LOGO_CACHE


def _escapar(valor):
    return html.escape("" if valor is None else str(valor), quote=True)


def _importe(valor):
    try:
        return f"S/ {Decimal(str(valor or 0)).quantize(Decimal('0.01')):,.2f}"
    except Exception:
        return _escapar(valor)


def _texto_celda(item, columna):
    _, _, tipo = columna
    valor = _valor_exportacion(item, columna)
    if tipo == "importe":
        return _importe(valor)
    if tipo == "fecha":
        return "" if valor is None else str(valor)
    if isinstance(valor, Decimal):
        return f"{valor:.2f}"
    return "" if valor is None else str(valor)


def _parrafo(texto, estilo, estado=False):
    color = _ESTADOS_COLOR.get(str(texto).upper()) if estado else None
    contenido = _escapar(texto)
    if color:
        contenido = f'<font color="{color}"><b>{contenido}</b></font>'
    return Paragraph(contenido or "—", estilo)


def _contexto_filtros(filtros):
    partes = []
    filtros = filtros or {}
    if filtros.get("desde") or filtros.get("hasta"):
        desde = _fecha_legible(filtros.get("desde")) if filtros.get("desde") else "Todos"
        hasta = _fecha_legible(filtros.get("hasta")) if filtros.get("hasta") else "Todos"
        partes.append(f"Rango de fechas: {desde} - {hasta}")
    else:
        partes.append("Rango de fechas: Todos")
    for clave, valor in filtros.items():
        if clave in {"desde", "hasta", "pagina", "limite"}:
            continue
        etiqueta = _ETIQUETAS_FILTROS.get(clave, clave.replace("_", " ").capitalize())
        partes.append(f"{etiqueta}: {_texto(valor) if valor not in (None, '') else 'Todos'}")
    return " · ".join(partes)


def _resumen_tarjetas(resumen, estilos):
    if not resumen:
        return None
    tarjetas = []
    for clave, valor in resumen.items():
        if isinstance(valor, dict):
            continue
        etiqueta = _ETIQUETAS_RESUMEN.get(clave, clave.replace("_", " ").capitalize())
        es_importe = clave not in {
            "total_clientes", "activos", "desactivados", "sin_vendedor",
            "registrados_en_rango",
        } and "segundos" not in clave and any(
            palabra in clave for palabra in (
                "total", "promedio", "deuda", "cobrado", "credito", "contado",
                "mayor", "menor", "vendido", "entregado", "cajas",
            )
        )
        mostrado = _importe(valor) if es_importe else _texto(valor)
        tarjetas.append([Paragraph(f"<b>{_escapar(mostrado)}</b>", estilos["valor"]), Paragraph(_escapar(etiqueta), estilos["etiqueta"])])
    if not tarjetas:
        return None
    tabla = Table([tarjetas], colWidths=[None] * len(tarjetas), hAlign="LEFT")
    tabla.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.white),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor(TEAL)),
        ("LINEBEFORE", (0, 0), (-1, -1), 2, colors.HexColor(TEAL)),
        ("INNERGRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#d9e2e5")),
        ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return tabla


def _grafico(slug, items):
    if not items:
        return None
    if slug == "ventas_por_vendedor":
        datos = [(str(item.get("vendedor", ""))[:18], float(item.get("total_vendido") or 0)) for item in items]
        titulo = "Ventas por vendedor"
        series = [([dato[1] for dato in datos], "Total vendido")]
    elif slug == "ventas_por_producto":
        datos = [(str(item.get("producto", ""))[:18], float(item.get("total_vendido") or 0)) for item in items[:10]]
        titulo = "Top 10 productos por venta"
        series = [([dato[1] for dato in datos], "Total vendido")]
    elif slug == "cobranza_cobros":
        agregados = {}
        for item in items:
            agregados[item.get("metodo", "OTRO")] = agregados.get(item.get("metodo", "OTRO"), 0) + float(item.get("monto") or 0)
        datos = [(str(k), v) for k, v in sorted(agregados.items())]
        titulo = "Cobros por método"
        series = [([dato[1] for dato in datos], "Monto")]
    elif slug == "entregas_por_repartidor":
        datos = [(str(item.get("repartidor", {}).get("nombre", ""))[:18], item) for item in items]
        if not datos:
            return None
        dibujo = Drawing(480, 175)
        dibujo.add(String(8, 160, "Estado de entregas por repartidor", fontName="Helvetica-Bold", fontSize=9, fillColor=colors.HexColor(TEAL)))
        maximo = max(sum(float(item.get(clave) or 0) for clave in ("entregadas", "no_entregadas", "pendientes")) for _, item in datos) or 1
        colores = {"entregadas": TEAL, "no_entregadas": "#d9534f", "pendientes": AMARILLO}
        for indice, (nombre, item) in enumerate(datos):
            y = 132 - indice * max(18, 105 / len(datos))
            dibujo.add(String(4, y + 3, nombre, fontSize=6))
            x = 72
            for clave in ("entregadas", "no_entregadas", "pendientes"):
                ancho = 390 * float(item.get(clave) or 0) / maximo
                dibujo.add(Rect(x, y, ancho, 11, fillColor=colors.HexColor(colores[clave]), strokeColor=None))
                x += ancho
        dibujo.add(String(72, 8, "Entregadas", fontSize=6, fillColor=colors.HexColor(TEAL)))
        dibujo.add(String(145, 8, "No entregadas", fontSize=6, fillColor=colors.HexColor("#d9534f")))
        dibujo.add(String(240, 8, "Pendientes", fontSize=6, fillColor=colors.HexColor(AMARILLO)))
        return dibujo
    else:
        return None
    if not datos:
        return None
    dibujo = Drawing(480, 175)
    dibujo.add(String(8, 160, titulo, fontName="Helvetica-Bold", fontSize=9, fillColor=colors.HexColor(TEAL)))
    grafico = VerticalBarChart()
    grafico.x = 38; grafico.y = 25; grafico.height = 125; grafico.width = 425
    grafico.data = [serie[0] for serie in series]
    grafico.categoryAxis.categoryNames = [dato[0] for dato in datos]
    grafico.categoryAxis.labels.fontSize = 6
    grafico.categoryAxis.labels.angle = 25
    grafico.valueAxis.valueMin = 0
    grafico.valueAxis.labels.fontSize = 6
    grafico.barWidth = max(5, min(22, 350 / max(len(datos), 1)))
    grafico.barSpacing = 2
    colores = [TEAL, "#d9534f", AMARILLO]
    for indice, color in enumerate(colores[:len(series)]):
        grafico.bars[indice].fillColor = colors.HexColor(color)
    dibujo.add(grafico)
    return dibujo


class _NumeradoCanvas(canvas.Canvas):
    def __init__(self, *args, usuario="usuario autenticado", **kwargs):
        kwargs.setdefault("pageCompression", 1)
        super().__init__(*args, **kwargs)
        self._estados = []
        self._usuario = usuario

    def showPage(self):
        self._estados.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._estados)
        for estado in self._estados:
            self.__dict__.update(estado)
            ancho, _ = self._pagesize
            self.saveState()
            self.setStrokeColor(colors.HexColor("#cfd8dc"))
            self.setLineWidth(0.5)
            self.line(18 * mm, 14 * mm, ancho - 18 * mm, 14 * mm)
            self.setFont("Helvetica", 7)
            self.setFillColor(colors.HexColor("#5f6b70"))
            generado = datetime.now(ZoneInfo("UTC")).astimezone(ZoneInfo("America/Lima")).strftime("%d/%m/%Y %H:%M")
            self.drawString(18 * mm, 9 * mm, f"Generado el {generado} (hora de Lima) por {self._usuario}")
            self.drawRightString(ancho - 18 * mm, 9 * mm, f"Página {self._pageNumber} de {total}")
            self.restoreState()
            super().showPage()
        super().save()


def _encabezado(pdf_canvas, doc, titulo, logo):
    ancho, alto = doc.pagesize
    pdf_canvas.saveState()
    if logo:
        try:
            _, ancho_px, alto_px, _ = logo
            max_ancho, max_alto = 20 * mm, 16 * mm
            escala = min(max_ancho / ancho_px, max_alto / alto_px)
            pdf_canvas.drawImage(logo[0], 18 * mm, alto - 24 * mm, width=ancho_px * escala, height=alto_px * escala, mask="auto", anchor="sw")
        except Exception:
            pass
    pdf_canvas.setFillColor(colors.HexColor("#263238"))
    pdf_canvas.setFont("Helvetica-Bold", 11)
    pdf_canvas.drawRightString(ancho - 18 * mm, alto - 11 * mm, "Confitería Albeyro")
    pdf_canvas.setFont("Helvetica", 8)
    pdf_canvas.drawRightString(ancho - 18 * mm, alto - 16 * mm, "Sistema Inteligente de Gestión de Pedidos")
    pdf_canvas.setFillColor(colors.HexColor(TEAL))
    pdf_canvas.rect(0, alto - 29 * mm, ancho, 8 * mm, fill=1, stroke=0)
    pdf_canvas.setFillColor(colors.white)
    pdf_canvas.setFont("Helvetica-Bold", 11)
    pdf_canvas.drawString(18 * mm, alto - 26 * mm, titulo)
    pdf_canvas.setFillColor(colors.HexColor(AMARILLO))
    pdf_canvas.rect(0, alto - 30 * mm, ancho, 1.2 * mm, fill=1, stroke=0)
    pdf_canvas.restoreState()


def _tabla(items, columnas, resumen, estilos, disponible):
    encabezados = [Paragraph(f"<b>{_escapar(columna[0])}</b>", estilos["encabezado"]) for columna in columnas]
    filas = [encabezados]
    for item in items:
        fila = []
        for columna in columnas:
            valor = _valor_exportacion(item, columna)
            texto = _texto_celda(item, columna)
            estado = columna[1] in {"estado", "estado_verificacion", "devolucion"} or str(valor).upper() in _ESTADOS_COLOR
            celda = _parrafo(texto, estilos["celda_derecha"] if columna[2] == "importe" else estilos["celda"], estado)
            fila.append(celda)
        filas.append(fila)
    if resumen:
        total = [Paragraph("<b>Total / resumen</b>", estilos["celda"])] + [Paragraph("", estilos["celda"]) for _ in columnas[1:]]
        for indice, columna in enumerate(columnas):
            clave = columna[1]
            valor = resumen.get(clave)
            if valor is None and clave == "total":
                valor = resumen.get("venta_total")
            if valor is None and clave == "monto":
                valor = resumen.get("total_cobrado_verificado")
            if valor is None and clave == "deuda_total":
                valor = resumen.get("deuda_total")
            if valor is None and clave == "total_entregado":
                valor = resumen.get("total_entregado")
            if valor is not None and not isinstance(valor, dict):
                total[indice] = Paragraph(f"<b>{_escapar(_importe(valor) if columna[2] == 'importe' else valor)}</b>", estilos["celda_derecha"] if columna[2] == "importe" else estilos["celda"])
        filas.append(total)
    longitudes = []
    for indice, columna in enumerate(columnas):
        valores = [columna[0]] + [_texto_celda(item, columna) for item in items]
        longitudes.append(max(8, min(32, max(len(str(valor)) for valor in valores) * 0.95)))
    suma = sum(longitudes)
    anchos = [disponible * valor / suma for valor in longitudes]
    tabla = Table(filas, colWidths=anchos, repeatRows=1, hAlign="LEFT")
    tabla.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(TEAL)),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cfd8dc")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -2 if resumen else -1), [colors.white, colors.HexColor(GRIS_FILA)]),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#e8f1f3")) if resumen else ("BACKGROUND", (0, 0), (0, 0), colors.white),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return tabla


def exportar_pdf(slug, titulo, filtros, items, columnas, resumen, usuario):
    if len(items) > MAX_FILAS_PDF:
        return jsonify({"mensaje": "La exportación PDF supera 2,000 filas. Acota las fechas o descarga el Excel."}), 413
    horizontal = len(columnas) > 6
    paginas = landscape(A4) if horizontal else A4
    ancho_disponible = (paginas[0] - 36 * mm)
    estilos_base = getSampleStyleSheet()
    estilos = {
        "contexto": ParagraphStyle("contexto", parent=estilos_base["Normal"], fontName="Helvetica", fontSize=8, leading=10, textColor=colors.HexColor("#455a64"), spaceAfter=5),
        "valor": ParagraphStyle("valor", parent=estilos_base["Normal"], fontName="Helvetica-Bold", fontSize=10, leading=12, textColor=colors.HexColor("#263238"), alignment=TA_CENTER),
        "etiqueta": ParagraphStyle("etiqueta", parent=estilos_base["Normal"], fontName="Helvetica", fontSize=6.5, leading=8, textColor=colors.HexColor("#607d8b"), alignment=TA_CENTER),
        "encabezado": ParagraphStyle("encabezado", parent=estilos_base["Normal"], fontName="Helvetica-Bold", fontSize=7, leading=8, textColor=colors.white, alignment=TA_LEFT),
        "celda": ParagraphStyle("celda", parent=estilos_base["Normal"], fontName="Helvetica", fontSize=7, leading=8.5, alignment=TA_LEFT),
        "celda_derecha": ParagraphStyle("celda_derecha", parent=estilos_base["Normal"], fontName="Helvetica", fontSize=7, leading=8.5, alignment=TA_RIGHT),
        "mensaje": ParagraphStyle("mensaje", parent=estilos_base["Normal"], fontName="Helvetica-Bold", fontSize=11, leading=14, textColor=colors.HexColor(TEAL), alignment=TA_CENTER, spaceBefore=20, spaceAfter=20),
    }
    logo = _logo_en_memoria()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=paginas, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=35 * mm, bottomMargin=20 * mm, title=titulo, author="Confitería Albeyro", subject=_contexto_filtros(filtros))
    historia = [Paragraph(_escapar(_contexto_filtros(filtros)), estilos["contexto"])]
    tarjetas = _resumen_tarjetas(resumen, estilos)
    if tarjetas:
        historia.extend([tarjetas, Spacer(1, 5 * mm)])
    grafico = _grafico(slug, items)
    if grafico:
        historia.extend([grafico, Spacer(1, 3 * mm)])
    if items:
        historia.append(_tabla(items, columnas, resumen, estilos, ancho_disponible))
    else:
        historia.append(Paragraph("No hay datos para los filtros seleccionados", estilos["mensaje"]))
    doc.build(historia, onFirstPage=lambda c, d: _encabezado(c, d, titulo, logo), onLaterPages=lambda c, d: _encabezado(c, d, titulo, logo), canvasmaker=lambda *args, **kwargs: _NumeradoCanvas(*args, usuario=usuario, **kwargs))
    nombre = _nombre_archivo(slug, filtros or {}, "pdf")
    from flask import Response
    respuesta = Response(buffer.getvalue(), mimetype="application/pdf")
    respuesta.headers["Content-Disposition"] = f'attachment; filename="{nombre}"'
    respuesta.headers["Cache-Control"] = "no-store"
    return respuesta
