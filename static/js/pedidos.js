"use strict";

let pedidosPagina = 1;
let pedidosTotal = 0;
let accionPedido = null;
let pedidoParaCondicion = null;
let modalDetallePedido;
let modalConfirmarPedido;
let modalCondicionPedido;
let temporizadorPedidos;
const $p = (id) => document.getElementById(id);

const monedaPedido = (n) => new Intl.NumberFormat("es-PE", {style: "currency", currency: "PEN"}).format(Number(n || 0));
const fechaPedido = (v) => v ? new Date(v).toLocaleString("es-PE", {timeZone: "America/Lima"}) : "—";

async function errorPedido(respuesta, defecto) {
    try { return (await respuesta.json()).mensaje || defecto; } catch (error) { return defecto; }
}

function estadoBadge(estado) {
    const mapa = {PENDIENTE: "text-bg-warning", CONFIRMADO: "text-bg-primary", EN_REPARTO: "text-bg-info", ENTREGADO: "text-bg-success", CANCELADO: "text-bg-secondary", RECHAZADO: "text-bg-danger"};
    const nodo = document.createElement("span"); nodo.className = `badge ${mapa[estado] || "text-bg-secondary"}`; nodo.textContent = estado || "—"; return nodo;
}

function condicionBadge(condicion) {
    const nodo = document.createElement("span"); nodo.className = `badge ${condicion === "CREDITO" ? "text-bg-warning" : "text-bg-success"}`; nodo.textContent = condicion === "CREDITO" ? "CRÉDITO" : "CONTADO"; return nodo;
}

function tipoPrecioBadge(tipo) {
    const nodo = document.createElement("span"); nodo.className = `badge badge-tipo-precio ${tipo === "MAYOR" ? "mayor" : "menor"}`; nodo.textContent = tipo === "MAYOR" ? "Precio por mayor" : "Precio por menor"; return nodo;
}

function mostrarErrorPedido(mensaje) { const nodo = $p("pedidos-error"); nodo.textContent = mensaje; nodo.classList.remove("d-none"); }
function mostrarExitoPedido(mensaje) { const nodo = $p("pedidos-exito"); nodo.textContent = mensaje; nodo.classList.remove("d-none"); window.setTimeout(() => nodo.classList.add("d-none"), 3500); }
async function cargarResumenPedidos() { const respuesta = await fetchConToken("/api/pedidos/resumen"); if (!respuesta.ok) throw new Error(await errorPedido(respuesta, "No se pudo cargar el resumen.")); const datos = await respuesta.json(); $p("pedidos-resumen-hoy").textContent = datos.pedidos_hoy; $p("pedidos-resumen-pendientes").textContent = datos.pendientes; $p("pedidos-resumen-vendido").textContent = monedaPedido(datos.total_vendido_mes); $p("pedidos-resumen-cancelados").textContent = datos.cancelados_mes; }
async function cargarVendedoresPedidos() { const respuesta = await fetchConToken("/api/vendedores?estado=activo"); if (!respuesta.ok) return; const vendedores = await respuesta.json(); const selector = $p("pedidos-vendedor"); const actual = selector.value; selector.replaceChildren(new Option("Todos", "")); vendedores.forEach((vendedor) => selector.appendChild(new Option(vendedor.nombre, vendedor.id))); selector.value = actual; }
function parametrosPedidos() { const parametros = new URLSearchParams({limite: "20", pagina: String(pedidosPagina)}); [["estado", "pedidos-estado"], ["condicion_pago", "pedidos-condicion-pago"], ["tipo_precio", "pedidos-tipo-precio"], ["vendedor_id", "pedidos-vendedor"], ["buscar", "pedidos-buscar"], ["desde", "pedidos-desde"], ["hasta", "pedidos-hasta"]].forEach(([clave, id]) => { if ($p(id).value) parametros.set(clave, $p(id).value); }); return parametros; }

