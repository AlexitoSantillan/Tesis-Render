"use strict";

let reportesPagina = 1;
let reportesTotal = 0;
let reportesSeccion = new URLSearchParams(window.location.search).get("seccion") || "ventas";
let lotesDias = 30;
const $r = (id) => document.getElementById(id);
const dineroReporte = (valor) => new Intl.NumberFormat("es-PE", {style: "currency", currency: "PEN"}).format(Number(valor || 0));
const fechaReporte = (valor) => valor ? new Date(valor).toLocaleDateString("es-PE", {timeZone: "America/Lima"}) : "—";

async function mensajeReporte(respuesta, defecto) { try { const datos = await respuesta.json(); return datos.mensaje || defecto; } catch (error) { return defecto; } }
function mostrarErrorReporte(mensaje) { const nodo = $r("reportes-error"); nodo.textContent = mensaje; nodo.classList.remove("d-none"); }
function limpiarErrorReporte() { $r("reportes-error").textContent = ""; $r("reportes-error").classList.add("d-none"); }
function parametrosReporte(incluirOrigen = false) { const parametros = new URLSearchParams({limite: "20", pagina: String(reportesPagina)}); [["desde", "reportes-desde"], ["hasta", "reportes-hasta"], ["vendedor_id", "reportes-vendedor"]].forEach(([clave, id]) => { if ($r(id).value) parametros.set(clave, $r(id).value); }); if (incluirOrigen && $r("reportes-origen").value) parametros.set("origen", $r("reportes-origen").value); return parametros; }
function parametrosVisitas() { const parametros = parametrosReporte(); const tipo = $r("visitas-tipo").value; if (tipo) parametros.set("tipo", tipo); return parametros; }
function parametrosClientes() { const parametros = parametrosReporte(); parametros.set("agrupar", $r("clientes-agrupar").value); parametros.set("estado", $r("clientes-estado").value); return parametros; }
function fechaClienteReporte(valor) { if (!valor) return "—"; const texto = String(valor); const coincidencia = texto.match(/^(\d{4})-(\d{2})-(\d{2})/); return coincidencia ? `${coincidencia[3]}/${coincidencia[2]}/${coincidencia[1]}` : fechaReporte(valor); }
function limpiarFilas(nodo) { nodo.replaceChildren(); }
function insignia(texto, clase) { const nodo = document.createElement("span"); nodo.className = `badge ${clase}`; nodo.textContent = texto || "—"; return nodo; }
function estadoClaseReporte(estado) { return {AGOTADO: "text-bg-danger", VENCIDO: "text-bg-danger", BAJO_MINIMO: "text-bg-warning", REPONER: "text-bg-warning", POR_VENCER: "text-bg-warning", OK: "text-bg-success", VIGENTE: "text-bg-success"}[estado] || "text-bg-secondary"; }

