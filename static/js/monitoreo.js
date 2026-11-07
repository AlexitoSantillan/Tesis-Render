"use strict";

const MONITOREO_HORA_INICIO = 7 * 60 + 30;
const MONITOREO_HORA_FIN = 17 * 60 + 30;
const MONITOREO_DIAS = new Set([1, 2, 3, 4, 5, 6]);

let tokenMonitoreo = null;
let expiraMonitoreo = 0;
let temporizadorMonitoreo = null;
let temporizadorBloqueo = null;
let intervaloEnVivo = null;
let mapaMonitoreo = null;
let capasMonitoreo = new Map();
let vendedoresEnVivo = [];
let vendedorRecorridoId = null;
let mapaRecorrido = null;
let paginaAccesos = 1;
let modalRecorrido;
let modalCambiarClave;
let modalAccesos;

function elemento(id) { return document.getElementById(id); }

function crearElemento(tipo, texto = "", clase = "") {
    const nodo = document.createElement(tipo);
    if (clase) nodo.className = clase;
    if (texto !== null && texto !== undefined) nodo.textContent = texto;
    return nodo;
}

function mensajeDesdeRespuesta(respuesta, predeterminado) {
    return respuesta.json().then((datos) => datos.mensaje || predeterminado).catch(() => predeterminado);
}

function mostrarMensaje(texto, tipo = "danger") {
    const nodo = elemento("monitoreo-mensaje");
    nodo.className = `alert alert-${tipo}`;
    nodo.textContent = texto;
}

function ocultarMensaje() { elemento("monitoreo-mensaje").classList.add("d-none"); }

function politicaClave(clave) {
    return typeof clave === "string" && clave.length >= 12
        && /[A-Z]/.test(clave) && /[a-z]/.test(clave)
        && /[0-9]/.test(clave) && /[^A-Za-z0-9]/.test(clave);
}

function partesLima() {
    const partes = new Intl.DateTimeFormat("en-US", {
        timeZone: "America/Lima", weekday: "short", hour: "2-digit", minute: "2-digit", hour12: false,
    }).formatToParts(new Date());
    const mapa = Object.fromEntries(partes.map((parte) => [parte.type, parte.value]));
    const dias = {Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6, Sun: 7};
    return {dia: dias[mapa.weekday], minutos: Number(mapa.hour) * 60 + Number(mapa.minute)};
}

function horarioAbierto() {
    const partes = partesLima();
    return MONITOREO_DIAS.has(partes.dia)
        && partes.minutos >= MONITOREO_HORA_INICIO
        && partes.minutos <= MONITOREO_HORA_FIN;
}

function limpiarCamposClave() {
    ["monitoreo-password-login", "monitoreo-clave-nueva", "monitoreo-clave-confirmar", "monitoreo-clave", "clave-actual-monitoreo", "clave-nueva-monitoreo", "clave-nueva-confirmar-monitoreo"].forEach((id) => {
        const campo = elemento(id);
        if (campo) campo.value = "";
    });
}

function ocultarContenidoMonitoreo() {
    elemento("monitoreo-contenido").classList.add("d-none");
    elemento("monitoreo-sesion-restante").classList.add("d-none");
    elemento("monitoreo-bloquear").classList.add("d-none");
    elemento("monitoreo-cambiar-clave").classList.add("d-none");
    elemento("monitoreo-accesos").classList.add("d-none");
    if (intervaloEnVivo) clearInterval(intervaloEnVivo);
    intervaloEnVivo = null;
    if (temporizadorMonitoreo) clearInterval(temporizadorMonitoreo);
    temporizadorMonitoreo = null;
    if (mapaMonitoreo) {
        capasMonitoreo.forEach((capa) => mapaMonitoreo.removeLayer(capa));
        capasMonitoreo.clear();
    }
    vendedoresEnVivo = [];
    elemento("monitoreo-lista-vendedores").replaceChildren();
}