function renderizarPedidos(datos) {
    const cuerpo = $p("pedidos-cuerpo"); cuerpo.replaceChildren();
    datos.forEach((pedido) => {
        const fila = document.createElement("tr"); fila.dataset.condicionPago = pedido.condicion_pago || "CONTADO"; [pedido.id, fechaPedido(pedido.fecha_creacion), pedido.nombre_negocio, pedido.vendedor_nombre].forEach((valor) => { const celda = document.createElement("td"); celda.textContent = valor; fila.appendChild(celda); });
        const estado = document.createElement("td"); estado.appendChild(estadoBadge(pedido.estado)); fila.appendChild(estado);
        const condicion = document.createElement("td"); condicion.appendChild(condicionBadge(pedido.condicion_pago)); fila.appendChild(condicion);
        const tipo = document.createElement("td"); tipo.appendChild(tipoPrecioBadge(pedido.tipo_precio)); fila.appendChild(tipo);
        const total = document.createElement("td"); total.textContent = monedaPedido(pedido.total); fila.appendChild(total);
        const acciones = document.createElement("td"); [["ver", "Ver"], ...(pedido.condicion_editable ? [["condicion", "Cambiar condición"]] : []), ...(pedido.estado === "PENDIENTE" ? [["confirmar", "Confirmar"]] : []), ...(["PENDIENTE", "CONFIRMADO"].includes(pedido.estado) ? [["cancelar", "Cancelar"]] : [])].forEach(([accion, texto]) => { const boton = document.createElement("button"); boton.type = "button"; boton.className = "btn btn-sm btn-outline-secondary me-1 mb-1"; boton.dataset.accion = accion; boton.dataset.id = pedido.id; boton.textContent = texto; acciones.appendChild(boton); });
        fila.appendChild(acciones); cuerpo.appendChild(fila);
    });
    $p("pedidos-vacio").classList.toggle("d-none", datos.length > 0); renderPaginacionPedidos();
}

function renderPaginacionPedidos() { const lista = $p("pedidos-paginacion"); lista.replaceChildren(); const paginas = Math.max(1, Math.ceil(pedidosTotal / 20)); [pedidosPagina - 1, pedidosPagina, pedidosPagina + 1].filter((numero) => numero >= 1 && numero <= paginas).forEach((numero) => { const item = document.createElement("li"); item.className = `page-item ${numero === pedidosPagina ? "active" : ""}`; const boton = document.createElement("button"); boton.type = "button"; boton.className = "page-link"; boton.dataset.pagina = numero; boton.textContent = numero; item.appendChild(boton); lista.appendChild(item); }); }
async function cargarPedidos() { $p("pedidos-cargando").classList.remove("d-none"); $p("pedidos-error").classList.add("d-none"); try { const respuesta = await fetchConToken(`/api/pedidos?${parametrosPedidos()}`); if (!respuesta.ok) throw new Error(await errorPedido(respuesta, "No se pudieron cargar pedidos.")); pedidosTotal = Number(respuesta.headers.get("X-Total-Resultados") || 0); renderizarPedidos(await respuesta.json()); await cargarResumenPedidos(); } catch (error) { renderizarPedidos([]); mostrarErrorPedido(error.message); } finally { $p("pedidos-cargando").classList.add("d-none"); } }

function datoPedido(etiqueta, valor) { const parrafo = document.createElement("p"); parrafo.className = "mb-1"; const fuerte = document.createElement("strong"); fuerte.textContent = `${etiqueta}: `; parrafo.append(fuerte, document.createTextNode(valor == null || valor === "" ? "—" : String(valor))); return parrafo; }
function datoNodoPedido(etiqueta, nodo) { const parrafo = document.createElement("p"); parrafo.className = "mb-1"; const fuerte = document.createElement("strong"); fuerte.textContent = `${etiqueta}: `; parrafo.append(fuerte, nodo); return parrafo; }