async function cargarVendedoresReportes() {
    try {
        const respuesta = await fetchConToken("/api/vendedores?estado=activo");
        if (!respuesta.ok) throw new Error(await mensajeReporte(respuesta, "No se pudieron cargar los vendedores."));
        const datos = await respuesta.json(); const vendedores = Array.isArray(datos) ? datos : (datos.vendedores || datos.items || []); const selector = $r("reportes-vendedor"); const actual = selector.value;
        selector.replaceChildren(new Option("Todos", "")); vendedores.forEach((vendedor) => selector.appendChild(new Option(vendedor.nombre, String(vendedor.id)))); selector.value = actual;
    } catch (error) { const aviso = $r("reportes-aviso"); aviso.textContent = "No se pudo cargar el filtro de vendedores; puedes consultar el reporte sin ese filtro."; aviso.classList.remove("d-none"); }
}
function pintarResumenReporte(resumen) { $r("reporte-venta-total").textContent = dineroReporte(resumen.venta_total); $r("reporte-cantidad-pedidos").textContent = String(resumen.cantidad_pedidos || 0); $r("reporte-ticket-promedio").textContent = dineroReporte(resumen.ticket_promedio); $r("reporte-total-contado").textContent = dineroReporte(resumen.total_contado); $r("reporte-total-credito").textContent = dineroReporte(resumen.total_credito); }
function pintarVentas(items) {
    const cuerpo = $r("reporte-ventas-cuerpo"); limpiarFilas(cuerpo); items.forEach((item) => { const fila = document.createElement("tr"); [item.pedido_id, fechaReporte(item.fecha), item.cliente, item.vendedor].forEach((valor) => { const celda = document.createElement("td"); celda.textContent = valor == null ? "—" : String(valor); fila.appendChild(celda); }); const estado = document.createElement("td"); estado.appendChild(insignia(item.estado, item.estado === "ENTREGADO" ? "text-bg-success" : "text-bg-info")); fila.appendChild(estado); const origen = document.createElement("td"); origen.appendChild(insignia(item.origen === "OCR" ? "OCR" : "Manual", item.origen === "OCR" ? "text-bg-warning" : "text-bg-secondary")); fila.appendChild(origen); const condicion = document.createElement("td"); condicion.appendChild(insignia(item.condicion_pago === "CREDITO" ? "CRÉDITO" : "CONTADO", item.condicion_pago === "CREDITO" ? "text-bg-warning" : "text-bg-success")); fila.appendChild(condicion); const precio = document.createElement("td"); precio.textContent = item.tipo_precio === "MAYOR" ? "Mayor" : "Menor"; fila.appendChild(precio); const total = document.createElement("td"); total.textContent = dineroReporte(item.total); fila.appendChild(total); cuerpo.appendChild(fila); }); $r("reporte-ventas-vacio").classList.toggle("d-none", items.length > 0);
}
function pintarVendedores(items) { const cuerpo = $r("reporte-vendedores-cuerpo"); limpiarFilas(cuerpo); items.forEach((item) => { const fila = document.createElement("tr"); [item.vendedor, item.pedidos, item.clientes_atendidos].forEach((valor) => { const celda = document.createElement("td"); celda.textContent = String(valor ?? "—"); fila.appendChild(celda); }); [item.total_vendido, item.promedio_por_pedido, item.total_contado, item.total_credito].forEach((valor) => { const celda = document.createElement("td"); celda.textContent = dineroReporte(valor); fila.appendChild(celda); }); cuerpo.appendChild(fila); }); $r("reporte-vendedores-vacio").classList.toggle("d-none", items.length > 0); }
function pintarPaginacionReporte() { const lista = $r("reporte-ventas-paginacion"); lista.replaceChildren(); const paginas = Math.max(1, Math.ceil(reportesTotal / 20)); [reportesPagina - 1, reportesPagina, reportesPagina + 1].filter((numero) => numero >= 1 && numero <= paginas).forEach((numero) => { const item = document.createElement("li"); item.className = `page-item ${numero === reportesPagina ? "active" : ""}`; const boton = document.createElement("button"); boton.type = "button"; boton.className = "page-link"; boton.dataset.pagina = String(numero); boton.textContent = String(numero); item.appendChild(boton); lista.appendChild(item); }); const inicio = reportesTotal ? ((reportesPagina - 1) * 20) + 1 : 0; const fin = Math.min(reportesPagina * 20, reportesTotal); $r("reporte-ventas-mostrando").textContent = reportesTotal ? `Mostrando ${inicio}-${fin} de ${reportesTotal}` : "0 resultados"; }
function pintarProductos(items) { const cuerpo = $r("reporte-productos-cuerpo"); limpiarFilas(cuerpo); items.forEach((item) => { const fila = document.createElement("tr"); [item.producto, item.presentacion, item.cantidad_vendida, item.unidades_base].forEach((valor) => { const celda = document.createElement("td"); celda.textContent = String(valor ?? "—"); fila.appendChild(celda); }); [item.total_vendido, item.cantidad_bonificada, item.total_menor, item.total_mayor].forEach((valor, indice) => { const celda = document.createElement("td"); celda.textContent = indice === 0 || indice > 1 ? dineroReporte(valor) : String(valor ?? 0); fila.appendChild(celda); }); cuerpo.appendChild(fila); }); $r("reporte-productos-vacio").classList.toggle("d-none", items.length > 0); }
function pintarPaginacionProductos(total) { const lista = $r("reporte-productos-paginacion"); lista.replaceChildren(); const paginas = Math.max(1, Math.ceil(total / 20)); [reportesPagina - 1, reportesPagina, reportesPagina + 1].filter((numero) => numero >= 1 && numero <= paginas).forEach((numero) => { const item = document.createElement("li"); item.className = `page-item ${numero === reportesPagina ? "active" : ""}`; const boton = document.createElement("button"); boton.type = "button"; boton.className = "page-link"; boton.dataset.paginaProducto = String(numero); boton.textContent = String(numero); item.appendChild(boton); lista.appendChild(item); }); const inicio = total ? ((reportesPagina - 1) * 20) + 1 : 0; const fin = Math.min(reportesPagina * 20, total); $r("reporte-productos-mostrando").textContent = total ? `Mostrando ${inicio}-${fin} de ${total}` : "0 resultados"; }
function pintarResumenProducto(resumen) { $r("reporte-producto-total").textContent = dineroReporte(resumen.total_vendido); $r("reporte-productos-distintos").textContent = String(resumen.productos_distintos || 0); const top = resumen.producto_mas_vendido; $r("reporte-producto-top").textContent = top ? `${top.producto} (${top.unidades_base} u. base)` : "—"; }
function pintarStock(datos) { const cuerpo = $r("stock-cuerpo"); limpiarFilas(cuerpo); (datos.items || []).forEach((item) => { const fila = document.createElement("tr"); [item.nombre, item.categoria || "—", item.stock_comercial ? item.stock_comercial.texto : "—", item.stock_minimo, item.ventas_ultimos_30_dias, item.dias_cobertura == null ? "Sin ventas" : `${Number(item.dias_cobertura).toFixed(2)} días`].forEach((valor) => { const celda = document.createElement("td"); celda.textContent = String(valor); fila.appendChild(celda); }); const estado = document.createElement("td"); estado.appendChild(insignia(item.estado, estadoClaseReporte(item.estado))); fila.insertBefore(estado, fila.children[4]); const venc = document.createElement("td"); venc.textContent = item.lote_proximo_vencimiento ? `${item.lote_proximo_vencimiento.codigo_lote} · ${fechaReporte(item.lote_proximo_vencimiento.fecha_vencimiento)}` : "—"; fila.appendChild(venc); cuerpo.appendChild(fila); }); $r("stock-vacio").classList.toggle("d-none", (datos.items || []).length > 0); const resumen = datos.resumen || {}; $r("stock-resumen-productos").textContent = String(resumen.productos || 0); $r("stock-resumen-agotados").textContent = String(resumen.agotados || 0); $r("stock-resumen-bajo").textContent = String(resumen.bajo_minimo || 0); $r("stock-resumen-reponer").textContent = String(resumen.a_reponer || 0); }
function pintarLotes(datos) { const cuerpo = $r("lotes-cuerpo"); limpiarFilas(cuerpo); (datos.items || []).forEach((item) => { const fila = document.createElement("tr"); [item.producto, item.codigo_lote, fechaReporte(item.fecha_vencimiento), item.dias_para_vencer, item.cantidad ? item.cantidad.texto : "—"].forEach((valor) => { const celda = document.createElement("td"); celda.textContent = String(valor); fila.appendChild(celda); }); const estado = document.createElement("td"); estado.appendChild(insignia(item.estado, estadoClaseReporte(item.estado))); fila.appendChild(estado); cuerpo.appendChild(fila); }); $r("lotes-vacio").classList.toggle("d-none", (datos.items || []).length > 0); }
function pintarResumenCobranza(deudas, cobros) { const d = deudas.resumen || {}; const c = cobros.resumen || {}; $r("cobranza-resumen-deuda").textContent = dineroReporte(d.deuda_total); $r("cobranza-resumen-vencida").textContent = dineroReporte(d.deuda_vencida); $r("cobranza-resumen-clientes").textContent = String(d.clientes_con_deuda || 0); $r("cobranza-resumen-verificar").textContent = dineroReporte(c.por_verificar); }
function pintarDeudas(items) { const cuerpo = $r("cobranza-deudas-cuerpo"); limpiarFilas(cuerpo); (items || []).forEach((item) => { const fila = document.createElement("tr"); [item.cliente?.nombre_negocio, item.vendedor?.nombre, dineroReporte(item.deuda_total), dineroReporte(item.deuda_vencida), item.dias_atraso_maximo ? `${item.dias_atraso_maximo} días` : "—", fechaReporte(item.ultima_cobranza), item.pagos_por_verificar].forEach((valor) => { const celda = document.createElement("td"); celda.textContent = String(valor ?? "—"); fila.appendChild(celda); }); const estado = document.createElement("td"); estado.appendChild(insignia(item.deuda_vencida > 0 ? "VENCIDA" : "VIGENTE", item.deuda_vencida > 0 ? "text-bg-danger" : "text-bg-success")); fila.insertBefore(estado, fila.children[2]); cuerpo.appendChild(fila); }); $r("cobranza-deudas-vacio").classList.toggle("d-none", (items || []).length > 0); }
function pintarCobros(items) { const cuerpo = $r("cobranza-cobros-cuerpo"); limpiarFilas(cuerpo); (items || []).forEach((item) => { const fila = document.createElement("tr"); [fechaReporte(item.fecha), item.cliente?.nombre_negocio, item.vendedor?.nombre, item.pedido_id, dineroReporte(item.monto), item.metodo, item.contexto].forEach((valor) => { const celda = document.createElement("td"); celda.textContent = String(valor ?? "—"); fila.appendChild(celda); }); const celda = document.createElement("td"); const estado = item.estado_verificacion; celda.appendChild(insignia(estado === "OBSERVADO" ? "OBSERVADO" : (estado === "PENDIENTE" ? "POR VERIFICAR" : estado), estado === "OBSERVADO" ? "text-bg-warning" : (estado === "PENDIENTE" ? "text-bg-warning" : "text-bg-success"))); fila.appendChild(celda); cuerpo.appendChild(fila); }); $r("cobranza-cobros-vacio").classList.toggle("d-none", (items || []).length > 0); }
function pintarResumenEntregas(datos) { const r = datos.resumen || {}; $r("entregas-resumen-total").textContent = String(r.entregas || 0); $r("entregas-resumen-entregadas").textContent = String(r.entregadas || 0); $r("entregas-resumen-no").textContent = String(r.no_entregadas || 0); $r("entregas-resumen-devoluciones").textContent = String(r.devoluciones_por_recibir || 0); }
function pintarEntregasRepartidor(items) { const cuerpo = $r("entregas-repartidor-cuerpo"); limpiarFilas(cuerpo); (items || []).forEach((item) => { const fila = document.createElement("tr"); const tasa = item.tasa_entregas_exitosas == null ? "—" : `${Number(item.tasa_entregas_exitosas).toFixed(2)}%`; [item.repartidor?.nombre, item.entregas_asignadas, item.entregadas, item.no_entregadas, item.pendientes, tasa, dineroReporte(item.total_entregado), dineroReporte(item.cobrado_contado), dineroReporte(item.credito_generado)].forEach((valor) => { const celda = document.createElement("td"); celda.textContent = String(valor ?? "—"); fila.appendChild(celda); }); cuerpo.appendChild(fila); }); $r("entregas-repartidor-vacio").classList.toggle("d-none", (items || []).length > 0); }
function pintarEntregasDetalle(items) { const cuerpo = $r("entregas-detalle-cuerpo"); limpiarFilas(cuerpo); (items || []).forEach((item) => { const fila = document.createElement("tr"); [fechaReporte(item.fecha), item.pedido_id, item.cliente?.nombre_negocio, item.vendedor?.nombre, item.repartidor?.nombre, item.recibio].forEach((valor) => { const celda = document.createElement("td"); celda.textContent = String(valor ?? "—"); fila.appendChild(celda); }); const estado = document.createElement("td"); estado.appendChild(insignia(item.estado, item.estado === "ENTREGADO" ? "text-bg-success" : (item.estado === "NO_ENTREGADO" ? "text-bg-danger" : "text-bg-info"))); fila.appendChild(estado); [dineroReporte(item.total_pedido), dineroReporte(item.total_entregado)].forEach((valor) => { const celda = document.createElement("td"); celda.textContent = valor; fila.appendChild(celda); }); const rechazo = document.createElement("td"); (item.cantidad_rechazada || []).forEach((parte, indice) => { if (indice) rechazo.appendChild(document.createTextNode(" · ")); rechazo.appendChild(document.createTextNode(`${parte.producto}: ${parte.cantidad.texto}`)); }); rechazo.textContent = rechazo.textContent || "—"; fila.appendChild(rechazo); const devolucion = document.createElement("td"); devolucion.appendChild(insignia(item.devolucion || "—", item.devolucion === "POR_RECIBIR" ? "text-bg-warning" : "text-bg-success")); fila.appendChild(devolucion); cuerpo.appendChild(fila); }); $r("entregas-detalle-vacio").classList.toggle("d-none", (items || []).length > 0); }
function pintarResumenVisitas(resumen) { const r = resumen || {}; $r("visitas-resumen-total").textContent = String(r.total_visitas || 0); $r("visitas-resumen-con-pedido").textContent = String(r.con_pedido || 0); $r("visitas-resumen-sin-pedido").textContent = String(r.sin_pedido || 0); $r("visitas-resumen-permanencia").textContent = r.permanencia_promedio_segundos == null ? "—" : `${Number(r.permanencia_promedio_segundos).toFixed(2)} s`; }
function pintarVisitas(items) { const cuerpo = $r("visitas-cuerpo"); limpiarFilas(cuerpo); (items || []).forEach((item) => { const fila = document.createElement("tr"); const valores = [fechaReporte(item.fecha_hora), item.vendedor?.nombre, item.cliente?.nombre_negocio, item.tipo, item.permanencia_segundos == null ? "—" : `${item.permanencia_segundos} s`, item.termino_en_pedido ? "Sí" : "No"]; valores.forEach((valor) => { const celda = document.createElement("td"); celda.textContent = String(valor ?? "—"); fila.appendChild(celda); }); const tipo = fila.children[3]; tipo.replaceChildren(insignia(item.tipo || "—", item.tipo === "PEDIDO" ? "text-bg-info" : (item.tipo === "PERMANENCIA" ? "text-bg-success" : "text-bg-secondary"))); cuerpo.appendChild(fila); }); $r("visitas-vacio").classList.toggle("d-none", (items || []).length > 0); }
function pintarResumenClientes(resumen) { const r = resumen || {}; $r("clientes-resumen-total").textContent = String(r.total_clientes || 0); $r("clientes-resumen-activos").textContent = String(r.activos || 0); $r("clientes-resumen-desactivados").textContent = String(r.desactivados || 0); $r("clientes-resumen-sin-vendedor").textContent = String(r.sin_vendedor || 0); $r("clientes-resumen-rango").textContent = String(r.registrados_en_rango || 0); }
function pintarClientes(datos) {
    const cabeza = $r("clientes-cabeza");
    const cuerpo = $r("clientes-cuerpo");
    cabeza.replaceChildren();
    cuerpo.replaceChildren();
    const agrupacion = $r("clientes-agrupar").value;
    const columnas = agrupacion === "dia"
        ? ["Fecha", "Clientes registrados", "Acumulado"]
        : (agrupacion === "semana"
            ? ["Semana desde", "Semana hasta", "Clientes registrados", "Acumulado"]
            : (agrupacion === "ruta"
                ? ["Zona", "Ruta", "Vendedor", "Día de visita", "Clientes"]
                : ["Vendedor", "Total clientes", "Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo", "Activos", "Desactivados"]));
    const filaCabeza = document.createElement("tr");
    columnas.forEach((texto) => { const th = document.createElement("th"); th.scope = "col"; th.textContent = texto; filaCabeza.appendChild(th); });
    cabeza.appendChild(filaCabeza);
    (datos.items || []).forEach((item) => {
        const fila = document.createElement("tr");
        const valores = agrupacion === "dia"
            ? [fechaClienteReporte(item.fecha), item.clientes_registrados, item.acumulado]
            : (agrupacion === "semana"
                ? [fechaClienteReporte(item.semana_desde), fechaClienteReporte(item.semana_hasta), item.clientes_registrados, item.acumulado]
                : (agrupacion === "ruta"
                    ? [item.zona, item.ruta, item.vendedor, item.dia_visita, item.cantidad_clientes]
                    : [item.vendedor, item.total_clientes, item.LUNES, item.MARTES, item.MIERCOLES, item.JUEVES, item.VIERNES, item.SABADO, item.DOMINGO, item.activos, item.desactivados]));
        valores.forEach((valor) => { const celda = document.createElement("td"); celda.textContent = String(valor ?? "—"); fila.appendChild(celda); });
        cuerpo.appendChild(fila);
    });
    $r("clientes-vacio").classList.toggle("d-none", (datos.items || []).length > 0);
    $r("clientes-nota-vendedor").classList.toggle("d-none", agrupacion !== "vendedor");
}
function pintarPaginacionGenerica(listaId, mostrandoId, total, atributo) { const lista = $r(listaId); lista.replaceChildren(); const paginas = Math.max(1, Math.ceil(total / 20)); [reportesPagina - 1, reportesPagina, reportesPagina + 1].filter((n) => n >= 1 && n <= paginas).forEach((n) => { const li = document.createElement("li"); li.className = `page-item ${n === reportesPagina ? "active" : ""}`; const b = document.createElement("button"); b.type = "button"; b.className = "page-link"; b.dataset[atributo] = String(n); b.textContent = String(n); li.appendChild(b); lista.appendChild(li); }); const inicio = total ? ((reportesPagina - 1) * 20) + 1 : 0; const fin = Math.min(reportesPagina * 20, total); $r(mostrandoId).textContent = total ? `Mostrando ${inicio}-${fin} de ${total}` : "0 resultados"; }

