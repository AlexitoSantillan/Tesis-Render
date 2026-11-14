"use strict";

let cobranzaPagina = 1;
let cobranzaTotal = 0;
let cobranzaTab = "deudas";
let pagoParaObservar = null;
let comprobanteObjectUrl = null;
let modalDetalle;
let modalComprobante;
let modalObservar;
let detalleAntesDeComprobante = false;
let vendedoresCargados = false;
const $c = (id) => document.getElementById(id);

const dinero = (valor) => new Intl.NumberFormat("es-PE", {
    style: "currency",
    currency: "PEN",
}).format(Number(valor || 0));

function fechaCorta(valor) {
    if (!valor) return "—";
    if (/^\d{4}-\d{2}-\d{2}$/.test(String(valor))) {
        const partes = String(valor).split("-").map(Number);
        return new Intl.DateTimeFormat("es-PE", {timeZone: "America/Lima"}).format(new Date(`${valor}T12:00:00Z`));
    }
    const fecha = new Date(valor);
    return Number.isNaN(fecha.getTime()) ? "—" : fecha.toLocaleDateString("es-PE", {timeZone: "America/Lima"});
}

function fechaHora(valor) {
    if (!valor) return "—";
    const fecha = new Date(valor);
    return Number.isNaN(fecha.getTime()) ? "—" : fecha.toLocaleString("es-PE", {timeZone: "America/Lima"});
}

const relacionesEntregaCobranza = {"ESPOSO/A": "Esposo/a", "HIJO/A": "Hijo/a", "FAMILIAR": "Familiar", "VECINO/A": "Vecino/a", "EMPLEADO": "Empleado", "OTRO": "Otro"};
function relacionEntregaCobranza(valor) { return relacionesEntregaCobranza[valor] || (valor ? `${String(valor).charAt(0)}${String(valor).slice(1).toLowerCase()}` : "—"); }

function textoReceptorCobranza(receptor) {
    if (!receptor || receptor.es_cliente) return "el propio cliente";
    return [receptor.nombre, relacionEntregaCobranza(receptor.relacion), receptor.dni].filter(Boolean).join(" · ") || "—";
}

async function mensajeError(respuesta, defecto) {
    try {
        const datos = await respuesta.json();
        return datos.mensaje || defecto;
    } catch (error) {
        return defecto;
    }
}

function mostrarError(mensaje) {
    const nodo = $c("cobranzas-error");
    nodo.textContent = mensaje;
    nodo.classList.remove("d-none");
}

function ocultarError() {
    $c("cobranzas-error").classList.add("d-none");
}

function insignia(texto, clase) {
    const nodo = document.createElement("span");
    nodo.className = `badge ${clase || "text-bg-secondary"}`;
    nodo.textContent = texto || "—";
    return nodo;
}

function celda(texto) {
    const nodo = document.createElement("td");
    nodo.textContent = texto == null ? "—" : String(texto);
    return nodo;
}

function filaDato(etiqueta, valor) {
    const nodo = document.createElement("p");
    nodo.className = "mb-1";
    const fuerte = document.createElement("strong");
    fuerte.textContent = `${etiqueta}: `;
    nodo.append(fuerte, document.createTextNode(valor == null ? "—" : String(valor)));
    return nodo;
}

function parametrosBase() {
    const params = new URLSearchParams({limite: "20", pagina: String(cobranzaPagina)});
    const vendedor = $c("cobranza-vendedor").value;
    if (vendedor) params.set("vendedor_id", vendedor);
    return params;
}

async function cargarVendedores() {
    const respuesta = await fetchConToken("/api/vendedores?estado=activo");
    if (!respuesta.ok) throw new Error(await mensajeError(respuesta, "No se pudieron cargar los vendedores."));
    const vendedores = await respuesta.json();
    const selector = $c("cobranza-vendedor");
    const actual = selector.value;
    selector.replaceChildren(new Option("Todos", ""));
    vendedores.forEach((vendedor) => selector.appendChild(new Option(vendedor.nombre, vendedor.id)));
    selector.value = actual;
    vendedoresCargados = true;
}

async function cargarContadorPendientes() {
    const params = new URLSearchParams({estado: "PENDIENTE", limite: "1", pagina: "1"});
    const vendedor = $c("cobranza-vendedor").value;
    if (vendedor) params.set("vendedor_id", vendedor);
    const respuesta = await fetchConToken(`/api/cobranzas/pagos/por-verificar?${params}`);
    if (!respuesta.ok) throw new Error(await mensajeError(respuesta, "No se pudo cargar el contador de pagos pendientes."));
    $c("cobranza-contador-verificar").textContent = Number(respuesta.headers.get("X-Total-Resultados") || 0);
}

