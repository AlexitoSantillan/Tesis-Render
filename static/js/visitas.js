"use strict";

const DIAS_VISITAS = ["LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES", "SABADO", "DOMINGO"];
let vendedoresVisitas = [];
let cumplimientoVisitas = [];
let paginaHistorialVisitas = 1;
let totalHistorialVisitas = 0;
let mapaDetalleVisitas = null;
let modalDetalleVisitas;
let modalParametrosVisitas;
let vendedorDetalleActual = null;

function nodo(id) { return document.getElementById(id); }

function crearNodo(tipo, texto = "", clase = "") {
    const elemento = document.createElement(tipo);
    if (clase) elemento.className = clase;
    if (texto !== null && texto !== undefined) elemento.textContent = texto;
    return elemento;
}

function soles(valor) { return `S/ ${Number(valor || 0).toFixed(2)}`; }

function fechaLimaHoy() {
    return new Intl.DateTimeFormat("en-CA", {timeZone: "America/Lima"}).format(new Date());
}

function mensajeRespuesta(respuesta, predeterminado) {
    return respuesta.json().then((datos) => datos.mensaje || predeterminado).catch(() => predeterminado);
}

function mostrarError(texto) { const n = nodo("visitas-error"); n.textContent = texto; n.classList.remove("d-none"); }
function ocultarError() { nodo("visitas-error").classList.add("d-none"); }
function mostrarExito(texto) { const n = nodo("visitas-exito"); n.textContent = texto; n.classList.remove("d-none"); setTimeout(() => n.classList.add("d-none"), 4000); }

function minutosTexto(segundos) {
    if (segundos === null || segundos === undefined) return "Sin evidencia";
    const total = Math.max(0, Number(segundos));
    const minutos = Math.floor(total / 60);
    const resto = total % 60;
    return `${minutos} min ${resto} s`;
}

function insignia(texto, clase) { return crearNodo("span", texto, `badge ${clase || "text-bg-secondary"}`); }

async function cargarVendedores() {
    const respuesta = await fetchConToken("/api/vendedores?estado=activo");
    if (!respuesta.ok) throw new Error(await mensajeRespuesta(respuesta, "No se pudieron cargar los vendedores."));
    vendedoresVisitas = await respuesta.json();
    ["visitas-vendedor", "historial-vendedor"].forEach((id) => {
        const select = nodo(id);
        const valor = select.value;
        select.replaceChildren();
        const todos = crearNodo("option", id === "historial-vendedor" ? "Todos" : "Todos los vendedores");
        todos.value = "";
        select.appendChild(todos);
        vendedoresVisitas.forEach((vendedor) => {
            const opcion = crearNodo("option", vendedor.nombre || vendedor.usuario || `Vendedor ${vendedor.id}`);
            opcion.value = vendedor.id;
            select.appendChild(opcion);
        });
        select.value = valor;
    });
}

function actualizarTarjetas() {
    const total = cumplimientoVisitas.reduce((s, f) => s + Number(f.tocaban || 0), 0);
    const visitados = cumplimientoVisitas.reduce((s, f) => s + Number(f.visitados || 0), 0);
    const pedidos = cumplimientoVisitas.reduce((s, f) => s + Number(f.pedidos || 0), 0);
    const sinCompra = cumplimientoVisitas.reduce((s, f) => s + Number(f.sin_compra || 0), 0);
    const verificadas = cumplimientoVisitas.reduce((s, f) => s + Number(f.verificadas || 0), 0);
    const sinEvidencia = cumplimientoVisitas.reduce((s, f) => s + Number(f.sin_evidencia || 0), 0);
    const fuera = cumplimientoVisitas.reduce((s, f) => s + Number(f.fuera_de_ruta || 0), 0);
    const distancia = cumplimientoVisitas.reduce((s, f) => s + Number(f.pedidos_a_distancia || 0), 0);
    const tiempo = cumplimientoVisitas.reduce((s, f) => s + Number(f.tiempo_total_clientes_segundos || 0), 0);
    nodo("visitas-total-tocaban").textContent = total;
    nodo("visitas-total-visitados").textContent = visitados;
    nodo("visitas-total-cobertura").textContent = total ? `${((visitados / total) * 100).toFixed(1)}%` : "0.0%";
    nodo("visitas-total-pedidos").textContent = pedidos;
    nodo("visitas-total-efectividad").textContent = visitados ? `${((pedidos / visitados) * 100).toFixed(1)}%` : "0.0%";
    nodo("visitas-total-sin-compra").textContent = sinCompra;
    nodo("visitas-total-verificadas").textContent = verificadas;
    nodo("visitas-total-sin-evidencia").textContent = sinEvidencia;
    nodo("visitas-total-fuera-ruta").textContent = fuera;
    nodo("visitas-total-distancia").textContent = distancia;
    nodo("visitas-total-tiempo").textContent = minutosTexto(tiempo);
}