async function cargarVentas() { const parametros = parametrosReporte(true); const respuesta = await fetchConToken(`/api/reportes/ventas?${parametros.toString()}`); if (!respuesta.ok) throw new Error(await mensajeReporte(respuesta, "No se pudo cargar el reporte de ventas.")); const datos = await respuesta.json(); reportesTotal = Number(respuesta.headers.get("X-Total-Resultados") || 0); pintarResumenReporte(datos.resumen || {}); pintarVentas(datos.items || []); pintarPaginacionReporte(); const vendedores = new URLSearchParams(); if ($r("reportes-desde").value) vendedores.set("desde", $r("reportes-desde").value); if ($r("reportes-hasta").value) vendedores.set("hasta", $r("reportes-hasta").value); if ($r("reportes-vendedor").value) vendedores.set("vendedor_id", $r("reportes-vendedor").value); const respuestaVendedores = await fetchConToken(`/api/reportes/ventas-por-vendedor?${vendedores.toString()}`); if (!respuestaVendedores.ok) throw new Error(await mensajeReporte(respuestaVendedores, "No se pudo cargar ventas por vendedor.")); pintarVendedores((await respuestaVendedores.json()).items || []); }
async function cargarProductos() { const respuesta = await fetchConToken(`/api/reportes/ventas-por-producto?${parametrosReporte().toString()}`); if (!respuesta.ok) throw new Error(await mensajeReporte(respuesta, "No se pudo cargar ventas por producto.")); const datos = await respuesta.json(); pintarResumenProducto(datos.resumen || {}); pintarProductos(datos.items || []); pintarPaginacionProductos(Number(respuesta.headers.get("X-Total-Resultados") || 0)); }
async function cargarStock() { const respuesta = await fetchConToken("/api/reportes/stock?limite=100&pagina=1"); if (!respuesta.ok) throw new Error(await mensajeReporte(respuesta, "No se pudo cargar el stock.")); pintarStock(await respuesta.json()); }
async function cargarLotes() { const respuesta = await fetchConToken(`/api/reportes/lotes-por-vencer?dias=${encodeURIComponent(lotesDias)}`); if (!respuesta.ok) throw new Error(await mensajeReporte(respuesta, "No se pudieron cargar los lotes.")); pintarLotes(await respuesta.json()); }
async function cargarCobranza() { const p = parametrosReporte(); const deudasResp = await fetchConToken(`/api/reportes/cobranza/deudas?${p.toString()}`); if (!deudasResp.ok) throw new Error(await mensajeReporte(deudasResp, "No se pudo cargar las deudas.")); const deudas = await deudasResp.json(); const cobrosResp = await fetchConToken(`/api/reportes/cobranza/cobros?${p.toString()}`); if (!cobrosResp.ok) throw new Error(await mensajeReporte(cobrosResp, "No se pudo cargar los cobros.")); const cobros = await cobrosResp.json(); pintarResumenCobranza(deudas, cobros); pintarDeudas(deudas.items || []); pintarCobros(cobros.items || []); pintarPaginacionGenerica("cobranza-deudas-paginacion", "cobranza-deudas-mostrando", Number(deudasResp.headers.get("X-Total-Resultados") || 0), "paginaDeudas"); pintarPaginacionGenerica("cobranza-cobros-paginacion", "cobranza-cobros-mostrando", Number(cobrosResp.headers.get("X-Total-Resultados") || 0), "paginaCobros"); }
async function cargarEntregas() { const p = parametrosReporte(); const repResp = await fetchConToken(`/api/reportes/entregas/por-repartidor?${p.toString()}`); if (!repResp.ok) throw new Error(await mensajeReporte(repResp, "No se pudo cargar entregas por repartidor.")); const detalleResp = await fetchConToken(`/api/reportes/entregas?${p.toString()}`); if (!detalleResp.ok) throw new Error(await mensajeReporte(detalleResp, "No se pudo cargar el detalle de entregas.")); const rep = await repResp.json(); const detalle = await detalleResp.json(); pintarEntregasRepartidor(rep.items || []); pintarEntregasDetalle(detalle.items || []); pintarResumenEntregas(detalle); pintarPaginacionGenerica("entregas-detalle-paginacion", "entregas-detalle-mostrando", Number(detalleResp.headers.get("X-Total-Resultados") || 0), "paginaEntregas"); }
async function cargarVisitas() { const parametros = parametrosVisitas(); const respuesta = await fetchConToken(`/api/reportes/visitas?${parametros.toString()}`); if (!respuesta.ok) throw new Error(await mensajeReporte(respuesta, "No se pudo cargar el reporte de visitas.")); const datos = await respuesta.json(); pintarResumenVisitas(datos.resumen || {}); pintarVisitas(datos.items || []); pintarPaginacionGenerica("visitas-paginacion", "visitas-mostrando", Number(respuesta.headers.get("X-Total-Resultados") || 0), "paginaVisitas"); }
async function cargarClientes() { const parametros = parametrosClientes(); const respuesta = await fetchConToken(`/api/reportes/clientes?${parametros.toString()}`); if (!respuesta.ok) throw new Error(await mensajeReporte(respuesta, "No se pudo cargar el reporte de clientes.")); const datos = await respuesta.json(); pintarResumenClientes(datos.resumen || {}); pintarClientes(datos); }
async function cargarReportes() { limpiarErrorReporte(); $r("reportes-cargando").classList.remove("d-none"); try { if (reportesSeccion === "stock") await cargarStock(); else if (reportesSeccion === "por-producto") await cargarProductos(); else if (reportesSeccion === "cobranza") await cargarCobranza(); else if (reportesSeccion === "entregas") await cargarEntregas(); else if (reportesSeccion === "visitas") await cargarVisitas(); else if (reportesSeccion === "clientes") await cargarClientes(); else if (["ventas", "vendedores"].includes(reportesSeccion)) await cargarVentas(); } catch (error) { pintarVentas([]); pintarVendedores([]); if ($r("reporte-productos-cuerpo")) pintarProductos([]); if ($r("visitas-cuerpo")) pintarVisitas([]); if ($r("clientes-cuerpo")) pintarClientes({items: []}); mostrarErrorReporte(error.message || "No se pudo cargar el reporte."); } finally { $r("reportes-cargando").classList.add("d-none"); } }
function aplicarEstiloTab(id, activo) { const boton = $r(id); boton.classList.toggle("active", activo); boton.classList.toggle("btn-vino", activo); boton.classList.toggle("btn-outline-secondary", !activo); boton.setAttribute("aria-selected", String(activo)); }
function seleccionarSeccion(seccion) {
    const secciones = {
        ventas: {tab: "reporte-tab-ventas", panel: "reporte-panel-ventas", resumen: "reportes-resumen-ventas"},
        "por-producto": {tab: "reporte-tab-productos", panel: "reporte-panel-productos", resumen: "reportes-resumen-producto"},
        vendedores: {tab: "reporte-tab-vendedores", panel: "reporte-panel-vendedores", resumen: "reportes-resumen-ventas"},
        stock: {panel: "reporte-panel-stock", resumen: "reportes-resumen-stock"},
        cobranza: {panel: "reporte-panel-cobranza", resumen: "reportes-resumen-cobranza"},
        entregas: {panel: "reporte-panel-entregas", resumen: "reportes-resumen-entregas"},
        visitas: {tab: "reporte-tab-visitas", panel: "reporte-panel-visitas", resumen: "reportes-resumen-visitas"},
        clientes: {tab: "reporte-tab-clientes", panel: "reporte-panel-clientes", resumen: "reportes-resumen-clientes"},
    };
    const actual = secciones[seccion] ? seccion : "ventas";
    reportesSeccion = actual;
    Object.values(secciones).forEach((configuracion) => {
        if (configuracion.tab) aplicarEstiloTab(configuracion.tab, false);
        if (configuracion.panel) $r(configuracion.panel).classList.add("d-none");
        if (configuracion.resumen) $r(configuracion.resumen).classList.add("d-none");
    });
    const configuracion = secciones[actual];
    if (configuracion.tab) aplicarEstiloTab(configuracion.tab, true);
    $r(configuracion.panel).classList.remove("d-none");
    if (configuracion.resumen) $r(configuracion.resumen).classList.remove("d-none");
    $r("reporte-proximamente").classList.add("d-none");
}
function fechaLocalISOReporte(fecha) { const partes = new Intl.DateTimeFormat("en-CA", {timeZone: "America/Lima", year: "numeric", month: "2-digit", day: "2-digit"}).formatToParts(fecha); const por = Object.fromEntries(partes.map((parte) => [parte.type, parte.value])); return `${por.year}-${por.month}-${por.day}`; }
function aplicarAtajoReporte(atajo) { const hoyISO = fechaLocalISOReporte(new Date()); let desde = hoyISO; if (atajo === "semana") { const dia = new Date(`${hoyISO}T12:00:00Z`); dia.setUTCDate(dia.getUTCDate() - ((dia.getUTCDay() + 6) % 7)); desde = dia.toISOString().slice(0, 10); } if (atajo === "mes") desde = `${hoyISO.slice(0, 7)}-01`; $r("reportes-desde").value = desde; $r("reportes-hasta").value = hoyISO; reportesPagina = 1; cargarReportes(); }

