"use strict";

/* Planificador de rutas. Mantiene el DOM seguro: los datos de la API siempre
   entran mediante textContent o propiedades de elementos, nunca como HTML. */
const rrState = {rutas: [], zonas: [], vendedores: [], zonaId: "", rutaId: "", vendedorId: "", dia: "", diaPendiente: "", mostrarInactivos: false, cargando: false};
const rrEl = (id) => document.getElementById(id);
const rrTexto = (valor, defecto = "—") => valor === null || valor === undefined || valor === "" ? defecto : String(valor);

function rrMensaje(respuesta, defecto) {
    return respuesta.json().then((datos) => datos.mensaje || datos.error || defecto).catch(() => defecto);
}

async function rrFetchJson(url, opciones = {}, defecto = "No se pudo completar la operación.") {
    const respuesta = await fetchConToken(url, opciones);
    if (!respuesta.ok) throw new Error(await rrMensaje(respuesta, defecto));
    return respuesta.json();
}

function rrAviso(mensaje) {
    const nodo = rrEl("rutas-aviso");
    nodo.textContent = mensaje || "";
    nodo.classList.toggle("d-none", !mensaje);
    if (mensaje) rrEl("rutas-error").classList.add("d-none");
}

function rrError(mensaje) {
    const nodo = rrEl("rutas-error");
    nodo.textContent = mensaje || "Ocurrió un error.";
    nodo.classList.remove("d-none");
    rrEl("rutas-aviso").classList.add("d-none");
}

function rrLimpiarMensajes() {
    rrEl("rutas-error").classList.add("d-none");
    rrEl("rutas-aviso").classList.add("d-none");
}

function rrCargando(valor) {
    rrState.cargando = valor;
    rrEl("rutas-cargando").classList.toggle("d-none", !valor);
}

function rrOpcion(select, valor, texto) {
    const option = document.createElement("option");
    option.value = String(valor);
    option.textContent = texto;
    select.appendChild(option);
}

function rrInsignia(texto, activo = true) {
    const span = document.createElement("span");
    span.className = `rutas-badge ${activo ? "rutas-badge-activo" : "rutas-badge-inactivo"}`;
    span.textContent = texto;
    return span;
}

function rrBoton(texto, clase, accion) {
    const boton = document.createElement("button");
    boton.type = "button";
    boton.className = clase;
    boton.textContent = texto;
    boton.addEventListener("click", accion);
    return boton;
}

function rrCelda(texto) {
    const celda = document.createElement("td");
    celda.textContent = rrTexto(texto);
    return celda;
}

function rrDias(select, valor = "") {
    select.replaceChildren();
    ["LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES", "SABADO", "DOMINGO"].forEach((dia) => rrOpcion(select, dia, dia));
    if (valor) select.value = valor;
}

function rrModal() {
    return window.bootstrap?.Modal ? bootstrap.Modal.getOrCreateInstance(rrEl("rutas-modal-editar")) : null;
}

function rrRellenarEdicionSelectores() {
    const zona = rrEl("rutas-editar-zona");
    const vendedor = rrEl("rutas-editar-vendedor");
    zona.replaceChildren();
    rrState.zonas.filter((item) => item.activo).forEach((item) => rrOpcion(zona, item.id, item.nombre));
    vendedor.replaceChildren();
    rrState.vendedores.forEach((item) => rrOpcion(vendedor, item.id, item.nombre));
    rrDias(rrEl("rutas-editar-dia"));
}