function renderizarCumplimiento() {
    const cuerpo = nodo("visitas-cumplimiento-cuerpo"); cuerpo.replaceChildren();
    cumplimientoVisitas.forEach((fila) => {
        const tr = document.createElement("tr"); tr.tabIndex = 0; tr.dataset.vendedorId = fila.vendedor_id;
        tr.appendChild(crearNodo("td", fila.vendedor || "—", "fw-semibold"));
        [fila.tocaban, fila.visitados, `${(Number(fila.cobertura || 0) * 100).toFixed(1)}%`, fila.pedidos, `${(Number(fila.efectividad || 0) * 100).toFixed(1)}%`, fila.sin_compra, fila.verificadas, fila.sin_evidencia, fila.fuera_de_ruta, fila.pedidos_a_distancia, minutosTexto(fila.tiempo_total_clientes_segundos)].forEach((valor) => tr.appendChild(crearNodo("td", valor)));
        const actividad = crearNodo("td", `${fila.primera_hora || "—"} - ${fila.ultima_hora || "—"}`, "small"); tr.appendChild(actividad);
        const motivos = crearNodo("details", "", "motivos-visita"); motivos.appendChild(crearNodo("summary", "Motivos"));
        Object.entries(fila.motivos_sin_compra || {}).forEach(([motivo, cantidad]) => motivos.appendChild(crearNodo("div", `${motivo}: ${cantidad}`, "small")));
        tr.lastChild.appendChild(motivos);
        tr.addEventListener("click", () => abrirDetalleVendedor(fila));
        tr.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); abrirDetalleVendedor(fila); } });
        cuerpo.appendChild(tr);
    });
    nodo("visitas-vacio").classList.toggle("d-none", cumplimientoVisitas.length > 0);
}

async function cargarCumplimiento() {
    nodo("visitas-cargando").classList.remove("d-none");
    ocultarError();
    try {
        const params = new URLSearchParams({fecha: nodo("visitas-fecha").value});
        if (nodo("visitas-vendedor").value) params.set("vendedor_id", nodo("visitas-vendedor").value);
        const respuesta = await fetchConToken(`/api/visitas/cumplimiento?${params}`);
        if (!respuesta.ok) throw new Error(await mensajeRespuesta(respuesta, "No se pudo cargar el cumplimiento."));
        cumplimientoVisitas = await respuesta.json();
        actualizarTarjetas(); renderizarCumplimiento();
    } catch (error) { cumplimientoVisitas = []; actualizarTarjetas(); renderizarCumplimiento(); mostrarError(error.message || "No se pudo cargar el cumplimiento."); }
    finally { nodo("visitas-cargando").classList.add("d-none"); }
}

function mostrarMapaDetalle() {
    if (!mapaDetalleVisitas) {
        mapaDetalleVisitas = L.map("mapa-detalle-visitas").setView([-12.0464, -77.0428], 11);
        L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {maxZoom: 19, attribution: "&copy; OpenStreetMap"}).addTo(mapaDetalleVisitas);
    }
    mapaDetalleVisitas.eachLayer((capa) => { if (!(capa instanceof L.TileLayer)) mapaDetalleVisitas.removeLayer(capa); });
}

