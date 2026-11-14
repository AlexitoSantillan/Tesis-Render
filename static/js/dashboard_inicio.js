"use strict";

const DB_MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
let dbMes = null;
let dbMesMaximo = null;
let dbGraficoDias = null;

const dbEl = (id) => document.getElementById(id);

function dbPartesHoy() {
    const partes = new Intl.DateTimeFormat("en-CA", {timeZone: "America/Lima", year: "numeric", month: "2-digit", day: "2-digit"}).formatToParts(new Date());
    const valores = Object.fromEntries(partes.filter((parte) => parte.type !== "literal").map((parte) => [parte.type, parte.value]));
    return {ano: Number(valores.year), mes: Number(valores.month), dia: Number(valores.day)};
}

function dbFechaHoyTexto() {
    const partes = Object.fromEntries(new Intl.DateTimeFormat("en-US", {timeZone: "America/Lima", weekday: "long", day: "numeric", month: "2-digit", year: "numeric"}).formatToParts(new Date()).filter((parte) => parte.type !== "literal").map((parte) => [parte.type, parte.value]));
    const dias = {Sunday: "domingo", Monday: "lunes", Tuesday: "martes", Wednesday: "miércoles", Thursday: "jueves", Friday: "viernes", Saturday: "sábado"};
    return `${dias[partes.weekday]} ${Number(partes.day)} de ${DB_MESES[Number(partes.month) - 1]} de ${partes.year}`;
}

function dbMesValido(mes) {
    return typeof mes === "string" && /^\d{4}-(0[1-9]|1[0-2])$/.test(mes);
}

function dbMesTexto(mes) {
    if (!dbMesValido(mes)) return "Mes seleccionado";
    const partes = mes.split("-");
    return `${DB_MESES[Number(partes[1]) - 1]} ${partes[0]}`;
}

function dbMesMover(mes, delta) {
    const partes = mes.split("-").map(Number);
    let ano = partes[0];
    let numero = partes[1] + delta;
    if (numero === 0) { numero = 12; ano -= 1; }
    if (numero === 13) { numero = 1; ano += 1; }
    return `${ano}-${String(numero).padStart(2, "0")}`;
}

function dbDinero(valor) {
    return `S/ ${Number(valor || 0).toLocaleString("es-PE", {minimumFractionDigits: 2, maximumFractionDigits: 2})}`;
}

function dbMostrarError(mensaje) {
    dbEl("db-error-text").textContent = mensaje;
    dbEl("db-error").classList.remove("d-none");
}

function dbLimpiarError() {
    dbEl("db-error-text").textContent = "";
    dbEl("db-error").classList.add("d-none");
}

function dbColorMedidor(progreso) {
    const rojo = [217, 76, 76];
    const amarillo = [242, 183, 5];
    const verde = [84, 189, 117];
    const inicio = progreso < 0.5 ? rojo : amarillo;
    const fin = progreso < 0.5 ? amarillo : verde;
    const tramo = progreso < 0.5 ? progreso * 2 : (progreso - 0.5) * 2;
    return `rgb(${inicio.map((valor, indice) => Math.round(valor + (fin[indice] - valor) * tramo)).join(",")})`;
}

function dbSvg(nombre, atributos = {}) {
    const nodo = document.createElementNS("http://www.w3.org/2000/svg", nombre);
    Object.entries(atributos).forEach(([clave, valor]) => nodo.setAttribute(clave, String(valor)));
    return nodo;
}