function rrRellenarSelectores() {
    const zona = rrEl("rutas-ruta-zona");
    const zonaActual = zona.value;
    zona.replaceChildren();
    rrState.zonas.filter((item) => item.activo).forEach((item) => rrOpcion(zona, item.id, item.nombre));
    zona.value = zonaActual;
    const zonaClientes = rrEl("rutas-clientes-zona");
    const rutaClientes = rrEl("rutas-clientes-ruta");
    const vendedorClientes = rrEl("rutas-clientes-vendedor");
    const diaClientes = rrEl("rutas-clientes-dia");
    if (zonaClientes && rutaClientes && vendedorClientes && diaClientes) {
        const zonaActualClientes = rrState.zonaId || zonaClientes.value;
        const rutaActualClientes = rrState.rutaId || rutaClientes.value;
        const vendedorActualClientes = rrState.vendedorId || vendedorClientes.value;
        const diaActualClientes = rrState.dia || diaClientes.value;
        zonaClientes.replaceChildren(); rrOpcion(zonaClientes, "", "Todas");
        rrState.zonas.filter((item) => item.activo).forEach((item) => rrOpcion(zonaClientes, item.id, item.nombre));
        zonaClientes.value = rrState.zonas.some((item) => item.activo && String(item.id) === String(zonaActualClientes)) ? String(zonaActualClientes) : "";
        rutaClientes.replaceChildren(); rrOpcion(rutaClientes, "", "Todas");
        rrState.rutas.filter((item) => item.activo && (!zonaClientes.value || String(item.zona.id) === String(zonaClientes.value))).forEach((item) => rrOpcion(rutaClientes, item.id, `${item.zona.nombre} · ${item.nombre}`));
        rutaClientes.value = [...rutaClientes.options].some((item) => item.value === String(rutaActualClientes)) ? String(rutaActualClientes) : "";
        vendedorClientes.replaceChildren(); rrOpcion(vendedorClientes, "", "Todos");
        rrState.vendedores.forEach((item) => rrOpcion(vendedorClientes, item.id, item.nombre));
        vendedorClientes.value = rrState.vendedores.some((item) => String(item.id) === String(vendedorActualClientes)) ? String(vendedorActualClientes) : "";
        diaClientes.value = [...diaClientes.options].some((item) => item.value === diaActualClientes) ? diaActualClientes : "";
    }
    const rutaVendedor = rrEl("rutas-rv-ruta");
    const vendedorRuta = rrEl("rutas-rv-vendedor");
    const diaRuta = rrEl("rutas-rv-dia");
    if (rutaVendedor && vendedorRuta && diaRuta) {
        const rutaVendedorActual = rutaVendedor.value;
        rutaVendedor.replaceChildren();
        rrOpcion(rutaVendedor, "", "Selecciona una ruta");
        rrState.rutas.filter((item) => item.activo).forEach((item) => rrOpcion(rutaVendedor, item.id, `${item.zona.nombre} · ${item.nombre}`));
        rutaVendedor.value = rrState.rutas.some((item) => String(item.id) === String(rutaVendedorActual)) ? String(rutaVendedorActual) : "";
        vendedorRuta.replaceChildren();
        rrOpcion(vendedorRuta, "", "Selecciona un vendedor");
        rrState.vendedores.forEach((item) => rrOpcion(vendedorRuta, item.id, item.nombre));
        diaRuta.replaceChildren();
        ["LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES", "SABADO", "DOMINGO"].forEach((dia) => rrOpcion(diaRuta, dia, dia));
        if (rrState.diaPendiente) { diaRuta.value = rrState.diaPendiente; rrState.diaPendiente = ""; }
    }
}