async function cargarResumen() {
    const params = new URLSearchParams();
    const vendedor = $c("cobranza-vendedor").value;
    if (vendedor) params.set("vendedor_id", vendedor);
    const respuesta = await fetchConToken(`/api/cobranzas/resumen?${params}`);
    if (!respuesta.ok) throw new Error(await mensajeError(respuesta, "No se pudo cargar el resumen."));
    const datos = await respuesta.json();
    $c("cobranza-resumen-pendiente").textContent = dinero(datos.total_pendiente);
    $c("cobranza-resumen-vencido").textContent = dinero(datos.total_vencido);
    $c("cobranza-resumen-clientes").textContent = datos.clientes_con_deuda;
    $c("cobranza-resumen-cuentas").textContent = datos.cuentas_vencidas;
    $c("cobranza-resumen-cobrado").textContent = dinero(datos.cobrado_mes);
}

function renderPaginacion() {
    const lista = $c("cobranza-paginacion");
    lista.replaceChildren();
    const paginas = Math.max(1, Math.ceil(cobranzaTotal / 20));
    for (const numero of [cobranzaPagina - 1, cobranzaPagina, cobranzaPagina + 1]) {
        if (numero < 1 || numero > paginas) continue;
        const item = document.createElement("li");
        item.className = `page-item ${numero === cobranzaPagina ? "active" : ""}`;
        const boton = document.createElement("button");
        boton.type = "button";
        boton.className = "page-link";
        boton.dataset.pagina = numero;
        boton.textContent = numero;
        item.appendChild(boton);
        lista.appendChild(item);
    }
}

function renderDeudas(deudas) {
    const cuerpo = $c("cobranza-deudas-cuerpo");
    cuerpo.replaceChildren();
    deudas.forEach((deuda) => {
        const fila = document.createElement("tr");
        fila.className = "fila-cobranzas";
        fila.dataset.cuentaId = deuda.id;
        fila.tabIndex = 0;
        fila.append(
            celda(deuda.cliente?.nombre_negocio),
            celda(deuda.vendedor?.nombre),
            celda(`#${deuda.pedido_id}`),
            celda(fechaCorta(deuda.fecha_emision)),
            celda(fechaCorta(deuda.fecha_vencimiento)),
        );
        const atraso = celda(deuda.dias_atraso ? `${deuda.dias_atraso} día(s)` : "—");
        if (deuda.vencida) atraso.classList.add("text-danger", "fw-semibold");
        fila.append(atraso, celda(dinero(deuda.monto_original)), celda(dinero(deuda.adelanto)), celda(dinero(deuda.cobrado)), celda(dinero(deuda.saldo)));
        const estado = document.createElement("td");
        estado.appendChild(insignia(deuda.estado, deuda.estado === "PAGADA" ? "text-bg-success" : deuda.vencida ? "text-bg-danger" : "text-bg-warning"));
        fila.appendChild(estado);
        cuerpo.appendChild(fila);
    });
    $c("cobranza-vacio").classList.toggle("d-none", deudas.length > 0);
    $c("tabla-cobranza-deudas").classList.toggle("d-none", cobranzaTab !== "deudas");
}

function renderVerificar(pagos) {
    const cuerpo = $c("cobranza-verificar-cuerpo");
    cuerpo.replaceChildren();
    pagos.forEach((item) => {
        const fila = document.createElement("tr");
        fila.append(celda(fechaHora(item.pago?.fecha)), celda(item.cliente?.nombre_negocio), celda(item.vendedor?.nombre), celda(item.registrado_por?.nombre), celda(item.pago?.metodo), celda(dinero(item.pago?.monto)), celda(item.pago?.contexto === "ENTREGA" ? "Entrega" : "Cobranza"));
        const acciones = document.createElement("td");
        if (item.tiene_comprobante) {
            const ver = document.createElement("button");
            ver.type = "button";
            ver.className = "btn btn-sm btn-outline-secondary me-1";
            ver.textContent = "Ver comprobante";
            ver.dataset.verComprobante = item.pago.id;
            acciones.appendChild(ver);
        }
        if (item.estado_verificacion === "PENDIENTE") {
            const verificar = document.createElement("button");
            verificar.type = "button";
            verificar.className = "btn btn-sm btn-outline-success me-1";
            verificar.textContent = "Verificar";
            verificar.dataset.verificarPago = item.pago.id;
            acciones.appendChild(verificar);
            const observar = document.createElement("button");
            observar.type = "button";
            observar.className = "btn btn-sm btn-outline-danger";
            observar.textContent = "Observar";
            observar.dataset.observarPago = item.pago.id;
            acciones.appendChild(observar);
        }
        fila.appendChild(acciones);
        cuerpo.appendChild(fila);
    });
    $c("cobranza-vacio").classList.toggle("d-none", pagos.length > 0);
    $c("tabla-cobranza-verificar").classList.toggle("d-none", cobranzaTab !== "verificar");
}