function dbRenderMedidor(datos) {
    const contenedor = dbEl("db-medidor");
    contenedor.replaceChildren();
    if (datos.comercial === null) {
        const aviso = document.createElement("p"); aviso.className = "db-vacio"; aviso.textContent = "No disponible"; contenedor.appendChild(aviso); return;
    }
    const svg = dbSvg("svg", {viewBox: "0 0 420 310", role: "img", "aria-label": "Medidor de ventas del mes"});
    const defs = dbSvg("defs");
    const gradiente = dbSvg("linearGradient", {id: "db-gradiente-medidor", x1: "0%", y1: "0%", x2: "100%", y2: "0%"});
    [["0%", "#d94c4c"], ["50%", "#f2b705"], ["100%", "#54bd75"]].forEach(([offset, color]) => gradiente.appendChild(dbSvg("stop", {offset, "stop-color": color})));
    defs.appendChild(gradiente);
    svg.appendChild(defs);

    const centroX = 210;
    const centroY = 200;
    const radio = 160;
    const inicio = 150 * Math.PI / 180;
    const amplitud = 240 * Math.PI / 180;
    const total = Number(datos?.kpis?.ventas?.total_vendido || 0);
    const mejor = datos?.comercial?.mejor_mes;
    const mejorTotal = Number(mejor?.total_vendido || 0);
    const escala = mejorTotal > 0 ? mejorTotal : (total > 0 ? total * 1.25 : 1);
    const avanceObjetivo = Math.max(0, Math.min(1, total / escala));
    const esMejor = Boolean(mejor && mejor.etiqueta === datos.mes);
    const marcas = [];

    for (let indice = 0; indice < 40; indice += 1) {
        const progreso = indice / 39;
        const angulo = inicio + amplitud * progreso;
        const exterior = [centroX + Math.cos(angulo) * radio, centroY + Math.sin(angulo) * radio];
        const interior = [centroX + Math.cos(angulo) * (radio - 15), centroY + Math.sin(angulo) * (radio - 15)];
        const marca = dbSvg("line", {x1: interior[0], y1: interior[1], x2: exterior[0], y2: exterior[1], "stroke-width": 6, "stroke-linecap": "round", stroke: "#dce5e6"});
        svg.appendChild(marca);
        marcas.push({elemento: marca, progreso});
    }
    const aguja = dbSvg("line", {x1: centroX, y1: centroY, x2: centroX, y2: centroY - radio + 25, stroke: "#173b40", "stroke-width": 3, "stroke-linecap": "round"});
    svg.appendChild(aguja);
    svg.appendChild(dbSvg("circle", {cx: centroX, cy: centroY, r: 10, fill: "#fff", stroke: "#173b40", "stroke-width": 3}));
    svg.appendChild(dbSvg("circle", {cx: centroX, cy: centroY, r: 4, fill: "#f2b705"}));
    contenedor.appendChild(svg);

    const copia = document.createElement("div");
    copia.className = "db-medidor-copia";
    const valor = document.createElement("strong");
    valor.textContent = dbDinero(total);
    const leyenda = document.createElement("span");
    leyenda.className = esMejor ? "db-medidor-record" : "";
    if (esMejor) leyenda.textContent = "🏆 ¡Mejor mes registrado!";
    else if (!mejor || mejorTotal <= 0) leyenda.textContent = total > 0 ? "Primer mes registrado" : "Aún no hay ventas en este mes";
    else leyenda.textContent = `${(total / mejorTotal * 100).toFixed(1)} % del mejor mes (${dbMesTexto(mejor.etiqueta)})`;
    const mejorLinea = document.createElement("small");
    mejorLinea.textContent = mejor ? `Mejor mes: ${dbMesTexto(mejor.etiqueta)} · ${dbDinero(mejorTotal)}` : "Sin historial de ventas";
    copia.append(valor, leyenda, mejorLinea);
    contenedor.appendChild(copia);

    const inicioAnimacion = performance.now();
    const animar = (ahora) => {
        const transcurrido = Math.min(1, (ahora - inicioAnimacion) / 900);
        const suavizado = 1 - Math.pow(1 - transcurrido, 3);
        const avance = avanceObjetivo * suavizado;
        marcas.forEach(({elemento, progreso}) => {
            if (avance === 1 || progreso < avance) elemento.setAttribute("stroke", dbColorMedidor(progreso));
        });
        const angulo = inicio + amplitud * avance;
        aguja.setAttribute("x2", String(centroX + Math.cos(angulo) * (radio - 25)));
        aguja.setAttribute("y2", String(centroY + Math.sin(angulo) * (radio - 25)));
        if (transcurrido < 1) window.requestAnimationFrame(animar);
    };
    window.requestAnimationFrame(animar);
}