function mostrarBloqueo() {
    ocultarContenidoMonitoreo();
    elemento("monitoreo-configuracion").classList.add("d-none");
    elemento("monitoreo-bloqueo").classList.remove("d-none");
    elemento("monitoreo-no-disponible").classList.add("d-none");
    limpiarCamposClave();
}

function bloquearMonitoreo(mensaje = "Sesión de monitoreo cerrada.") {
    tokenMonitoreo = null;
    expiraMonitoreo = 0;
    if (modalRecorrido) modalRecorrido.hide();
    if (modalAccesos) modalAccesos.hide();
    mostrarBloqueo();
    if (mensaje) mostrarMensaje(mensaje, "info");
}

async function fetchMonitoreo(url, opciones = {}) {
    if (!tokenMonitoreo) return new Response(null, {status: 401});
    const encabezados = new Headers(opciones.headers || {});
    encabezados.set("Authorization", `Bearer ${tokenMonitoreo}`);
    const respuesta = await fetch(url, {...opciones, headers: encabezados});
    if (respuesta.status === 401) bloquearMonitoreo("La sesión de monitoreo expiró. Vuelve a desbloquearla.");
    return respuesta;
}

function iniciarRelojSesion() {
    if (temporizadorMonitoreo) clearInterval(temporizadorMonitoreo);
    temporizadorMonitoreo = setInterval(() => {
        if (!tokenMonitoreo) return;
        if (!horarioAbierto()) {
            bloquearMonitoreo("El horario de monitoreo terminó.");
            return;
        }
        const segundos = Math.max(0, Math.floor((expiraMonitoreo - Date.now()) / 1000));
        const minutos = Math.floor(segundos / 60);
        elemento("monitoreo-sesion-restante").textContent = `Sesión: ${minutos}:${String(segundos % 60).padStart(2, "0")}`;
        if (segundos <= 0) bloquearMonitoreo("La sesión de monitoreo expiró. Vuelve a desbloquearla.");
    }, 1000);
}

function mostrarInterfazDesbloqueada() {
    elemento("monitoreo-configuracion").classList.add("d-none");
    elemento("monitoreo-bloqueo").classList.add("d-none");
    elemento("monitoreo-no-disponible").classList.add("d-none");
    elemento("monitoreo-contenido").classList.remove("d-none");
    ["monitoreo-sesion-restante", "monitoreo-bloquear", "monitoreo-cambiar-clave", "monitoreo-accesos"].forEach((id) => elemento(id).classList.remove("d-none"));
    iniciarRelojSesion();
}

function mostrarFueraDeHorario() {
    tokenMonitoreo = null;
    expiraMonitoreo = 0;
    ocultarContenidoMonitoreo();
    elemento("monitoreo-configuracion").classList.add("d-none");
    elemento("monitoreo-bloqueo").classList.add("d-none");
    elemento("monitoreo-no-disponible").classList.remove("d-none");
}

async function cargarEstadoClave() {
    try {
        const respuesta = await fetchConToken("/api/monitoreo/clave/estado");
        if (!respuesta.ok) throw new Error(await mensajeDesdeRespuesta(respuesta, "No se pudo consultar el estado del monitoreo."));
        const datos = await respuesta.json();
        if (datos.configurada) {
            if (horarioAbierto()) mostrarBloqueo(); else mostrarFueraDeHorario();
        } else {
            ocultarContenidoMonitoreo();
            elemento("monitoreo-bloqueo").classList.add("d-none");
            elemento("monitoreo-no-disponible").classList.add("d-none");
            elemento("monitoreo-configuracion").classList.remove("d-none");
        }
    } catch (error) {
        mostrarMensaje(error.message || "No se pudo consultar el estado del monitoreo.");
    }
}