function rrRenderSemana(datos) {
    const contenedor = rrEl("rutas-semana-grid");
    contenedor.replaceChildren();
    (datos.dias || []).forEach((dia) => {
        const tarjeta = document.createElement("article");
        tarjeta.className = "rutas-dia-card";
        const encabezado = document.createElement("div");
        encabezado.className = "rutas-dia-encabezado";
        const titulo = document.createElement("h3"); titulo.textContent = dia.dia;
        encabezado.appendChild(titulo);
        encabezado.appendChild(rrBoton("Agregar ruta", "btn btn-sm btn-outline-primary", () => rrIrAConfigurarRuta(dia.dia)));
        tarjeta.appendChild(encabezado);
        const zonas = dia.zonas || [];
        if (!zonas.length) {
            const vacio = document.createElement("p"); vacio.className = "rutas-vacio rutas-vacio-dia"; vacio.textContent = "Sin rutas activas"; tarjeta.appendChild(vacio);
        } else {
            zonas.forEach((zona) => {
                const zonaNodo = document.createElement("div"); zonaNodo.className = "rutas-semana-zona";
                const zonaTitulo = document.createElement("strong"); zonaTitulo.textContent = zona.nombre; zonaNodo.appendChild(zonaTitulo);
                (zona.rutas || []).forEach((ruta) => {
                    const rutaNodo = document.createElement("div"); rutaNodo.className = "rutas-semana-ruta";
                    const nombre = document.createElement("span"); nombre.textContent = `${ruta.nombre} · ${ruta.punto_desde} → ${ruta.punto_hasta}`; rutaNodo.appendChild(nombre);
                    (ruta.vendedores || []).forEach((item) => {
                        const meta = document.createElement("small"); meta.textContent = `${item.vendedor} · ${item.clientes} cliente${item.clientes === 1 ? "" : "s"}`; rutaNodo.appendChild(meta);
                    });
                    zonaNodo.appendChild(rutaNodo);
                });
                tarjeta.appendChild(zonaNodo);
            });
        }
        contenedor.appendChild(tarjeta);
    });
}

function rrRenderConfiguracion() {
    rrRenderZonas();
    const cuerpo = rrEl("rutas-config-cuerpo");
    cuerpo.replaceChildren();
    const rutas = rrState.rutas.filter((item) => rrState.mostrarInactivos || item.activo);
    rrEl("rutas-config-vacio").classList.toggle("d-none", rutas.length > 0);
    rutas.forEach((ruta) => {
        const fila = document.createElement("tr");
        if (!ruta.activo) fila.className = "rutas-item-inactivo";
        fila.append(rrCelda(ruta.zona.nombre), rrCelda(ruta.nombre), rrCelda(`${ruta.punto_desde} → ${ruta.punto_hasta}`));
        const vendedores = document.createElement("td");
        (ruta.vendedores || []).filter((item) => rrState.mostrarInactivos || item.activo).forEach((item) => {
            const chip = document.createElement("div"); chip.className = "rutas-vendedor-chip";
            const texto = document.createElement("span"); texto.textContent = `${item.vendedor} · ${item.dia_visita} · ${item.clientes} cliente${item.clientes === 1 ? "" : "s"}`; chip.appendChild(texto);
            if (item.activo) {
                chip.appendChild(rrBoton("Editar", "rutas-chip-accion", () => rrEditarVendedor(ruta, item)));
                chip.appendChild(rrBoton("Desactivar", "rutas-chip-accion rutas-chip-peligro", () => rrDesactivarVendedor(ruta.id, item.id)));
            } else {
                chip.appendChild(rrBoton("Reactivar", "rutas-chip-accion rutas-chip-ok", () => rrReactivarVendedor(ruta, item)));
            }
            vendedores.appendChild(chip);
        });
        if (ruta.activo) {
            const agregar = rrBoton("Agregar vendedor", "btn btn-sm btn-outline-primary mt-1", () => rrPrepararVendedor(ruta));
            vendedores.appendChild(agregar);
        }
        fila.appendChild(vendedores);
        const estado = document.createElement("td"); estado.appendChild(rrInsignia(ruta.activo ? "Activa" : "Inactiva", ruta.activo)); fila.appendChild(estado);
        const acciones = document.createElement("td"); acciones.className = "text-end";
        if (ruta.activo) {
            acciones.appendChild(rrBoton("Editar", "btn btn-sm btn-outline-primary me-1", () => rrEditarRuta(ruta)));
            acciones.appendChild(rrBoton("Desactivar", "btn btn-sm btn-outline-danger", () => rrCambiarRuta(ruta)));
        } else {
            acciones.appendChild(rrBoton("Reactivar", "btn btn-sm btn-outline-success", () => rrCambiarRuta(ruta)));
        }
        fila.appendChild(acciones); cuerpo.appendChild(fila);
    });
}