function dbRenderKpis(datos) {
    const ventas = datos.kpis?.ventas;
    const pedidos = datos.kpis?.pedidos;
    const cobrar = datos.kpis?.por_cobrar;
    const cobrado = datos.kpis?.cobrado_mes;
    const entregas = datos.kpis?.entregas;
    const inventario = datos.kpis?.inventario;
    dbEl("db-ventas-total").textContent = ventas ? dbDinero(ventas.total_vendido) : "No disponible";
    const variacion = dbEl("db-ventas-variacion");
    if (!ventas || ventas.variacion_porcentual == null) {
        variacion.textContent = "Sin mes anterior para comparar";
        variacion.className = "db-kpi-meta";
    } else {
        variacion.textContent = `${Number(ventas.variacion_porcentual) >= 0 ? "▲ +" : "▼ "}${Number(ventas.variacion_porcentual).toFixed(1)} % vs mes anterior`;
        variacion.className = `db-kpi-meta ${Number(ventas.variacion_porcentual) >= 0 ? "db-positivo" : "db-negativo"}`;
    }
    dbEl("db-pedidos-total").textContent = pedidos ? String(pedidos.cantidad_mes ?? 0) : "No disponible";
    dbEl("db-pedidos-pendientes").textContent = pedidos ? `${pedidos.pendientes_confirmar ?? 0} pendientes de confirmar` : "No disponible";
    dbEl("db-cobrar-total").textContent = cobrar ? dbDinero(cobrar.total) : "No disponible";
    dbEl("db-cobrar-vencido").textContent = cobrar ? `${dbDinero(cobrar.vencido)} vencido` : "No disponible";
    dbEl("db-cobrado-total").textContent = cobrado ? dbDinero(cobrado.total) : "No disponible";
    dbEl("db-entregas-pendientes").textContent = entregas ? String(entregas.pendientes ?? 0) : "No disponible";
    dbEl("db-inventario-reponer").textContent = inventario ? `${inventario.por_reponer ?? 0} por reponer` : "No disponible";
    dbEl("db-inventario-vencer").textContent = inventario ? `${inventario.lotes_por_vencer ?? 0} lotes por vencer` : "No disponible";
    const esMesActual = (datos.mes || dbMes) === dbMesMaximo;
    ["db-nota-cobrar", "db-nota-entregas", "db-nota-inventario"].forEach((id) => dbEl(id).classList.toggle("d-none", esMesActual));
}

function dbTexto(texto, clase = "") {
    const nodo = document.createElement("span");
    nodo.className = clase;
    nodo.textContent = texto;
    return nodo;
}

function dbBarraProgreso(porcentaje, clase = "") {
    const barra = document.createElement("div");
    barra.className = `db-progreso ${clase}`;
    const relleno = document.createElement("span");
    relleno.style.width = `${Math.max(0, Math.min(100, Number(porcentaje) || 0))}%`;
    barra.appendChild(relleno);
    return barra;
}