async function configurarClave(evento) {
    evento.preventDefault();
    const login = elemento("monitoreo-password-login").value;
    const clave = elemento("monitoreo-clave-nueva").value;
    const confirmar = elemento("monitoreo-clave-confirmar").value;
    const boton = elemento("btn-monitoreo-configurar");
    if (!politicaClave(clave)) { mostrarMensaje("La clave debe tener al menos 12 caracteres, mayúscula, minúscula, número y símbolo."); limpiarCamposClave(); return; }
    if (clave !== confirmar) { mostrarMensaje("La confirmación de la clave no coincide."); limpiarCamposClave(); return; }
    boton.disabled = true;
    try {
        const respuesta = await fetchConToken("/api/monitoreo/clave/configurar", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({password_login: login, clave_nueva: clave})});
        if (!respuesta.ok) throw new Error(await mensajeDesdeRespuesta(respuesta, "No se pudo configurar la clave."));
        mostrarMensaje("Clave de monitoreo configurada. Ahora puedes desbloquearla.", "success");
        await cargarEstadoClave();
    } catch (error) { mostrarMensaje(error.message || "No se pudo configurar la clave."); }
    finally { boton.disabled = false; limpiarCamposClave(); }
}

function iniciarCuentaRegresiva(segundos) {
    if (temporizadorBloqueo) clearInterval(temporizadorBloqueo);
    let restante = Number(segundos) || 0;
    const nodo = elemento("monitoreo-cuenta-regresiva");
    nodo.classList.remove("d-none");
    const pintar = () => {
        nodo.textContent = `Desbloqueo bloqueado temporalmente. Reintenta en ${Math.max(0, restante)} segundos.`;
        if (restante <= 0) { clearInterval(temporizadorBloqueo); nodo.classList.add("d-none"); }
        restante -= 1;
    };
    pintar();
    temporizadorBloqueo = setInterval(pintar, 1000);
}

async function desbloquearMonitoreo(evento) {
    evento.preventDefault();
    const clave = elemento("monitoreo-clave").value;
    const boton = elemento("btn-monitoreo-desbloquear");
    boton.disabled = true;
    try {
        const respuesta = await fetchConToken("/api/monitoreo/desbloquear", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({clave})});
        const datos = await respuesta.json().catch(() => ({}));
        if (respuesta.status === 429) { iniciarCuentaRegresiva(datos.reintentar_en_segundos); throw new Error(datos.mensaje || "Desbloqueo temporalmente bloqueado."); }
        if (respuesta.status === 403) { mostrarFueraDeHorario(); throw new Error(datos.mensaje || "Monitoreo no disponible en este horario."); }
        if (!respuesta.ok) throw new Error(datos.mensaje || "La clave de monitoreo no es correcta.");
        tokenMonitoreo = datos.token_monitoreo;
        expiraMonitoreo = Date.now() + Number(datos.expira_en_minutos || 15) * 60 * 1000;
        ocultarMensaje();
        mostrarInterfazDesbloqueada();
        await cargarEnVivo();
        iniciarActualizacionEnVivo();
    } catch (error) { mostrarMensaje(error.message || "No se pudo desbloquear el monitoreo."); }
    finally { boton.disabled = false; limpiarCamposClave(); }
}

function inicializarMapaMonitoreo() {
    if (mapaMonitoreo || !window.L) return;
    mapaMonitoreo = L.map("mapa-monitoreo").setView([-12.0464, -77.0428], 11);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {maxZoom: 19, attribution: "&copy; OpenStreetMap"}).addTo(mapaMonitoreo);
}

function textoHace(valor) {
    if (!valor) return "Sin señal";
    const minutos = Math.max(0, Math.round((Date.now() - new Date(valor).getTime()) / 60000));
    return minutos === 0 ? "ahora" : `hace ${minutos} min`;
}