function rrRenderZonas() {
    const lista = rrEl("rutas-zonas-lista");
    lista.replaceChildren();
    const zonas = rrState.zonas.filter((item) => rrState.mostrarInactivos || item.activo);
    rrEl("rutas-zonas-vacio").classList.toggle("d-none", zonas.length > 0);
    zonas.forEach((zona) => {
        const tarjeta = document.createElement("article"); tarjeta.className = `rutas-zona-item ${zona.activo ? "" : "rutas-item-inactivo"}`;
        const texto = document.createElement("div"); const nombre = document.createElement("strong"); nombre.textContent = zona.nombre; texto.appendChild(nombre); texto.appendChild(rrInsignia(zona.activo ? "Activa" : "Inactiva", zona.activo));
        const acciones = document.createElement("div"); acciones.className = "rutas-zona-acciones";
        if (zona.activo) {
            acciones.appendChild(rrBoton("Editar", "btn btn-sm btn-outline-primary", () => rrEditarZona(zona)));
            acciones.appendChild(rrBoton("Desactivar", "btn btn-sm btn-outline-danger", () => rrCambiarZona(zona)));
        } else {
            acciones.appendChild(rrBoton("Reactivar", "btn btn-sm btn-outline-success", () => rrCambiarZona(zona)));
        }
        tarjeta.append(texto, acciones); lista.appendChild(tarjeta);
    });
}

function rrRenderClientes(clientes) {
    const cuerpo = rrEl("rutas-clientes-cuerpo"); cuerpo.replaceChildren();
    rrEl("rutas-clientes-vacio").classList.toggle("d-none", clientes.length > 0);
    rrEl("rutas-clientes-total").textContent = `${clientes.length} cliente${clientes.length === 1 ? "" : "s"}`;
    clientes.forEach((cliente) => {
        const fila = document.createElement("tr");
        fila.append(
            rrCelda(cliente.nombre_negocio),
            rrCelda(cliente.zona),
            rrCelda(cliente.ruta),
            rrCelda(cliente.vendedor?.nombre),
            rrCelda(cliente.dia_visita),
            rrCelda(cliente.activo ? "Activo" : "Desactivado"),
        );
        cuerpo.appendChild(fila);
    });
}

async function rrCargarSemana() { rrRenderSemana(await rrFetchJson("/api/rutas/semana", {}, "No se pudo cargar la semana.")); }
async function rrCargarClientes() {
    const vendedor = rrEl("rutas-clientes-vendedor").value;
    const dia = rrEl("rutas-clientes-dia").value;
    const rutaId = rrEl("rutas-clientes-ruta").value;
    const rutas = rrState.rutas.filter((ruta) => ruta.activo && (!rutaId || String(ruta.id) === String(rutaId)) && (!rrEl("rutas-clientes-zona").value || String(ruta.zona.id) === String(rrEl("rutas-clientes-zona").value)));
    const respuestas = await Promise.all(rutas.map((ruta) => {
        const params = vendedor ? `?vendedor_id=${encodeURIComponent(vendedor)}` : "";
        return rrFetchJson(`/api/rutas/${ruta.id}/clientes${params}`, {}, "No se pudieron cargar los clientes de la ruta.").then((datos) => ({ruta, datos}));
    }));
    const clientes = [];
    const vistos = new Set();
    respuestas.forEach(({ruta, datos}) => (datos.clientes || []).forEach((cliente) => {
        if (dia && cliente.dia_visita !== dia) return;
        const clave = String(cliente.id);
        if (vistos.has(clave)) return;
        vistos.add(clave);
        clientes.push({...cliente, zona: ruta.zona.nombre, ruta: ruta.nombre});
    }));
    clientes.sort((a, b) => String(a.nombre_negocio || "").localeCompare(String(b.nombre_negocio || "")));
    rrRenderClientes(clientes);
}