async function cargarDeudas() {
    const params = parametrosBase();
    params.set("estado", $c("cobranza-estado").value);
    const q = $c("cobranza-buscar").value.trim();
    if (q) params.set("q", q);
    if ($c("cobranza-vencidas").checked) params.set("vencidas", "1");
    const respuesta = await fetchConToken(`/api/cobranzas/deudas?${params}`);
    if (!respuesta.ok) throw new Error(await mensajeError(respuesta, "No se pudieron cargar las deudas."));
    const datos = await respuesta.json();
    cobranzaTotal = Number(respuesta.headers.get("X-Total-Resultados") || 0);
    renderDeudas(datos);
    renderPaginacion();
}

async function cargarVerificaciones() {
    const params = parametrosBase();
    params.set("estado", $c("cobranza-verificar-estado").value);
    const metodo = $c("cobranza-metodo").value;
    if (metodo) params.set("metodo", metodo);
    if ($c("cobranza-desde").value) params.set("desde", $c("cobranza-desde").value);
    if ($c("cobranza-hasta").value) params.set("hasta", $c("cobranza-hasta").value);
    const respuesta = await fetchConToken(`/api/cobranzas/pagos/por-verificar?${params}`);
    if (!respuesta.ok) throw new Error(await mensajeError(respuesta, "No se pudieron cargar los pagos."));
    const datos = await respuesta.json();
    cobranzaTotal = Number(respuesta.headers.get("X-Total-Resultados") || 0);
    renderVerificar(datos);
    renderPaginacion();
}

async function cargarTodo() {
    $c("cobranza-cargando").classList.remove("d-none");
    ocultarError();
    try {
        await cargarResumen();
        await cargarContadorPendientes();
        if (cobranzaTab === "deudas") await cargarDeudas();
        else await cargarVerificaciones();
    } catch (error) {
        mostrarError(error.message || "No se pudo cargar la cobranza.");
        $c("cobranza-vacio").classList.remove("d-none");
    } finally {
        $c("cobranza-cargando").classList.add("d-none");
    }
}

async function abrirDetalle(cuentaId) {
    const contenido = $c("contenido-detalle-cobranza");
    contenido.replaceChildren(Object.assign(document.createElement("p"), {textContent: "Cargando..."}));
    modalDetalle.show();
    try {
        const respuesta = await fetchConToken(`/api/cobranzas/deudas/${cuentaId}`);
        if (!respuesta.ok) throw new Error(await mensajeError(respuesta, "No se pudo cargar el detalle."));
        const datos = await respuesta.json();
        contenido.replaceChildren();
        contenido.append(filaDato("Cliente", datos.cliente?.nombre_negocio), filaDato("Saldo", dinero(datos.saldo)), filaDato("Vencimiento", fechaCorta(datos.fecha_vencimiento)));
        const pedidoTitulo = document.createElement("h3"); pedidoTitulo.className = "h6 mt-4"; pedidoTitulo.textContent = `Pedido #${datos.pedido?.id || datos.pedido_id}`; contenido.appendChild(pedidoTitulo);
        contenido.append(filaDato("Condición", datos.pedido?.condicion_pago), filaDato("Total", dinero(datos.pedido?.total)));
        const lineas = document.createElement("div");
        (datos.pedido?.lineas || []).forEach((linea) => lineas.append(filaDato(`${linea.producto} · ${linea.presentacion}`, `${linea.cantidad} · ${dinero(linea.subtotal)}`)));
        contenido.appendChild(lineas);
        if (datos.entrega) {
            const entrega = document.createElement("div");
            entrega.className = "border rounded p-3 mt-3";
            entrega.append(
                filaDato("Entrega", fechaHora(datos.entrega.fecha)),
                filaDato("Repartidor", datos.entrega.repartidor?.nombre),
                filaDato("Recibió", textoReceptorCobranza(datos.entrega.receptor)),
                filaDato("Rechazado", `${datos.entrega.cantidad_rechazada_base || 0} base`),
            );
            contenido.appendChild(entrega);
        }
        const pagosTitulo = document.createElement("h3"); pagosTitulo.className = "h6 mt-4"; pagosTitulo.textContent = "Pagos"; contenido.appendChild(pagosTitulo);
        const pagos = document.createElement("div");
        (datos.pagos || []).forEach((pago) => {
            const fila = document.createElement("div"); fila.className = "d-flex flex-wrap gap-2 align-items-center border-bottom py-2";
            fila.append(document.createTextNode(`${dinero(pago.monto)} · ${pago.metodo} · ${pago.contexto === "ENTREGA" ? "Entrega" : "Cobranza"} · ${pago.registrado_por?.nombre || "—"} · ${fechaHora(pago.registrado_en)} `));
            fila.appendChild(insignia(pago.estado_verificacion, pago.estado_verificacion === "VERIFICADO" ? "text-bg-success" : pago.estado_verificacion === "OBSERVADO" ? "text-bg-danger" : "text-bg-warning"));
            if (pago.observacion_verificacion) fila.appendChild(document.createTextNode(` ${pago.observacion_verificacion}`));
            if (pago.tiene_comprobante) { const boton = document.createElement("button"); boton.type = "button"; boton.className = "btn btn-sm btn-outline-secondary"; boton.textContent = "Ver comprobante"; boton.dataset.verComprobante = pago.id; boton.dataset.desdeDetalle = "true"; fila.appendChild(boton); }
            pagos.appendChild(fila);
        });
        contenido.appendChild(pagos);
    } catch (error) {
        contenido.replaceChildren(Object.assign(document.createElement("div"), {className: "alert alert-danger", textContent: error.message}));
    }
}