function renderizarVendedoresEnVivo() {
    inicializarMapaMonitoreo();
    const lista = elemento("monitoreo-lista-vendedores");
    lista.replaceChildren();
    capasMonitoreo.forEach((capa) => mapaMonitoreo.removeLayer(capa));
    capasMonitoreo.clear();
    if (!vendedoresEnVivo.length) elemento("monitoreo-lista-vacia").classList.remove("d-none");
    else elemento("monitoreo-lista-vacia").classList.add("d-none");
    vendedoresEnVivo.forEach((vendedor) => {
        const boton = crearElemento("button", "", "lista-monitoreo-vendedor");
        boton.type = "button";
        boton.dataset.vendedorId = vendedor.vendedor_id;
        boton.setAttribute("aria-label", `Centrar en ${vendedor.vendedor || "vendedor"}`);
        const encabezado = crearElemento("div", "", "d-flex justify-content-between align-items-center gap-2");
        encabezado.append(crearElemento("strong", vendedor.vendedor || "Vendedor"), crearElemento("span", vendedor.estado || "SIN_SENAL", `badge ${vendedor.estado === "ACTIVO" ? "text-bg-success" : "text-bg-secondary"}`));
        boton.appendChild(encabezado);
        boton.appendChild(crearElemento("span", `${textoHace(vendedor.hora)} · Precisión ${vendedor.precision_metros == null ? "—" : `${vendedor.precision_metros} m`}`, "small text-muted d-block"));
        if (vendedor.cliente_cercano) boton.appendChild(crearElemento("span", `${vendedor.cliente_cercano.nombre_negocio}: ${vendedor.cliente_cercano.minutos_acumulados} min`, "small text-teal d-block"));
        boton.addEventListener("click", () => {
            const capa = capasMonitoreo.get(vendedor.vendedor_id);
            if (capa && mapaMonitoreo) mapaMonitoreo.setView(capa.getLatLng(), 16);
        });
        const acciones = crearElemento("div", "", "mt-2 d-flex gap-2");
        const recorrido = crearElemento("span", "Ver recorrido", "btn btn-sm btn-outline-primary");
        recorrido.addEventListener("click", (evento) => { evento.stopPropagation(); abrirRecorrido(vendedor); });
        acciones.appendChild(recorrido);
        boton.appendChild(acciones);
        lista.appendChild(boton);
        if (vendedor.latitud != null && vendedor.longitud != null && mapaMonitoreo) {
            const color = vendedor.estado === "ACTIVO" ? "#198754" : "#6c757d";
            const capa = L.circleMarker([vendedor.latitud, vendedor.longitud], {radius: 9, color, fillColor: color, fillOpacity: .85}).addTo(mapaMonitoreo);
            capa.bindTooltip(vendedor.vendedor || "Vendedor", {permanent: true, direction: "top"});
            capasMonitoreo.set(vendedor.vendedor_id, capa);
        }
    });
}

async function cargarEnVivo() {
    if (!tokenMonitoreo || document.hidden || !horarioAbierto()) return;
    const respuesta = await fetchMonitoreo("/api/monitoreo/vendedores/en-vivo");
    if (respuesta.status === 403) { mostrarFueraDeHorario(); return; }
    if (respuesta.status === 429) { mostrarMensaje(await mensajeDesdeRespuesta(respuesta, "Monitoreo temporalmente bloqueado.")); return; }
    if (!respuesta.ok) { mostrarMensaje(await mensajeDesdeRespuesta(respuesta, "No se pudo cargar el monitoreo en vivo.")); return; }
    vendedoresEnVivo = await respuesta.json();
    renderizarVendedoresEnVivo();
    const ahora = new Date().toLocaleTimeString("es-PE", {hour12: false, timeZone: "America/Lima"});
    elemento("monitoreo-actualizado").textContent = `Actualizado a las ${ahora}`;
}

function iniciarActualizacionEnVivo() {
    if (intervaloEnVivo) clearInterval(intervaloEnVivo);
    intervaloEnVivo = setInterval(cargarEnVivo, 30000);
}

function abrirRecorrido(vendedor) {
    vendedorRecorridoId = vendedor.vendedor_id;
    elemento("titulo-recorrido-monitoreo").textContent = `Recorrido de ${vendedor.vendedor || "vendedor"}`;
    elemento("recorrido-fecha").value = new Intl.DateTimeFormat("en-CA", {timeZone: "America/Lima"}).format(new Date());
    elemento("recorrido-fecha").max = elemento("recorrido-fecha").value;
    elemento("recorrido-error").classList.add("d-none");
    modalRecorrido.show();
    cargarRecorrido();
}