async function rrCargarTodo() {
    rrLimpiarMensajes(); rrCargando(true);
    try {
        const [zonas, rutas, vendedores] = await Promise.all([
            rrFetchJson("/api/rutas/zonas", {}, "No se pudieron cargar las zonas."),
            rrFetchJson("/api/rutas", {}, "No se pudieron cargar las rutas."),
            rrFetchJson("/api/vendedores?estado=activo", {}, "No se pudieron cargar los vendedores."),
        ]);
        rrState.zonas = zonas; rrState.rutas = rutas; rrState.vendedores = vendedores;
        rrRellenarSelectores(); rrRenderConfiguracion(); await Promise.all([rrCargarSemana(), rrCargarClientes()]);
    } catch (error) { rrError(error.message); }
    finally { rrCargando(false); }
}

function rrIrAConfigurarRuta(dia) {
    rrActivarTab("configuracion");
    rrState.diaPendiente = dia;
    rrEl("rutas-ruta-nombre").focus();
}

function rrAbrirEdicion(tipo, datos) {
    rrRellenarEdicionSelectores();
    rrEl("rutas-editar-tipo").value = tipo;
    rrEl("rutas-editar-id").value = tipo === "vendedor" ? `${datos.ruta_id}:${datos.id}` : datos.id;
    rrEl("rutas-editar-error").classList.add("d-none");
    const esZona = tipo === "zona";
    rrEl("rutas-modal-editar-titulo").textContent = esZona ? "Editar zona" : tipo === "ruta" ? "Editar ruta" : datos.activo ? "Editar vendedor y día" : "Reactivar vendedor y día";
    rrEl("rutas-editar-nombre-wrap").classList.toggle("d-none", tipo === "vendedor");
    rrEl("rutas-editar-zona-wrap").classList.toggle("d-none", tipo !== "ruta");
    rrEl("rutas-editar-trayecto-wrap").classList.toggle("d-none", tipo !== "ruta");
    rrEl("rutas-editar-vendedor-wrap").classList.toggle("d-none", tipo !== "vendedor");
    rrEl("rutas-editar-dia-wrap").classList.toggle("d-none", tipo !== "vendedor");
    if (tipo === "zona") rrEl("rutas-editar-nombre").value = datos.nombre;
    if (tipo === "ruta") {
        rrEl("rutas-editar-nombre").value = datos.nombre; rrEl("rutas-editar-zona").value = String(datos.zona.id);
        rrEl("rutas-editar-desde").value = datos.punto_desde; rrEl("rutas-editar-hasta").value = datos.punto_hasta;
    }
    if (tipo === "vendedor") { rrEl("rutas-editar-vendedor").value = String(datos.vendedor_id); rrEl("rutas-editar-dia").value = datos.dia_visita; }
    rrModal()?.show();
}

function rrEditarZona(zona) { rrAbrirEdicion("zona", zona); }
function rrEditarRuta(ruta) { rrAbrirEdicion("ruta", ruta); }
function rrEditarVendedor(ruta, vendedor) { rrAbrirEdicion("vendedor", {...vendedor, ruta_id: ruta.id}); }
function rrReactivarVendedor(ruta, vendedor) { rrAbrirEdicion("vendedor", {...vendedor, ruta_id: ruta.id}); }