function dbRenderAsistencia(bloque) {
    const contenedor = dbEl("db-asistencia-contenido");
    contenedor.replaceChildren();
    if (bloque === null || bloque === undefined) { contenedor.appendChild(dbTexto("No disponible", "db-no-disponible")); return; }
    const ventana = String(bloque.ventana || "").toLowerCase();
    if (ventana === "sin_abrir") {
        contenedor.append(dbTexto("Ventana sin abrir", "db-estado db-estado-gris"), dbTexto(`${Number(bloque.total_trabajadores || 0)} trabajadores esperados`, "db-operacion-meta"));
        return;
    }
    const presentes = Number(bloque.presentes || 0);
    const total = Number(bloque.total_trabajadores || 0);
    contenedor.appendChild(dbTexto(`Presentes ${presentes} de ${total}`, "db-operacion-principal"));
    contenedor.appendChild(dbBarraProgreso(total ? presentes / total * 100 : 0));
    if (ventana === "abierta") contenedor.appendChild(dbTexto(`Cierra a las ${bloque.cierra_en || "—"}`, "db-operacion-meta"));
    else if (ventana === "cerrada") {
        const faltas = Number(bloque.faltas || 0);
        contenedor.appendChild(dbTexto(faltas > 0 ? `${faltas} faltas` : "Asistencia completa", faltas > 0 ? "db-operacion-meta db-alerta-roja" : "db-operacion-meta db-alerta-verde"));
    }
}

function dbRenderVisitas(bloque) {
    const contenedor = dbEl("db-visitas-contenido");
    contenedor.replaceChildren();
    if (bloque === null || bloque === undefined) { contenedor.appendChild(dbTexto("No disponible", "db-no-disponible")); return; }
    const programados = Number(bloque.clientes_programados || 0);
    if (!programados) { contenedor.appendChild(dbTexto("Sin clientes programados hoy", "db-operacion-meta")); return; }
    const porcentaje = Math.max(0, Math.min(100, Number(bloque.cumplimiento_porcentual) || 0));
    const fila = document.createElement("div"); fila.className = "db-visitas-resumen";
    const anillo = document.createElement("div"); anillo.className = "db-visitas-anillo"; anillo.style.setProperty("--db-progreso-visitas", `${porcentaje}%`); anillo.appendChild(dbTexto(`${porcentaje.toFixed(0)}%`));
    fila.appendChild(anillo);
    fila.appendChild(dbTexto(`${Number(bloque.visitados_validos || 0)} de ${programados} clientes visitados`, "db-operacion-principal"));
    contenedor.appendChild(fila);
}

function dbRenderEntregasHoy(bloque) {
    const contenedor = dbEl("db-entregas-hoy-contenido");
    contenedor.replaceChildren();
    if (bloque === null || bloque === undefined) { contenedor.appendChild(dbTexto("No disponible", "db-no-disponible")); return; }
    const resueltas = Number(bloque.resueltas || 0); const pendientes = Number(bloque.pendientes || 0); const total = resueltas + pendientes;
    if (!total) { contenedor.appendChild(dbTexto("Sin entregas hoy", "db-operacion-meta")); return; }
    const fila = document.createElement("div"); fila.className = "db-entregas-resumen";
    fila.append(dbTexto(`${resueltas} resueltas`, "db-operacion-principal"), dbTexto(`${pendientes} pendientes`, "db-operacion-meta"));
    fila.appendChild(dbBarraProgreso(resueltas / total * 100)); contenedor.appendChild(fila);
}

function dbRenderOperacion(datos) {
    dbEl("db-operacion-fecha").textContent = dbFechaHoyTexto();
    const bloque = datos.operacion_hoy || {};
    dbRenderAsistencia(bloque.asistencia);
    dbRenderVisitas(bloque.visitas);
    dbRenderEntregasHoy(bloque.entregas);
}

function dbCrearAlertaVacia(contenedor) {
    contenedor.replaceChildren();
    const fila = document.createElement("div"); fila.className = "db-alerta-vacia";
    fila.append(dbTexto("✓", "db-alerta-check"), dbTexto("Todo en orden"));
    contenedor.appendChild(fila);
}

function dbRenderAlertasLista(contenedor, lista, creador) {
    contenedor.replaceChildren();
    if (!Array.isArray(lista)) { contenedor.appendChild(dbTexto("No disponible", "db-no-disponible")); return; }
    if (!lista.length) { dbCrearAlertaVacia(contenedor); return; }
    lista.slice(0, 5).forEach((item) => contenedor.appendChild(creador(item)));
}