function inicializarMapaRecorrido() {
    if (!mapaRecorrido) {
        mapaRecorrido = L.map("mapa-recorrido-monitoreo").setView([-12.0464, -77.0428], 11);
        L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {maxZoom: 19, attribution: "&copy; OpenStreetMap"}).addTo(mapaRecorrido);
    }
    mapaRecorrido.eachLayer((capa) => { if (!(capa instanceof L.TileLayer)) mapaRecorrido.removeLayer(capa); });
}

async function cargarRecorrido() {
    if (!vendedorRecorridoId) return;
    const fecha = elemento("recorrido-fecha").value;
    const errorNodo = elemento("recorrido-error");
    errorNodo.classList.add("d-none");
    const respuesta = await fetchMonitoreo(`/api/monitoreo/vendedores/${vendedorRecorridoId}/recorrido?fecha=${encodeURIComponent(fecha)}`);
    if (!respuesta.ok) { errorNodo.textContent = await mensajeDesdeRespuesta(respuesta, "No se pudo cargar el recorrido."); errorNodo.classList.remove("d-none"); return; }
    const datos = await respuesta.json();
    inicializarMapaRecorrido();
    const puntos = Array.isArray(datos.puntos) ? datos.puntos : [];
    if (puntos.length) {
        const latlngs = puntos.map((punto) => [punto.latitud, punto.longitud]);
        L.polyline(latlngs, {color: "#0e7c86", weight: 4}).addTo(mapaRecorrido);
        const inicio = L.circleMarker(latlngs[0], {radius: 7, color: "#198754", fillColor: "#198754", fillOpacity: 1}).addTo(mapaRecorrido);
        inicio.bindTooltip(`Inicio: ${puntos[0].hora || "—"}`);
        const fin = L.circleMarker(latlngs[latlngs.length - 1], {radius: 7, color: "#b42318", fillColor: "#b42318", fillOpacity: 1}).addTo(mapaRecorrido);
        fin.bindTooltip(`Fin: ${puntos[puntos.length - 1].hora || "—"}`);
        mapaRecorrido.fitBounds(latlngs, {padding: [20, 20]});
    }
    const visitas = Array.isArray(datos.visitas) ? datos.visitas : [];
    let clientesMarcados = 0;
    const detalles = await Promise.all(visitas.map(async (visita) => {
        if (!visita.cliente_id) return null;
        try {
            const respuestaCliente = await fetchConToken(`/api/clientes/gestion/${visita.cliente_id}`);
            if (!respuestaCliente.ok) return null;
            return await respuestaCliente.json();
        } catch (error) { return null; }
    }));
    detalles.forEach((detalle, indice) => {
        const cliente = detalle && detalle.cliente;
        if (!cliente || cliente.latitud == null || cliente.longitud == null) return;
        const visita = visitas[indice];
        const color = visita.verificacion_gps === "VERIFICADA" ? "#198754" : "#6c757d";
        const marcador = L.circleMarker([cliente.latitud, cliente.longitud], {radius: 7, color, fillColor: color, fillOpacity: .85}).addTo(mapaRecorrido);
        marcador.bindTooltip(cliente.nombre_negocio || `Cliente ${visita.cliente_id}`);
        clientesMarcados += 1;
    });
    elemento("recorrido-resumen").textContent = `${puntos.length} puntos registrados · ${visitas.length} visitas · ${clientesMarcados} clientes ubicados.`;
}