function parametrosExportacion(slug) {
    const parametros = new URLSearchParams();
    const desde = $r("reportes-desde").value;
    const hasta = $r("reportes-hasta").value;
    const vendedor = $r("reportes-vendedor").value;
    if (["ventas", "ventas-por-vendedor", "ventas-por-producto", "cobranza/deudas", "cobranza/cobros", "entregas/por-repartidor", "entregas", "visitas", "clientes"].includes(slug)) {
        if (desde) parametros.set("desde", desde);
        if (hasta) parametros.set("hasta", hasta);
    }
    if (vendedor && ["ventas", "ventas-por-vendedor", "ventas-por-producto", "cobranza/deudas", "cobranza/cobros", "entregas", "visitas", "clientes"].includes(slug)) parametros.set("vendedor_id", vendedor);
    if (slug === "ventas" && $r("reportes-origen").value) parametros.set("origen", $r("reportes-origen").value);
    if (slug === "visitas" && $r("visitas-tipo").value) parametros.set("tipo", $r("visitas-tipo").value);
    if (slug === "clientes") { parametros.set("agrupar", $r("clientes-agrupar").value); parametros.set("estado", $r("clientes-estado").value); }
    if (slug === "lotes-por-vencer") parametros.set("dias", String(lotesDias));
    return parametros;
}
async function descargarReporte(slug, formato, boton) {
    const textoOriginal = boton.textContent;
    boton.disabled = true;
    boton.textContent = "Generando archivo…";
    limpiarErrorReporte();
    try {
        const parametros = parametrosExportacion(slug);
        parametros.set("formato", formato);
        const respuesta = await fetchConToken(`/api/reportes/${slug}?${parametros.toString()}`);
        if (!respuesta.ok) throw new Error(await mensajeReporte(respuesta, "No se pudo generar el archivo."));
        const blob = await respuesta.blob();
        const disposicion = respuesta.headers.get("Content-Disposition") || "";
        const coincidencia = disposicion.match(/filename="?([^";]+)"?/i);
        const extension = formato === "xlsx" ? "xlsx" : (formato === "pdf" ? "pdf" : "csv");
        const nombre = coincidencia ? coincidencia[1] : `reporte_${slug.replaceAll("/", "_")}.${extension}`;
        const url = URL.createObjectURL(blob);
        const enlace = document.createElement("a");
        enlace.href = url;
        enlace.download = nombre;
        enlace.click();
        URL.revokeObjectURL(url);
    } catch (error) {
        mostrarErrorReporte(error.message || "No se pudo generar el archivo.");
    } finally {
        boton.disabled = false;
        boton.textContent = textoOriginal;
    }
}