async function abrirDetalleVendedor(fila) {
    vendedorDetalleActual = fila;
    nodo("titulo-detalle-visita-vendedor").textContent = `${fila.vendedor || "Vendedor"} · ${nodo("visitas-fecha").value}`;
    nodo("detalle-vendedor-lista").replaceChildren();
    nodo("detalle-vendedor-aviso").classList.toggle("d-none", Number(fila.sin_evidencia || 0) === 0);
    modalDetalleVisitas.show();
    const params = new URLSearchParams({fecha: nodo("visitas-fecha").value, vendedor_id: fila.vendedor_id});
    try {
        const respuesta = await fetchConToken(`/api/visitas/estado-clientes?${params}`);
        if (!respuesta.ok) throw new Error(await mensajeRespuesta(respuesta, "No se pudo cargar el detalle del vendedor."));
        const clientes = await respuesta.json();
        const lista = nodo("detalle-vendedor-lista");
        const puntos = [];
        clientes.forEach((cliente) => {
            const tarjeta = crearNodo("article", "", "col-md-6");
            const cuerpo = crearNodo("div", "", "border rounded p-2 h-100 bg-light");
            cuerpo.appendChild(crearNodo("strong", cliente.nombre_negocio || "Cliente"));
            cuerpo.appendChild(crearNodo("div", `${cliente.estado || "PENDIENTE"} · ${minutosTexto(cliente.permanencia_segundos)}`, "small mt-1"));
            const clase = cliente.verificacion_gps === "VERIFICADA" ? "text-bg-success" : cliente.verificacion_gps === "SIN_EVIDENCIA" ? "text-bg-warning" : "text-bg-secondary";
            cuerpo.appendChild(insignia(cliente.verificacion_gps || "Pendiente", clase));
            if (cliente.verificacion_gps === "SIN_EVIDENCIA") cuerpo.appendChild(crearNodo("div", "No hay suficientes ubicaciones registradas; puede deberse a batería, falta de señal o permisos. No significa por sí solo que no haya visitado.", "small text-muted mt-1"));
            tarjeta.appendChild(cuerpo); lista.appendChild(tarjeta);
            if (cliente.latitud != null && cliente.longitud != null) puntos.push({cliente, coordenadas: [cliente.latitud, cliente.longitud]});
        });
        mostrarMapaDetalle();
        const latlngs = puntos.map((p) => p.coordenadas);
        puntos.forEach((punto) => {
            const color = punto.cliente.estado === "VISITADO" ? "#198754" : punto.cliente.estado === "FUERA_DE_RUTA" ? "#6c757d" : "#b42318";
            const marcador = L.circleMarker(punto.coordenadas, {radius: 7, color, fillColor: color, fillOpacity: .85}).addTo(mapaDetalleVisitas);
            marcador.bindTooltip(punto.cliente.nombre_negocio || "Cliente");
        });
        if (latlngs.length) mapaDetalleVisitas.fitBounds(latlngs, {padding: [20, 20]});
    } catch (error) { mostrarError(error.message || "No se pudo cargar el detalle del vendedor."); }
}

function construirPaginacion(total, pagina, limite, contenedorId, cargar) {
    const contenedor = nodo(contenedorId); contenedor.replaceChildren();
    const paginas = Math.ceil(total / limite);
    if (paginas <= 1) return;
    for (let numero = 1; numero <= paginas; numero += 1) {
        const li = document.createElement("li"); li.className = `page-item${numero === pagina ? " active" : ""}`;
        const boton = crearNodo("button", String(numero), "page-link"); boton.type = "button"; boton.addEventListener("click", () => cargar(numero)); li.appendChild(boton); contenedor.appendChild(li);
    }
}

async function cargarHistorial(pagina = 1) {
    nodo("historial-cargando").classList.remove("d-none");
    try {
        const params = new URLSearchParams({pagina, limite: 20});
        const valores = [["vendedor_id", "historial-vendedor"], ["cliente_id", "historial-cliente"], ["desde", "historial-desde"], ["hasta", "historial-hasta"], ["resultado", "historial-resultado"], ["verificacion_gps", "historial-verificacion"], ["fuera_de_ruta", "historial-fuera"]];
        valores.forEach(([param, id]) => { if (nodo(id).value) params.set(param, nodo(id).value); });
        const respuesta = await fetchConToken(`/api/visitas?${params}`);
        if (!respuesta.ok) throw new Error(await mensajeRespuesta(respuesta, "No se pudo cargar el historial."));
        const datos = await respuesta.json();
        totalHistorialVisitas = Number(respuesta.headers.get("X-Total-Resultados") || datos.visitas.length);
        paginaHistorialVisitas = pagina;
        const cuerpo = nodo("historial-visitas-cuerpo"); cuerpo.replaceChildren();
        (datos.visitas || []).forEach((visita) => { const tr = document.createElement("tr"); tr.append(crearNodo("td", visita.fecha || "—"), crearNodo("td", visita.cliente || `Cliente ${visita.cliente_id}`), crearNodo("td", visita.vendedor || "—"), crearNodo("td", visita.resultado || "—"), crearNodo("td", visita.verificacion_gps || "—"), crearNodo("td", minutosTexto(visita.permanencia_segundos)), crearNodo("td", visita.fuera_de_ruta ? "Fuera de ruta" : "En ruta"), crearNodo("td", visita.pedido_id ? `#${visita.pedido_id}` : "—")); cuerpo.appendChild(tr); });
        nodo("historial-vacio").classList.toggle("d-none", Boolean(datos.visitas && datos.visitas.length));
        nodo("historial-paginacion-info").textContent = totalHistorialVisitas ? `Mostrando ${(pagina - 1) * 20 + 1}-${Math.min(pagina * 20, totalHistorialVisitas)} de ${totalHistorialVisitas}` : "";
        construirPaginacion(totalHistorialVisitas, pagina, 20, "historial-paginacion", cargarHistorial);
    } catch (error) { mostrarError(error.message || "No se pudo cargar el historial."); }
    finally { nodo("historial-cargando").classList.add("d-none"); }
}