async function verPedido(id) {
    const contenido = $p("contenido-detalle-pedido"); contenido.replaceChildren(Object.assign(document.createElement("p"), {textContent: "Cargando..."})); modalDetallePedido.show();
    try {
        const respuesta = await fetchConToken(`/api/pedidos/${id}`); if (!respuesta.ok) throw new Error(await errorPedido(respuesta, "No se pudo cargar el detalle.")); const pedido = await respuesta.json();
        $p("titulo-detalle-pedido").textContent = `Pedido #${pedido.id}`; contenido.replaceChildren(datoPedido("Cliente", pedido.nombre_negocio), datoPedido("Vendedor", pedido.vendedor_nombre), datoNodoPedido("Estado", estadoBadge(pedido.estado)), datoNodoPedido("Condición de pago", condicionBadge(pedido.condicion_pago)), datoNodoPedido("Tipo de precio", tipoPrecioBadge(pedido.tipo_precio)), datoPedido("Autorizó crédito", pedido.credito_autorizado_por?.nombre), datoPedido("Autorizado en", fechaPedido(pedido.credito_autorizado_en)), datoPedido("Creado", fechaPedido(pedido.fecha_creacion)), datoPedido("Observaciones", pedido.observaciones));
        const tabla = document.createElement("table"); tabla.className = "table table-sm mt-3"; const thead = document.createElement("thead"); const trh = document.createElement("tr"); ["Producto", "Presentación", "Cantidad", "Precio", "Subtotal"].forEach((texto) => { const th = document.createElement("th"); th.textContent = texto; trh.appendChild(th); }); thead.appendChild(trh); tabla.appendChild(thead); const cuerpo = document.createElement("tbody"); (pedido.items || []).forEach((item) => { const tr = document.createElement("tr"); [item.producto_nombre, item.presentacion_nombre, item.cantidad_comercial, monedaPedido(item.precio_unitario), monedaPedido(item.subtotal)].forEach((valor) => { const td = document.createElement("td"); td.textContent = valor; tr.appendChild(td); }); cuerpo.appendChild(tr); }); tabla.appendChild(cuerpo); contenido.appendChild(tabla);
        const historialTitulo = document.createElement("h3"); historialTitulo.className = "h6 mt-4"; historialTitulo.textContent = "Historial de condición"; contenido.appendChild(historialTitulo); const historial = document.createElement("div"); (pedido.historial_condicion || []).forEach((cambio) => historial.appendChild(datoPedido(fechaPedido(cambio.cambiado_en), `${cambio.condicion_anterior} → ${cambio.condicion_nueva} · ${cambio.cambiado_por?.nombre || "—"}${cambio.motivo ? ` · ${cambio.motivo}` : ""}`))); if (!pedido.historial_condicion?.length) historial.appendChild(document.createTextNode("Sin cambios registrados.")); contenido.appendChild(historial);
        const tecnico = document.createElement("details"); tecnico.className = "mt-3"; const summary = document.createElement("summary"); summary.textContent = "Detalle técnico"; tecnico.appendChild(summary); const pre = document.createElement("pre"); pre.className = "small mt-2"; pre.textContent = JSON.stringify(pedido.items || [], null, 2); tecnico.appendChild(pre); contenido.appendChild(tecnico);
        if (pedido.condicion_editable) { const boton = document.createElement("button"); boton.type = "button"; boton.className = "btn btn-primary mt-3"; boton.textContent = "Cambiar condición"; boton.addEventListener("click", () => abrirCambioCondicion(pedido)); contenido.appendChild(boton); }
    } catch (error) { contenido.replaceChildren(Object.assign(document.createElement("div"), {className: "alert alert-danger", textContent: error.message})); }
}

function abrirCambioCondicion(pedido) { pedidoParaCondicion = pedido; const destino = pedido.condicion_pago === "CREDITO" ? "CONTADO" : "CREDITO"; $p("texto-condicion-pedido").textContent = `Pedido #${pedido.id}: cambiar de ${pedido.condicion_pago} a ${destino}.`; $p("pedido-condicion-destino").value = destino; $p("pedido-condicion-motivo").value = ""; const error = $p("pedido-condicion-error"); error.textContent = ""; error.classList.add("d-none"); modalCondicionPedido.show(); }
async function guardarCondicion() { const motivo = $p("pedido-condicion-motivo").value.trim(); const error = $p("pedido-condicion-error"); if (motivo.length < 5) { error.textContent = "El motivo debe tener al menos 5 caracteres."; error.classList.remove("d-none"); return; } const boton = $p("btn-guardar-condicion-pedido"); boton.disabled = true; error.textContent = ""; error.classList.add("d-none"); try { const destino = $p("pedido-condicion-destino").value; const respuesta = await fetchConToken(`/api/pedidos/${pedidoParaCondicion.id}/condicion-pago`, {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({condicion_pago: destino, motivo})}); if (!respuesta.ok) throw new Error(await errorPedido(respuesta, "No se pudo cambiar la condición.")); modalCondicionPedido.hide(); mostrarExitoPedido("Condición de pago actualizada."); await cargarPedidos(); await verPedido(pedidoParaCondicion.id); } catch (errorApi) { error.textContent = errorApi.message; error.classList.remove("d-none"); } finally { boton.disabled = false; } }