async function rrGuardarEdicion(evento) {
    evento.preventDefault();
    const tipo = rrEl("rutas-editar-tipo").value;
    const id = rrEl("rutas-editar-id").value;
    const boton = rrEl("rutas-btn-guardar-edicion");
    const error = rrEl("rutas-editar-error");
    error.classList.add("d-none"); boton.disabled = true;
    try {
        let url; let payload;
        if (tipo === "zona") { url = `/api/rutas/zonas/${id}`; payload = {nombre: rrEl("rutas-editar-nombre").value.trim()}; }
        else if (tipo === "ruta") { url = `/api/rutas/${id}`; payload = {zona_id: Number(rrEl("rutas-editar-zona").value), nombre: rrEl("rutas-editar-nombre").value.trim(), punto_desde: rrEl("rutas-editar-desde").value.trim(), punto_hasta: rrEl("rutas-editar-hasta").value.trim()}; }
        else { url = `/api/rutas/${id.split(":")[0]}/vendedores/${id.split(":")[1]}`; payload = {vendedor_id: Number(rrEl("rutas-editar-vendedor").value), dia_visita: rrEl("rutas-editar-dia").value, activo: true}; }
        if ((tipo === "zona" || tipo === "ruta") && !payload.nombre) throw new Error("El nombre es obligatorio.");
        await rrFetchJson(url, {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)}, "No se pudieron guardar los cambios.");
        rrModal()?.hide(); rrAviso("Cambios guardados correctamente."); await rrCargarTodo();
    } catch (errorCarga) { error.textContent = errorCarga.message; error.classList.remove("d-none"); }
    finally { boton.disabled = false; }
}

async function rrCambiarZona(zona) {
    const accion = zona.activo ? "desactivar" : "reactivar";
    if (!window.confirm(zona.activo ? `¿Desactivar la zona ${zona.nombre}? No se podrán crear nuevas rutas allí.` : `¿Reactivar la zona ${zona.nombre}?`)) return;
    try { await rrFetchJson(`/api/rutas/zonas/${zona.id}`, {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({activo: !zona.activo})}, `No se pudo ${accion} la zona.`); rrAviso(`Zona ${zona.activo ? "desactivada" : "reactivada"}.`); await rrCargarTodo(); }
    catch (error) { rrError(error.message); }
}

async function rrGuardarZona(evento) {
    evento.preventDefault(); const formulario = evento.currentTarget; const boton = formulario.querySelector("button[type=submit]"); boton.disabled = true;
    try { const nombre = rrEl("rutas-zona-nombre").value.trim(); if (!nombre) throw new Error("Escribe el nombre de la zona."); await rrFetchJson("/api/rutas/zonas", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({nombre})}, "No se pudo crear la zona."); formulario.reset(); rrAviso("Zona creada correctamente."); await rrCargarTodo(); }
    catch (error) { rrError(error.message); } finally { boton.disabled = false; }
}

async function rrGuardarRuta(evento) {
    evento.preventDefault(); const formulario = evento.currentTarget; const boton = formulario.querySelector("button[type=submit]"); boton.disabled = true;
    try {
        const payload = {zona_id: Number(rrEl("rutas-ruta-zona").value), nombre: rrEl("rutas-ruta-nombre").value.trim(), punto_desde: rrEl("rutas-ruta-desde").value.trim(), punto_hasta: rrEl("rutas-ruta-hasta").value.trim()};
        if (!payload.zona_id || !payload.nombre || !payload.punto_desde || !payload.punto_hasta) throw new Error("Completa todos los campos de la ruta.");
        await rrFetchJson("/api/rutas", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)}, "No se pudo crear la ruta."); formulario.reset(); rrAviso("Ruta creada correctamente."); await rrCargarTodo();
    } catch (error) { rrError(error.message); } finally { boton.disabled = false; }
}

async function rrCambiarRuta(ruta) {
    if (!window.confirm(ruta.activo ? `¿Desactivar la ruta ${ruta.nombre}? Sus clientes deben retirarse primero.` : `¿Reactivar la ruta ${ruta.nombre}?`)) return;
    try { await rrFetchJson(`/api/rutas/${ruta.id}`, {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({activo: !ruta.activo})}, "No se pudo cambiar el estado de la ruta."); rrAviso("Estado de la ruta actualizado."); await rrCargarTodo(); }
    catch (error) { rrError(error.message); }
}

function rrPrepararVendedor(ruta) {
    rrActivarTab("configuracion");
    rrEl("rutas-rv-ruta").value = String(ruta.id);
    rrEl("rutas-rv-vendedor").focus();
}