document.addEventListener("DOMContentLoaded", () => {
    if (reportesSeccion === "por-vendedor") reportesSeccion = "vendedores";
    seleccionarSeccion(reportesSeccion);
    cargarVendedoresReportes().finally(() => {
        if (["ventas", "vendedores", "por-producto", "stock", "cobranza", "entregas", "visitas", "clientes"].includes(reportesSeccion)) cargarReportes();
    });
    ["reportes-desde", "reportes-hasta", "reportes-vendedor", "reportes-origen"].forEach((id) => $r(id).addEventListener("change", () => { reportesPagina = 1; cargarReportes(); }));
    $r("visitas-tipo").addEventListener("change", () => { reportesPagina = 1; cargarVisitas(); });
    document.querySelectorAll("[data-reportes-atajo]").forEach((boton) => boton.addEventListener("click", () => aplicarAtajoReporte(boton.dataset.reportesAtajo)));
    document.querySelectorAll("[data-export-slug][data-export-formato]").forEach((boton) => boton.addEventListener("click", () => descargarReporte(boton.dataset.exportSlug, boton.dataset.exportFormato, boton)));
    $r("reportes-limpiar").addEventListener("click", () => { $r("reportes-desde").value = ""; $r("reportes-hasta").value = ""; $r("reportes-vendedor").value = ""; $r("reportes-origen").value = ""; $r("visitas-tipo").value = ""; reportesPagina = 1; cargarReportes(); });
    $r("reporte-tab-ventas").addEventListener("click", () => { seleccionarSeccion("ventas"); cargarReportes(); });
    $r("reporte-tab-productos").addEventListener("click", () => { seleccionarSeccion("por-producto"); cargarReportes(); });
    $r("reporte-tab-vendedores").addEventListener("click", () => { seleccionarSeccion("vendedores"); cargarReportes(); });
    $r("reporte-tab-visitas").addEventListener("click", () => { seleccionarSeccion("visitas"); cargarReportes(); });
    $r("reporte-tab-clientes").addEventListener("click", () => { seleccionarSeccion("clientes"); cargarReportes(); });
    $r("clientes-agrupar").addEventListener("change", () => cargarClientes());
    $r("clientes-estado").addEventListener("change", () => cargarClientes());
    $r("stock-tab-actual").addEventListener("click", () => { aplicarEstiloTab("stock-tab-actual", true); aplicarEstiloTab("stock-tab-vencer", false); $r("stock-panel-actual").classList.remove("d-none"); $r("stock-panel-vencer").classList.add("d-none"); cargarStock(); });
    $r("stock-tab-vencer").addEventListener("click", () => { aplicarEstiloTab("stock-tab-actual", false); aplicarEstiloTab("stock-tab-vencer", true); $r("stock-panel-actual").classList.add("d-none"); $r("stock-panel-vencer").classList.remove("d-none"); cargarLotes(); });
    $r("cobranza-tab-deudas").addEventListener("click", () => { aplicarEstiloTab("cobranza-tab-deudas", true); aplicarEstiloTab("cobranza-tab-cobros", false); $r("cobranza-panel-deudas").classList.remove("d-none"); $r("cobranza-panel-cobros").classList.add("d-none"); cargarCobranza(); });
    $r("cobranza-tab-cobros").addEventListener("click", () => { aplicarEstiloTab("cobranza-tab-deudas", false); aplicarEstiloTab("cobranza-tab-cobros", true); $r("cobranza-panel-deudas").classList.add("d-none"); $r("cobranza-panel-cobros").classList.remove("d-none"); cargarCobranza(); });
    $r("entregas-tab-repartidor").addEventListener("click", () => { aplicarEstiloTab("entregas-tab-repartidor", true); aplicarEstiloTab("entregas-tab-detalle", false); $r("entregas-panel-repartidor").classList.remove("d-none"); $r("entregas-panel-detalle").classList.add("d-none"); cargarEntregas(); });
    $r("entregas-tab-detalle").addEventListener("click", () => { aplicarEstiloTab("entregas-tab-repartidor", false); aplicarEstiloTab("entregas-tab-detalle", true); $r("entregas-panel-repartidor").classList.add("d-none"); $r("entregas-panel-detalle").classList.remove("d-none"); cargarEntregas(); });
    $r("lotes-aplicar").addEventListener("click", () => { const valor = Number($r("lotes-dias").value); if (!Number.isInteger(valor) || valor < 0 || valor > 365) { mostrarErrorReporte("Los días deben ser un entero entre 0 y 365."); return; } lotesDias = valor; cargarLotes(); });
    $r("reporte-ventas-paginacion").addEventListener("click", (evento) => { const boton = evento.target.closest("button[data-pagina]"); if (boton) { reportesPagina = Number(boton.dataset.pagina); cargarReportes(); } });
    $r("reporte-productos-paginacion").addEventListener("click", (evento) => { const boton = evento.target.closest("button[data-pagina-producto]"); if (boton) { reportesPagina = Number(boton.dataset.paginaProducto); cargarReportes(); } });
    $r("cobranza-deudas-paginacion").addEventListener("click", (evento) => { const boton = evento.target.closest("button[data-pagina-deudas]"); if (boton) { reportesPagina = Number(boton.dataset.paginaDeudas); cargarCobranza(); } });
    $r("cobranza-cobros-paginacion").addEventListener("click", (evento) => { const boton = evento.target.closest("button[data-pagina-cobros]"); if (boton) { reportesPagina = Number(boton.dataset.paginaCobros); cargarCobranza(); } });
    $r("entregas-detalle-paginacion").addEventListener("click", (evento) => { const boton = evento.target.closest("button[data-pagina-entregas]"); if (boton) { reportesPagina = Number(boton.dataset.paginaEntregas); cargarEntregas(); } });
    $r("visitas-paginacion").addEventListener("click", (evento) => { const boton = evento.target.closest("button[data-pagina-visitas]"); if (boton) { reportesPagina = Number(boton.dataset.paginaVisitas); cargarVisitas(); } });
});