function confirmarPedido(id, accion) { accionPedido = {id, accion}; $p("titulo-confirmar-pedido").textContent = accion === "confirmar" ? "Confirmar pedido" : "Cancelar pedido"; $p("texto-confirmar-pedido").textContent = accion === "confirmar" ? "¿Confirmar este pedido? Se descontará stock." : "¿Cancelar este pedido? Si descontó stock, volverá a sus lotes."; $p("btn-confirmar-pedido").textContent = accion === "confirmar" ? "Confirmar" : "Cancelar"; modalConfirmarPedido.show(); }
async function ejecutarAccionPedido() { if (!accionPedido) return; const boton = $p("btn-confirmar-pedido"); boton.disabled = true; try { const respuesta = await fetchConToken(`/api/pedidos/${accionPedido.id}/${accionPedido.accion === "confirmar" ? "confirmar" : "cancelar"}`, {method: "PUT"}); if (!respuesta.ok) throw new Error(await errorPedido(respuesta, "No se pudo actualizar el pedido.")); modalConfirmarPedido.hide(); await cargarPedidos(); } catch (error) { $p("texto-confirmar-pedido").textContent = error.message; } finally { boton.disabled = false; } }

document.addEventListener("DOMContentLoaded", () => {
    modalDetallePedido = new bootstrap.Modal($p("modal-detalle-pedido")); modalConfirmarPedido = new bootstrap.Modal($p("modal-confirmar-pedido")); modalCondicionPedido = new bootstrap.Modal($p("modal-condicion-pedido"));
    $p("pedidos-cuerpo").addEventListener("click", (evento) => { const boton = evento.target.closest("button[data-id]"); if (!boton) return; if (boton.dataset.accion === "ver") verPedido(boton.dataset.id); else if (boton.dataset.accion === "condicion") { abrirCambioCondicion({id: Number(boton.dataset.id), condicion_pago: boton.closest("tr").dataset.condicionPago}); } else confirmarPedido(boton.dataset.id, boton.dataset.accion); });
    $p("btn-confirmar-pedido").addEventListener("click", ejecutarAccionPedido); $p("btn-guardar-condicion-pedido").addEventListener("click", guardarCondicion);
    $p("pedidos-paginacion").addEventListener("click", (evento) => { const boton = evento.target.closest("button[data-pagina]"); if (boton) { pedidosPagina = Number(boton.dataset.pagina); cargarPedidos(); } });
    ["pedidos-estado", "pedidos-condicion-pago", "pedidos-tipo-precio", "pedidos-vendedor", "pedidos-desde", "pedidos-hasta"].forEach((id) => $p(id).addEventListener("change", () => { pedidosPagina = 1; cargarPedidos(); }));
    $p("pedidos-buscar").addEventListener("input", () => { clearTimeout(temporizadorPedidos); temporizadorPedidos = setTimeout(() => { pedidosPagina = 1; cargarPedidos(); }, 250); });
    $p("pedidos-limpiar").addEventListener("click", () => { ["pedidos-buscar", "pedidos-desde", "pedidos-hasta"].forEach((id) => { $p(id).value = ""; }); ["pedidos-estado", "pedidos-condicion-pago", "pedidos-tipo-precio", "pedidos-vendedor"].forEach((id) => { $p(id).value = ""; }); pedidosPagina = 1; cargarPedidos(); });
    cargarVendedoresPedidos().then(cargarPedidos).catch((error) => mostrarErrorPedido(error.message));
});