async function verComprobante(pagoId, desdeDetalle = false) {
    const imagen = $c("cobranza-comprobante-imagen");
    const error = $c("cobranza-comprobante-error");
    const cargando = $c("cobranza-comprobante-cargando");
    const marco = $c("cobranza-comprobante-marco");
    const metadatos = $c("cobranza-comprobante-metadatos");
    imagen.classList.add("d-none"); error.classList.add("d-none"); marco.classList.add("d-none"); cargando.classList.remove("d-none"); metadatos.textContent = "";
    if (desdeDetalle && $c("modal-detalle-cobranza").classList.contains("show")) {
        detalleAntesDeComprobante = true;
        await new Promise((resolver) => {
            const modal = $c("modal-detalle-cobranza");
            const oculto = () => { modal.removeEventListener("hidden.bs.modal", oculto); resolver(); };
            modal.addEventListener("hidden.bs.modal", oculto);
            modalDetalle.hide();
        });
    }
    modalComprobante.show();
    try {
        const respuesta = await fetchConToken(`/api/cobranzas/pagos/${pagoId}/comprobante`);
        if (!respuesta.ok) throw new Error(await mensajeError(respuesta, "No se pudo cargar el comprobante."));
        const blob = await respuesta.blob();
        if (comprobanteObjectUrl) URL.revokeObjectURL(comprobanteObjectUrl);
        comprobanteObjectUrl = URL.createObjectURL(blob);
        imagen.src = comprobanteObjectUrl;
        imagen.onload = () => { cargando.classList.add("d-none"); marco.classList.remove("d-none"); imagen.classList.toggle("comprobante-pequeno", imagen.naturalWidth < 100 || imagen.naturalHeight < 100); metadatos.textContent = `Imagen ${blob.type === "image/png" ? "PNG" : "de comprobante"} de ${imagen.naturalWidth}×${imagen.naturalHeight} píxeles`; imagen.classList.remove("d-none"); };
        imagen.onerror = () => { cargando.classList.add("d-none"); marco.classList.add("d-none"); error.textContent = "El comprobante se descargó, pero no se pudo decodificar como imagen."; error.classList.remove("d-none"); };
    } catch (errorCarga) {
        cargando.classList.add("d-none");
        error.textContent = errorCarga.message;
        error.classList.remove("d-none");
    }
}

async function verificarPago(pagoId, estado, observacion = null) {
    const respuesta = await fetchConToken(`/api/cobranzas/pagos/${pagoId}/verificacion`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({estado, observacion})});
    if (!respuesta.ok) throw new Error(await mensajeError(respuesta, "No se pudo actualizar el pago."));
    const datos = await respuesta.json();
    if (estado === "OBSERVADO") alert(`El monto volvió a la deuda del cliente. Saldo actual: ${dinero(datos.cuenta_por_cobrar?.saldo)}`);
    await cargarTodo();
}