function dbRenderAlertas(datos) {
    const alertas = datos.alertas || {};
    dbRenderAlertasLista(dbEl("db-alertas-stock"), alertas.stock_por_reponer, (item) => {
        const fila = document.createElement("div"); fila.className = "db-alerta-item";
        const nombre = dbTexto(item.producto || "Producto", "db-alerta-nombre");
        const detalle = dbTexto(item.stock_texto || "Stock no disponible", "db-alerta-detalle");
        fila.append(nombre, detalle);
        if (item.dias_cobertura !== null && item.dias_cobertura !== undefined) fila.appendChild(dbTexto(`Cobertura ${Number(item.dias_cobertura).toFixed(1)} días`, "db-alerta-insignia db-alerta-ambar"));
        return fila;
    });
    dbRenderAlertasLista(dbEl("db-alertas-lotes"), alertas.lotes_por_vencer, (item) => {
        const fila = document.createElement("div"); fila.className = "db-alerta-item";
        fila.append(dbTexto(`${item.producto || "Producto"} · lote ${item.lote || "—"}`, "db-alerta-nombre"), dbTexto(`${item.cantidad || "—"} · vence ${dbFechaLegible(item.vence)}`, "db-alerta-detalle"));
        const dias = Number(item.dias || 0); fila.appendChild(dbTexto(dias < 0 ? `Vencido hace ${Math.abs(dias)} días` : `Vence en ${dias} días`, `db-alerta-insignia ${dias < 0 ? "db-alerta-roja" : "db-alerta-ambar"}`));
        return fila;
    });
    dbRenderAlertasLista(dbEl("db-alertas-deudas"), alertas.deudas_vencidas, (item) => {
        const fila = document.createElement("div"); fila.className = "db-alerta-item";
        fila.append(dbTexto(item.cliente || "Cliente", "db-alerta-nombre"), dbTexto(`${item.saldo || "S/ 0.00"} · ${Number(item.dias_vencida || 0)} días vencida`, "db-alerta-detalle"));
        return fila;
    });
    dbRenderAlertasLista(dbEl("db-alertas-proveedores"), alertas.pagos_proveedores, (item) => {
        const fila = document.createElement("div"); fila.className = "db-alerta-item";
        const proveedor = dbTexto(item.proveedor || "Proveedor", "db-alerta-nombre");
        const documento = dbTexto(item.documento || "Sin documento", "db-alerta-detalle");
        const saldo = dbTexto(item.saldo || "S/ 0.00", "db-alerta-detalle");
        const dias = Number(item.dias || 0);
        const texto = item.estado === "VENCIDA" ? `Vencida hace ${Math.abs(dias)} días` : `Vence en ${dias} días`;
        fila.append(proveedor, documento, saldo, dbTexto(texto, `db-alerta-insignia ${item.estado === "VENCIDA" ? "db-alerta-roja" : "db-alerta-ambar"}`));
        return fila;
    });
}

function dbFechaLegible(fecha) {
    const partes = String(fecha || "").split("-");
    return partes.length === 3 ? `${partes[2]}/${partes[1]}/${partes[0]}` : String(fecha || "—");
}