function crearCamposDias(diasActivos) {
    const contenedor = nodo("param-dias"); contenedor.replaceChildren();
    DIAS_VISITAS.forEach((dia) => { const label = crearNodo("label", "", "form-check form-check-inline"); const input = document.createElement("input"); input.type = "checkbox"; input.className = "form-check-input"; input.value = dia; input.checked = (diasActivos || []).includes(dia); const texto = crearNodo("span", dia.charAt(0) + dia.slice(1).toLowerCase(), "form-check-label"); label.append(input, texto); contenedor.appendChild(label); });
}

async function abrirParametros() {
    const respuesta = await fetchConToken("/api/monitoreo/parametros");
    if (!respuesta.ok) { mostrarError(await mensajeRespuesta(respuesta, "No se pudieron cargar los parámetros.")); return; }
    const p = await respuesta.json();
    [["param-radio-pedido", p.radio_pedido_m], ["param-radio-permanencia", p.radio_permanencia_m], ["param-minutos", p.minutos_permanencia], ["param-precision", p.precision_max_m], ["param-retencion", p.retencion_dias], ["param-hora-inicio", p.hora_inicio], ["param-hora-fin", p.hora_fin], ["param-gap", p.gap_max_segundos]].forEach(([id, valor]) => { nodo(id).value = valor; });
    crearCamposDias(p.dias_activos); nodo("parametros-visitas-error").classList.add("d-none"); modalParametrosVisitas.show();
}

async function guardarParametros(evento) {
    evento.preventDefault();
    const dias = Array.from(nodo("param-dias").querySelectorAll("input:checked")).map((input) => input.value);
    const datos = {radio_pedido_m: Number(nodo("param-radio-pedido").value), radio_permanencia_m: Number(nodo("param-radio-permanencia").value), minutos_permanencia: Number(nodo("param-minutos").value), precision_max_m: Number(nodo("param-precision").value), retencion_dias: Number(nodo("param-retencion").value), hora_inicio: nodo("param-hora-inicio").value, hora_fin: nodo("param-hora-fin").value, gap_max_segundos: Number(nodo("param-gap").value), dias_activos: dias};
    const errorLocal = (!datos.dias_activos.length || Object.values(datos).some((valor) => typeof valor === "number" && (!Number.isFinite(valor) || valor <= 0)) || !datos.hora_inicio || !datos.hora_fin || datos.hora_inicio >= datos.hora_fin) ? "Revisa los rangos, las horas y selecciona al menos un día activo." : null;
    if (errorLocal) { const n = nodo("parametros-visitas-error"); n.textContent = errorLocal; n.classList.remove("d-none"); return; }
    const boton = nodo("btn-guardar-parametros"); boton.disabled = true;
    try { const respuesta = await fetchConToken("/api/monitoreo/parametros", {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify(datos)}); if (!respuesta.ok) throw new Error(await mensajeRespuesta(respuesta, "No se pudieron guardar los parámetros.")); modalParametrosVisitas.hide(); mostrarExito("Parámetros actualizados."); await cargarCumplimiento(); }
    catch (error) { const n = nodo("parametros-visitas-error"); n.textContent = error.message || "No se pudieron guardar los parámetros."; n.classList.remove("d-none"); }
    finally { boton.disabled = false; }
}

document.addEventListener("DOMContentLoaded", async () => {
    modalDetalleVisitas = new bootstrap.Modal(nodo("modal-detalle-visita-vendedor"));
    modalParametrosVisitas = new bootstrap.Modal(nodo("modal-parametros-visitas"));
    nodo("visitas-fecha").value = fechaLimaHoy(); nodo("historial-desde").value = fechaLimaHoy(); nodo("historial-hasta").value = fechaLimaHoy();
    nodo("btn-visitas-recargar").addEventListener("click", cargarCumplimiento); nodo("visitas-fecha").addEventListener("change", cargarCumplimiento); nodo("visitas-vendedor").addEventListener("change", cargarCumplimiento); nodo("btn-historial-aplicar").addEventListener("click", () => cargarHistorial(1)); nodo("tab-visitas-cumplimiento").addEventListener("click", () => { nodo("panel-visitas-cumplimiento").classList.remove("d-none"); nodo("panel-visitas-historial").classList.add("d-none"); }); nodo("tab-visitas-historial").addEventListener("click", () => { nodo("panel-visitas-cumplimiento").classList.add("d-none"); nodo("panel-visitas-historial").classList.remove("d-none"); cargarHistorial(1); }); nodo("btn-parametros-visitas").addEventListener("click", abrirParametros); nodo("form-parametros-visitas").addEventListener("submit", guardarParametros);
    try { await cargarVendedores(); await cargarCumplimiento(); } catch (error) { mostrarError(error.message || "No se pudo cargar la pantalla de visitas."); }
});