document.addEventListener("DOMContentLoaded", () => {
    modalDetalle = new bootstrap.Modal($c("modal-detalle-cobranza"));
    modalComprobante = new bootstrap.Modal($c("modal-comprobante-cobranza"));
    modalObservar = new bootstrap.Modal($c("modal-observar-cobranza"));
    $c("modal-comprobante-cobranza").addEventListener("hidden.bs.modal", () => { if (comprobanteObjectUrl) { URL.revokeObjectURL(comprobanteObjectUrl); comprobanteObjectUrl = null; } const imagen = $c("cobranza-comprobante-imagen"); imagen.onload = null; imagen.onerror = null; imagen.removeAttribute("src"); $c("cobranza-comprobante-marco").classList.add("d-none"); $c("cobranza-comprobante-cargando").classList.remove("d-none"); if (detalleAntesDeComprobante) { detalleAntesDeComprobante = false; modalDetalle.show(); } });
    $c("cobranza-tab-deudas").addEventListener("click", () => { cobranzaTab = "deudas"; $c("cobranza-tab-deudas").classList.add("active"); $c("cobranza-tab-verificar").classList.remove("active"); $c("cobranza-filtros-verificar").classList.add("d-none"); $c("tabla-cobranza-deudas").classList.remove("d-none"); $c("tabla-cobranza-verificar").classList.add("d-none"); cobranzaPagina = 1; cargarTodo(); });
    $c("cobranza-tab-verificar").addEventListener("click", () => { cobranzaTab = "verificar"; $c("cobranza-tab-verificar").classList.add("active"); $c("cobranza-tab-deudas").classList.remove("active"); $c("cobranza-filtros-verificar").classList.remove("d-none"); $c("tabla-cobranza-deudas").classList.add("d-none"); $c("tabla-cobranza-verificar").classList.remove("d-none"); cobranzaPagina = 1; cargarTodo(); });
    $c("cobranza-deudas-cuerpo").addEventListener("click", (evento) => { const fila = evento.target.closest("tr[data-cuenta-id]"); if (fila) abrirDetalle(fila.dataset.cuentaId); });
    [$c("cobranza-vendedor"), $c("cobranza-estado"), $c("cobranza-vencidas"), $c("cobranza-verificar-estado"), $c("cobranza-metodo"), $c("cobranza-desde"), $c("cobranza-hasta")].forEach((nodo) => nodo.addEventListener("change", () => { cobranzaPagina = 1; cargarTodo(); }));
    let temporizador;
    $c("cobranza-buscar").addEventListener("input", () => { clearTimeout(temporizador); temporizador = setTimeout(() => { cobranzaPagina = 1; cargarTodo(); }, 250); });
    $c("cobranza-limpiar").addEventListener("click", () => { ["cobranza-buscar", "cobranza-desde", "cobranza-hasta"].forEach((id) => { $c(id).value = ""; }); $c("cobranza-vendedor").value = ""; $c("cobranza-estado").value = "PENDIENTE"; $c("cobranza-vencidas").checked = false; cobranzaPagina = 1; cargarTodo(); });
    $c("cobranza-paginacion").addEventListener("click", (evento) => { const boton = evento.target.closest("button[data-pagina]"); if (boton) { cobranzaPagina = Number(boton.dataset.pagina); cargarTodo(); } });
    document.addEventListener("click", (evento) => {
        const comprobante = evento.target.closest("button[data-ver-comprobante]");
        if (comprobante) { verComprobante(comprobante.dataset.verComprobante, comprobante.dataset.desdeDetalle === "true"); return; }
        const verificar = evento.target.closest("button[data-verificar-pago]");
        if (verificar) { if (confirm("¿Marcar este pago como verificado?")) verificarPago(verificar.dataset.verificarPago, "VERIFICADO").catch((error) => mostrarError(error.message)); return; }
        const observar = evento.target.closest("button[data-observar-pago]");
        if (observar) { pagoParaObservar = observar.dataset.observarPago; $c("cobranza-observacion").value = ""; $c("cobranza-observar-error").textContent = ""; modalObservar.show(); }
    });
    $c("btn-cobranza-observar").addEventListener("click", async () => { const observacion = $c("cobranza-observacion").value.trim(); if (observacion.length < 1) { $c("cobranza-observar-error").textContent = "La observación es obligatoria."; return; } const boton = $c("btn-cobranza-observar"); boton.disabled = true; try { await verificarPago(pagoParaObservar, "OBSERVADO", observacion); modalObservar.hide(); } catch (error) { $c("cobranza-observar-error").textContent = error.message; } finally { boton.disabled = false; } });
    cargarVendedores().catch((error) => {
        const aviso = $c("cobranzas-vendedores-aviso");
        aviso.textContent = error.message || "No se pudo cargar el filtro de vendedores.";
        aviso.classList.remove("d-none");
    }).finally(() => {
        if (!vendedoresCargados) $c("cobranza-vendedor").replaceChildren(new Option("Todos", ""));
        cargarTodo();
    });
});