function dbRenderRanking(datos) {
    const contenedor = dbEl("db-ranking");
    contenedor.replaceChildren();
    if (datos.comercial === null) { const aviso = document.createElement("p"); aviso.className = "db-vacio"; aviso.textContent = "No disponible"; contenedor.appendChild(aviso); return; }
    const filas = Array.isArray(datos.comercial?.ranking_vendedores) ? datos.comercial.ranking_vendedores : [];
    if (!filas.length) { const vacio = document.createElement("p"); vacio.className = "db-vacio"; vacio.textContent = "Aún no hay vendedores para mostrar."; contenedor.appendChild(vacio); return; }
    filas.forEach((vendedor) => {
        const total = Number(vendedor.total_vendido || 0);
        const fila = document.createElement("div");
        fila.className = `db-ranking-fila${total === 0 ? " db-sin-ventas" : ""}`;
        const pos = document.createElement("span"); pos.className = "db-ranking-pos"; pos.textContent = total > 0 && Number(vendedor.posicion) <= 3 ? ["🥇", "🥈", "🥉"][Number(vendedor.posicion) - 1] : `#${vendedor.posicion}`;
        const info = document.createElement("div"); info.className = "db-ranking-info";
        const nombre = document.createElement("strong"); nombre.textContent = vendedor.nombre || "Vendedor";
        const tipo = document.createElement("span"); tipo.className = "db-tipo-badge"; tipo.textContent = vendedor.tipo_vendedor === "MAYORISTA" ? "Mayorista" : "Cobertura";
        const meta = document.createElement("small");
        const pedidos = Number(vendedor.cantidad_pedidos || 0); const clientes = Number(vendedor.clientes_atendidos || 0);
        meta.textContent = total === 0 ? "Sin ventas este mes" : `${pedidos} ${pedidos === 1 ? "pedido" : "pedidos"} · ${clientes} ${clientes === 1 ? "cliente" : "clientes"}`;
        info.append(nombre, tipo, meta);
        const barra = document.createElement("div"); barra.className = "db-barra"; const relleno = document.createElement("span"); relleno.style.width = `${Math.max(0, Math.min(100, Number(vendedor.porcentaje_del_lider || 0)))}%`; if (Number(vendedor.posicion) === 1 && total > 0) relleno.classList.add("db-lider"); barra.appendChild(relleno);
        const monto = document.createElement("strong"); monto.className = "db-ranking-monto"; monto.textContent = total > 0 ? dbDinero(total) : "—";
        fila.append(pos, info, barra, monto); contenedor.appendChild(fila);
    });
}

function dbRenderProductos(datos) {
    const contenedor = dbEl("db-productos"); contenedor.replaceChildren();
    if (datos.comercial === null) { const aviso = document.createElement("p"); aviso.className = "db-vacio"; aviso.textContent = "No disponible"; contenedor.appendChild(aviso); return; }
    const productos = Array.isArray(datos.comercial?.top_productos) ? datos.comercial.top_productos : [];
    if (!productos.length) { const vacio = document.createElement("p"); vacio.className = "db-vacio"; vacio.textContent = "Aún no hay ventas en este mes."; contenedor.appendChild(vacio); return; }
    const maximo = Math.max(...productos.map((producto) => Number(producto.total_vendido || 0)), 0);
    productos.forEach((producto, indice) => {
        const total = Number(producto.total_vendido || 0); const fila = document.createElement("div"); fila.className = "db-producto-fila";
        const titulo = document.createElement("strong"); titulo.textContent = `${indice === 0 ? "🔥 " : ""}${producto.producto || "Producto"} · ${producto.presentacion || "Presentación"}`;
        const barra = document.createElement("div"); barra.className = "db-barra"; const relleno = document.createElement("span"); relleno.style.width = `${maximo ? total / maximo * 100 : 0}%`; barra.appendChild(relleno);
        const meta = document.createElement("small"); meta.textContent = `${dbDinero(total)} · ${Number(producto.unidades || 0)} uds`;
        fila.append(titulo, barra, meta); contenedor.appendChild(fila);
    });
}