async function rrGuardarVendedor(evento) {
    evento.preventDefault();
    const formulario = evento.currentTarget;
    const boton = formulario.querySelector("button[type=submit]");
    boton.disabled = true;
    try {
        const rutaId = Number(rrEl("rutas-rv-ruta").value);
        const vendedorId = Number(rrEl("rutas-rv-vendedor").value);
        const dia = rrEl("rutas-rv-dia").value;
        if (!rutaId || !vendedorId || !dia) throw new Error("Selecciona la ruta, el vendedor y el día.");
        await rrFetchJson(`/api/rutas/${rutaId}/vendedores`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({vendedor_id: vendedorId, dia_visita: dia})}, "No se pudo agregar el vendedor.");
        rrAviso("Vendedor agregado a la ruta.");
        formulario.reset();
        await rrCargarTodo();
    } catch (error) { rrError(error.message); } finally { boton.disabled = false; }
}

async function rrDesactivarVendedor(rutaId, asignacionId) {
    if (!window.confirm("¿Desactivar este vendedor-día? Los clientes asignados deben retirarse primero.")) return;
    try { await rrFetchJson(`/api/rutas/${rutaId}/vendedores/${asignacionId}`, {method: "DELETE"}, "No se pudo desactivar la asignación."); rrAviso("Asignación desactivada."); await rrCargarTodo(); }
    catch (error) { rrError(error.message); }
}

function rrActivarTab(tab) {
    document.querySelectorAll("[data-rutas-tab]").forEach((boton) => { const activo = boton.dataset.rutasTab === tab; boton.classList.toggle("active", activo); boton.setAttribute("aria-selected", String(activo)); });
    document.querySelectorAll("[data-rutas-panel]").forEach((panel) => panel.classList.toggle("d-none", panel.dataset.rutasPanel !== tab));
    if (window.history.replaceState) window.history.replaceState(null, "", `#${tab}`);
}

document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-rutas-tab]").forEach((boton) => boton.addEventListener("click", () => rrActivarTab(boton.dataset.rutasTab)));
    rrEl("rutas-form-zona").addEventListener("submit", rrGuardarZona);
    rrEl("rutas-form-ruta").addEventListener("submit", rrGuardarRuta);
    rrEl("rutas-form-vendedor").addEventListener("submit", rrGuardarVendedor);
    rrEl("rutas-form-editar").addEventListener("submit", rrGuardarEdicion);
    rrEl("rutas-semana-recargar").addEventListener("click", rrCargarSemana);
    rrEl("rutas-clientes-recargar").addEventListener("click", rrCargarClientes);
    rrEl("rutas-clientes-zona").addEventListener("change", () => { rrState.zonaId = rrEl("rutas-clientes-zona").value; rrState.rutaId = ""; rrRellenarSelectores(); rrCargarClientes().catch((error) => rrError(error.message)); });
    rrEl("rutas-clientes-ruta").addEventListener("change", () => { rrState.rutaId = rrEl("rutas-clientes-ruta").value; rrCargarClientes().catch((error) => rrError(error.message)); });
    rrEl("rutas-clientes-vendedor").addEventListener("change", () => { rrState.vendedorId = rrEl("rutas-clientes-vendedor").value; rrCargarClientes().catch((error) => rrError(error.message)); });
    rrEl("rutas-clientes-dia").addEventListener("change", () => { rrState.dia = rrEl("rutas-clientes-dia").value; rrCargarClientes().catch((error) => rrError(error.message)); });
    rrEl("rutas-mostrar-inactivos").addEventListener("change", (evento) => { rrState.mostrarInactivos = evento.target.checked; rrRenderConfiguracion(); });
    const inicial = window.location.hash.slice(1); rrActivarTab(["semana", "configuracion", "clientes"].includes(inicial) ? inicial : "semana");
    rrCargarTodo();
});