async function cargarAccesos() {
    const respuesta = await fetchMonitoreo(`/api/monitoreo/accesos?pagina=${paginaAccesos}&limite=20`);
    if (!respuesta.ok) { elemento("accesos-monitoreo-error").textContent = await mensajeDesdeRespuesta(respuesta, "No se pudo cargar el registro."); elemento("accesos-monitoreo-error").classList.remove("d-none"); return; }
    const datos = await respuesta.json();
    const cuerpo = elemento("accesos-monitoreo-cuerpo"); cuerpo.replaceChildren();
    (datos.accesos || []).forEach((acceso) => { const fila = document.createElement("tr"); fila.append(crearElemento("td", acceso.creado_en ? new Date(acceso.creado_en).toLocaleString("es-PE", {timeZone: "America/Lima"}) : "—"), crearElemento("td", acceso.usuario || "—"), crearElemento("td", acceso.accion || "—"), crearElemento("td", acceso.ip || "—")); cuerpo.appendChild(fila); });
    elemento("accesos-monitoreo-vacio").classList.toggle("d-none", Boolean(datos.accesos && datos.accesos.length));
    const total = Number(respuesta.headers.get("X-Total-Resultados") || 0);
    const paginas = Math.ceil(total / 20);
    const paginacion = elemento("accesos-monitoreo-paginacion");
    paginacion.replaceChildren();
    for (let numero = 1; numero <= paginas; numero += 1) {
        const li = document.createElement("li");
        li.className = `page-item${numero === paginaAccesos ? " active" : ""}`;
        const boton = crearElemento("button", String(numero), "page-link");
        boton.type = "button";
        boton.addEventListener("click", () => { paginaAccesos = numero; cargarAccesos(); });
        li.appendChild(boton);
        paginacion.appendChild(li);
    }
}

async function guardarCambioClave(evento) {
    evento.preventDefault();
    const actual = elemento("clave-actual-monitoreo").value;
    const nueva = elemento("clave-nueva-monitoreo").value;
    const confirmar = elemento("clave-nueva-confirmar-monitoreo").value;
    const error = elemento("cambiar-clave-error"); error.classList.add("d-none");
    if (!politicaClave(nueva)) { error.textContent = "La clave debe tener al menos 12 caracteres, mayúscula, minúscula, número y símbolo."; error.classList.remove("d-none"); return; }
    if (nueva !== confirmar) { error.textContent = "La confirmación de la clave no coincide."; error.classList.remove("d-none"); return; }
    const boton = elemento("btn-confirmar-cambiar-clave"); boton.disabled = true;
    try {
        const respuesta = await fetchConToken("/api/monitoreo/clave/cambiar", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({clave_actual: actual, clave_nueva: nueva})});
        if (!respuesta.ok) throw new Error(await mensajeDesdeRespuesta(respuesta, "No se pudo cambiar la clave."));
        modalCambiarClave.hide(); bloquearMonitoreo("Clave cambiada. Vuelve a desbloquear el monitoreo.");
    } catch (e) { error.textContent = e.message || "No se pudo cambiar la clave."; error.classList.remove("d-none"); }
    finally { boton.disabled = false; limpiarCamposClave(); }
}

document.addEventListener("DOMContentLoaded", () => {
    modalRecorrido = new bootstrap.Modal(elemento("modal-recorrido-monitoreo"));
    modalCambiarClave = new bootstrap.Modal(elemento("modal-cambiar-clave-monitoreo"));
    modalAccesos = new bootstrap.Modal(elemento("modal-accesos-monitoreo"));
    elemento("form-monitoreo-configurar").addEventListener("submit", configurarClave);
    elemento("form-monitoreo-desbloquear").addEventListener("submit", desbloquearMonitoreo);
    elemento("form-monitoreo-cambiar").addEventListener("submit", guardarCambioClave);
    elemento("monitoreo-bloquear").addEventListener("click", () => bloquearMonitoreo());
    elemento("btn-monitoreo-actualizar").addEventListener("click", cargarEnVivo);
    elemento("btn-cargar-recorrido").addEventListener("click", cargarRecorrido);
    elemento("monitoreo-cambiar-clave").addEventListener("click", () => { elemento("cambiar-clave-error").classList.add("d-none"); limpiarCamposClave(); modalCambiarClave.show(); });
    elemento("monitoreo-accesos").addEventListener("click", () => { paginaAccesos = 1; modalAccesos.show(); cargarAccesos(); });
    document.addEventListener("visibilitychange", () => { if (!document.hidden) cargarEnVivo(); });
    setInterval(() => { if (tokenMonitoreo && !horarioAbierto()) bloquearMonitoreo("El horario de monitoreo terminó."); }, 30000);
    cargarEstadoClave();
});