function dbRenderGrafico(datos) {
    if (datos.comercial === null) { dbEl("db-dias-vacio").textContent = "No disponible"; dbEl("db-dias-vacio").classList.remove("d-none"); dbEl("db-chart-dias").classList.add("d-none"); if (dbGraficoDias) { dbGraficoDias.destroy(); dbGraficoDias = null; } return; }
    const filas = Array.isArray(datos.comercial?.por_dia) ? [...datos.comercial.por_dia].sort((a, b) => String(a.fecha).localeCompare(String(b.fecha))) : [];
    const vacio = dbEl("db-dias-vacio"); const canvas = dbEl("db-chart-dias");
    if (dbGraficoDias) { dbGraficoDias.destroy(); dbGraficoDias = null; }
    vacio.classList.toggle("d-none", filas.length > 0); canvas.classList.toggle("d-none", filas.length === 0);
    if (!filas.length || typeof Chart === "undefined") return;
    const contexto = canvas.getContext("2d");
    const gradiente = contexto.createLinearGradient(0, 0, 0, 270);
    gradiente.addColorStop(0, "#0e7c86"); gradiente.addColorStop(1, "#54bd75");
    dbGraficoDias = new Chart(canvas, {type: "bar", data: {labels: filas.map((fila) => String(fila.fecha || "").slice(8, 10)), datasets: [{data: filas.map((fila) => Number(fila.total_vendido || 0)), borderRadius: 8, backgroundColor: gradiente, hoverBackgroundColor: "#f2b705"}]}, options: {responsive: true, maintainAspectRatio: false, animation: {duration: 700}, plugins: {legend: {display: false}, tooltip: {callbacks: {label: (contexto) => dbDinero(contexto.parsed.y), title: (items) => filas[items[0].dataIndex]?.fecha || ""}}}, scales: {y: {beginAtZero: true, ticks: {callback: (valor) => dbDinero(valor)}}, x: {grid: {display: false}}}}});
}

function dbRender(datos) {
    dbEl("db-mes-nombre").textContent = dbMesTexto(datos.mes || dbMes);
    dbEl("db-chart-dias-mes").textContent = dbMesTexto(datos.mes || dbMes);
    dbEl("db-ranking-mes").textContent = dbMesTexto(datos.mes || dbMes);
    dbRenderKpis(datos); dbRenderOperacion(datos); dbRenderMedidor(datos); dbRenderRanking(datos); dbRenderProductos(datos); dbRenderGrafico(datos); dbRenderAlertas(datos);
}

async function dbCargar(mes) {
    dbLimpiarError();
    dbEl("db-cargando").classList.remove("d-none");
    dbEl("db-mes-anterior").disabled = true; dbEl("db-mes-siguiente").disabled = true;
    try {
        const respuesta = await fetchConToken(`/api/dashboard/resumen?mes=${encodeURIComponent(mes)}`);
        if (!respuesta.ok) { let mensaje = "No fue posible cargar el dashboard."; try { const datos = await respuesta.json(); mensaje = datos.mensaje || mensaje; } catch (error) { /* respuesta no JSON */ } throw new Error(mensaje); }
        const datos = await respuesta.json(); dbMes = datos.mes || mes; dbRender(datos);
    } catch (error) { dbMostrarError(error.message || "No fue posible cargar el dashboard."); }
    finally { dbEl("db-cargando").classList.add("d-none"); dbEl("db-mes-anterior").disabled = false; dbEl("db-mes-siguiente").disabled = dbMes === dbMesMaximo; }
}

document.addEventListener("DOMContentLoaded", () => {
    const hoy = dbPartesHoy(); dbMesMaximo = `${hoy.ano}-${String(hoy.mes).padStart(2, "0")}`; dbMes = dbMesMaximo;
    dbEl("db-fecha-hoy").textContent = `Hoy · ${dbFechaHoyTexto()}`;
    dbEl("db-mes-anterior").addEventListener("click", () => { dbMes = dbMesMover(dbMes, -1); dbCargar(dbMes); });
    dbEl("db-mes-siguiente").addEventListener("click", () => { const siguiente = dbMesMover(dbMes, 1); if (siguiente <= dbMesMaximo) { dbMes = siguiente; dbCargar(dbMes); } });
    dbEl("db-reintentar").addEventListener("click", () => dbCargar(dbMes));
    dbCargar(dbMes);
});
