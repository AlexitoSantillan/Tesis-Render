"use strict";

let vendedoresCargados = [];
let modalVendedor;
let modalDetalleVendedor;
let modalConfirmarVendedor;
let modalPasswordTemporal;
let accionPendiente = null;
let temporizadorBusqueda;
let temporizadorExito;
let clientesDetalle = [];
let mapaClientesVendedor = null;
let marcadoresClientes = [];
let diaMapaSeleccionado = "";
let diaListaSeleccionado = "";

const DIAS_VISITA = ["LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES", "SABADO", "DOMINGO"];
const COLORES_DIA = {LUNES: "#0e7c86", MARTES: "#f2b705", MIERCOLES: "#1d6fd8", JUEVES: "#8e44ad", VIERNES: "#d35400", SABADO: "#198754", DOMINGO: "#c0392b"};

function crearElemento(etiqueta, texto = "", clases = "") {
    const elemento = document.createElement(etiqueta);
    if (texto !== null && texto !== undefined) elemento.textContent = texto;
    if (clases) elemento.className = clases;
    return elemento;
}

function moneda(valor) {
    return new Intl.NumberFormat("es-PE", {
        style: "currency", currency: "PEN", minimumFractionDigits: 2,
    }).format(Number(valor || 0));
}

function etiquetaTipoVendedor(tipo) {
    return tipo === "MAYORISTA" ? "Mayorista" : "Cobertura";
}

function badgeTipoVendedor(tipo) {
    return crearElemento(
        "span",
        etiquetaTipoVendedor(tipo),
        `badge badge-tipo-vendedor ${tipo === "MAYORISTA" ? "mayorista" : "cobertura"}`,
    );
}

function fechaCorta(valor) {
    if (!valor) return "-";
    const fecha = new Date(valor);
    return Number.isNaN(fecha.getTime()) ? "-" : fecha.toLocaleString("es-PE", {timeZone: "America/Lima"});
}

async function mensajeRespuesta(respuesta, predeterminado) {
    try {
        const datos = await respuesta.json();
        return datos.mensaje || predeterminado;
    } catch (error) {
        return predeterminado;
    }
}

function mostrarError(mensaje, contenedor = "vendedores-error") {
    const elemento = document.getElementById(contenedor);
    elemento.textContent = mensaje;
    elemento.classList.remove("d-none");
}

function ocultarError(contenedor = "vendedores-error") {
    document.getElementById(contenedor).classList.add("d-none");
}

function mostrarExito(mensaje) {
    const elemento = document.getElementById("vendedores-exito");
    clearTimeout(temporizadorExito);
    elemento.textContent = mensaje;
    elemento.classList.remove("d-none");
    temporizadorExito = setTimeout(() => elemento.classList.add("d-none"), 4000);
}

function botonAccion(icono, etiqueta, accion, vendedorId, clase = "btn-outline-secondary") {
    const boton = crearElemento("button", "", `btn btn-sm ${clase}`);
    boton.type = "button";
    boton.dataset.accion = accion;
    boton.dataset.vendedorId = vendedorId;
    boton.setAttribute("aria-label", etiqueta);
    boton.title = etiqueta;
    const iconoElemento = crearElemento("i", "", `bi ${icono}`);
    boton.appendChild(iconoElemento);
    return boton;
}

function actualizarResumen() {
    const activos = vendedoresCargados.filter((vendedor) => vendedor.activo).length;
    const pedidosHoy = vendedoresCargados.reduce(
        (total, vendedor) => total + Number(vendedor.pedidos_hoy || 0), 0,
    );
    const vendido = vendedoresCargados.reduce(
        (total, vendedor) => total + Number(vendedor.total_vendido_mes || 0), 0,
    );
    document.getElementById("resumen-vendedores-activos").textContent = activos;
    document.getElementById("resumen-pedidos-hoy").textContent = pedidosHoy;
    document.getElementById("resumen-vendido-mes").textContent = moneda(vendido);
}

function renderizarVendedores() {
    const cuerpo = document.getElementById("cuerpo-tabla-vendedores");
    cuerpo.replaceChildren();

    vendedoresCargados.forEach((vendedor) => {
        const fila = document.createElement("tr");
        const celdaNombre = document.createElement("td");
        const enlaceNombre = crearElemento("button", vendedor.nombre, "btn btn-link p-0 fw-semibold enlace-vendedor");
        enlaceNombre.type = "button";
        enlaceNombre.dataset.accion = "ver";
        enlaceNombre.dataset.vendedorId = vendedor.id;
        celdaNombre.appendChild(enlaceNombre);
        fila.appendChild(celdaNombre);
        fila.appendChild(crearElemento("td", vendedor.usuario));
        const celdaTipo = document.createElement("td");
        celdaTipo.appendChild(badgeTipoVendedor(vendedor.tipo_vendedor));
        fila.appendChild(celdaTipo);
        fila.appendChild(crearElemento("td", vendedor.clientes_asignados));
        fila.appendChild(crearElemento("td", vendedor.pedidos_hoy));
        fila.appendChild(crearElemento("td", moneda(vendedor.total_vendido_mes)));

        const celdaEstado = document.createElement("td");
        celdaEstado.appendChild(crearElemento(
            "span", vendedor.activo ? "Activo" : "Inactivo",
            vendedor.activo ? "badge text-bg-success" : "badge text-bg-secondary",
        ));
        fila.appendChild(celdaEstado);

        const acciones = crearElemento("td", "", "acciones-vendedores d-flex gap-1");
        acciones.append(
            botonAccion("bi-eye", "Ver detalle", "ver", vendedor.id),
            botonAccion("bi-pencil", "Editar vendedor", "editar", vendedor.id, "btn-outline-primary"),
            botonAccion(
                vendedor.activo ? "bi-person-x" : "bi-person-check",
                vendedor.activo ? "Desactivar vendedor" : "Activar vendedor",
                "estado", vendedor.id,
                vendedor.activo ? "btn-outline-danger" : "btn-outline-success",
            ),
            botonAccion("bi-key", "Restablecer contraseña", "password", vendedor.id, "btn-outline-warning"),
        );
        fila.appendChild(acciones);
        cuerpo.appendChild(fila);
    });

    document.getElementById("vendedores-vacio").classList.toggle(
        "d-none", vendedoresCargados.length !== 0,
    );
    actualizarResumen();
}

async function cargarVendedores() {
    const cargando = document.getElementById("vendedores-cargando");
    const estado = document.getElementById("filtro-estado-vendedores").value;
    const tipo = document.getElementById("filtro-tipo-vendedor").value;
    const buscar = document.getElementById("buscador-vendedores").value.trim();
    cargando.classList.remove("d-none");
    ocultarError();
    try {
        const parametros = new URLSearchParams({estado});
        if (buscar) parametros.set("buscar", buscar);
        const respuesta = await fetchConToken(`/api/vendedores?${parametros}`);
        if (!respuesta.ok) throw new Error(await mensajeRespuesta(respuesta, "No se pudieron cargar los vendedores."));
        const datos = await respuesta.json();
        if (!Array.isArray(datos)) throw new Error("La respuesta de vendedores no tiene el formato esperado.");
        vendedoresCargados = tipo
            ? datos.filter((vendedor) => vendedor.tipo_vendedor === tipo)
            : datos;
        renderizarVendedores();
    } catch (error) {
        vendedoresCargados = [];
        renderizarVendedores();
        mostrarError(error.message || "No se pudieron cargar los vendedores.");
    } finally {
        cargando.classList.add("d-none");
    }
}

function abrirNuevoVendedor() {
    const formulario = document.getElementById("form-vendedor");
    formulario.reset();
    document.getElementById("vendedor-id").value = "";
    document.getElementById("vendedor-tipo").value = "COBERTURA";
    document.getElementById("titulo-modal-vendedor").textContent = "Nuevo vendedor";
    document.getElementById("btn-guardar-vendedor").textContent = "Guardar vendedor";
    ocultarError("vendedor-form-error");
    modalVendedor.show();
}

function abrirEdicionVendedor(vendedor) {
    document.getElementById("vendedor-id").value = vendedor.id;
    document.getElementById("vendedor-nombre").value = vendedor.nombre || "";
    document.getElementById("vendedor-usuario").value = vendedor.usuario || "";
    document.getElementById("vendedor-tipo").value = vendedor.tipo_vendedor || "COBERTURA";
    document.getElementById("titulo-modal-vendedor").textContent = "Editar vendedor";
    document.getElementById("btn-guardar-vendedor").textContent = "Guardar cambios";
    ocultarError("vendedor-form-error");
    modalVendedor.show();
}

function mostrarPasswordTemporal(password) {
    document.getElementById("password-temporal-vendedor").value = password;
    document.getElementById("mensaje-copiar-password").textContent = "";
    modalPasswordTemporal.show();
}

async function guardarVendedor(evento) {
    evento.preventDefault();
    const boton = document.getElementById("btn-guardar-vendedor");
    const vendedorId = document.getElementById("vendedor-id").value;
    const datos = {
        nombre: document.getElementById("vendedor-nombre").value.trim(),
        usuario: document.getElementById("vendedor-usuario").value.trim(),
        tipo_vendedor: document.getElementById("vendedor-tipo").value,
    };
    if (!datos.nombre || !datos.usuario || !["COBERTURA", "MAYORISTA"].includes(datos.tipo_vendedor)) {
        mostrarError("El nombre, el usuario y el tipo de vendedor son obligatorios.", "vendedor-form-error");
        return;
    }
    boton.disabled = true;
    ocultarError("vendedor-form-error");
    try {
        const respuesta = await fetchConToken(
            vendedorId ? `/api/vendedores/${vendedorId}` : "/api/vendedores",
            {
                method: vendedorId ? "PUT" : "POST",
                headers: {"Content-Type": "application/json"},
                body: JSON.stringify(datos),
            },
        );
        const resultado = await respuesta.json().catch(() => ({}));
        if (!respuesta.ok) throw new Error(resultado.mensaje || "No se pudo guardar el vendedor.");
        modalVendedor.hide();
        await cargarVendedores();
        mostrarExito(resultado.mensaje || "Vendedor guardado correctamente.");
        if (resultado.password_temporal) mostrarPasswordTemporal(resultado.password_temporal);
    } catch (error) {
        mostrarError(error.message || "No se pudo guardar el vendedor.", "vendedor-form-error");
    } finally {
        boton.disabled = false;
    }
}

async function verDetalleVendedor(vendedorId) {
    const contenido = document.getElementById("detalle-vendedor-resumen");
    const titulo = document.getElementById("titulo-detalle-vendedor");
    contenido.replaceChildren(crearElemento("p", "Cargando detalle...", "text-muted mb-0"));
    titulo.textContent = "Detalle del vendedor";
    modalDetalleVendedor.show();
    try {
        const respuesta = await fetchConToken(`/api/vendedores/${vendedorId}`);
        if (!respuesta.ok) throw new Error(await mensajeRespuesta(respuesta, "No se pudo cargar el detalle."));
        const vendedor = await respuesta.json();
        contenido.replaceChildren();
        titulo.textContent = vendedor.nombre;
        contenido.append(
            crearElemento("p", `Usuario: ${vendedor.usuario}`, "mb-1"),
            crearElemento("p", `Tipo: ${etiquetaTipoVendedor(vendedor.tipo_vendedor)}`, "mb-1"),
            crearElemento("p", vendedor.activo ? "Estado: Activo" : "Estado: Inactivo", "mb-0"),
        );
        const respuestaClientes = await fetchConToken(`/api/vendedores/${vendedorId}/clientes`);
        if (!respuestaClientes.ok) throw new Error(await mensajeRespuesta(respuestaClientes, "No se pudieron cargar los clientes."));
        const datosClientes = await respuestaClientes.json();
        clientesDetalle = datosClientes.clientes;
        document.getElementById("buscador-clientes-vendedor").value = "";
        diaListaSeleccionado = "";
        diaMapaSeleccionado = "";
        renderizarClientesTodos();
        renderizarClientesPorDia(datosClientes.conteo_por_dia, datosClientes.dia_hoy);
        renderizarControlesMapa(datosClientes.conteo_por_dia, datosClientes.dia_hoy);
        actualizarAvisoSinCoordenadas(datosClientes.clientes_sin_coordenadas);
    } catch (error) {
        contenido.replaceChildren(crearElemento("div", error.message || "No se pudo cargar el detalle.", "alert alert-danger mb-0"));
    }
}

function clienteCoincide(cliente, termino) {
    const normalizar = (valor) => String(valor || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
    const texto = normalizar(termino);
    return !texto || [cliente.nombre_negocio, cliente.direccion, cliente.ruta].some((valor) => normalizar(valor).includes(texto));
}

function botonCliente(cliente) {
    const boton = crearElemento("button", "", "list-group-item list-group-item-action");
    boton.type = "button";
    boton.dataset.clienteId = cliente.asignacion_id;
    boton.append(crearElemento("strong", cliente.nombre_negocio), crearElemento("span", ` · ${cliente.dia_visita}`, "text-muted small"));
    const detalle = [cliente.direccion || cliente.ruta, cliente.telefono].filter(Boolean).join(" · ");
    if (detalle) boton.appendChild(crearElemento("div", detalle, "small text-muted"));
    return boton;
}

function renderizarClientesTodos() {
    const destino = document.getElementById("lista-clientes-vendedor");
    const termino = document.getElementById("buscador-clientes-vendedor").value;
    const clientes = clientesDetalle.filter((cliente) => clienteCoincide(cliente, termino));
    destino.replaceChildren();
    if (!clientes.length) {
        destino.appendChild(crearElemento("p", clientesDetalle.length ? "No hay resultados para la búsqueda." : "Este vendedor no tiene clientes asignados.", "text-muted mb-0"));
        return;
    }
    const lista = crearElemento("div", "", "list-group");
    clientes.forEach((cliente) => lista.appendChild(botonCliente(cliente)));
    destino.appendChild(lista);
}

function crearChipDia(dia, cantidad, activo, accion) {
    const boton = crearElemento("button", `${dia[0] + dia.slice(1).toLowerCase()} (${cantidad})`, `btn btn-sm ${activo ? "btn-vino" : "btn-outline-secondary"}`);
    boton.type = "button";
    boton.dataset.dia = dia;
    boton.dataset.accionDia = accion;
    return boton;
}

function renderizarClientesPorDia(conteos, diaHoy) {
    const chips = document.getElementById("chips-dia-clientes");
    const grupos = document.getElementById("grupos-dia-clientes");
    chips.replaceChildren(); grupos.replaceChildren();
    chips.appendChild(crearChipDia("TODOS", clientesDetalle.length, !diaListaSeleccionado, "lista"));
    DIAS_VISITA.forEach((dia) => chips.appendChild(crearChipDia(dia, conteos[dia] || 0, diaListaSeleccionado === dia, "lista")));
    DIAS_VISITA.filter((dia) => !diaListaSeleccionado || dia === diaListaSeleccionado).forEach((dia) => {
        const columna = crearElemento("div", "", "col-md-6 col-xl-4");
        const tarjeta = crearElemento("article", "", `tarjeta-dia ${dia === diaHoy ? "dia-hoy" : ""}`);
        tarjeta.appendChild(crearElemento("h3", `${dia[0] + dia.slice(1).toLowerCase()} · ${conteos[dia] || 0}`, "h6"));
        const clientes = clientesDetalle.filter((cliente) => cliente.dia_visita === dia);
        if (!clientes.length) tarjeta.appendChild(crearElemento("p", "Sin clientes", "text-muted small mb-0"));
        else { const lista = crearElemento("div", "", "list-group list-group-flush"); clientes.forEach((cliente) => lista.appendChild(botonCliente(cliente))); tarjeta.appendChild(lista); }
        columna.appendChild(tarjeta); grupos.appendChild(columna);
    });
}

function renderizarControlesMapa(conteos, diaHoy) {
    const chips = document.getElementById("chips-mapa-clientes");
    const leyenda = document.getElementById("leyenda-mapa-clientes");
    chips.replaceChildren(); leyenda.replaceChildren();
    chips.appendChild(crearChipDia("TODOS", clientesDetalle.length, !diaMapaSeleccionado, "mapa"));
    DIAS_VISITA.forEach((dia) => { chips.appendChild(crearChipDia(dia, conteos[dia] || 0, diaMapaSeleccionado === dia, "mapa")); leyenda.appendChild(crearElemento("span", `● ${dia[0] + dia.slice(1).toLowerCase()}  `, "me-2")).style.color = COLORES_DIA[dia]; });
    if (diaHoy) leyenda.appendChild(crearElemento("span", `Hoy: ${diaHoy[0] + diaHoy.slice(1).toLowerCase()}`, "text-muted"));
}

function actualizarAvisoSinCoordenadas(cantidad) {
    const aviso = document.getElementById("aviso-clientes-sin-coordenadas");
    const nombres = clientesDetalle.filter((cliente) => cliente.latitud == null || cliente.longitud == null).map((cliente) => cliente.nombre_negocio);
    aviso.textContent = cantidad ? `${cantidad} cliente(s) sin coordenadas: ${nombres.join(", ")}.` : "";
    aviso.classList.toggle("d-none", !cantidad);
}

function iniciarMapaClientes() {
    if (!mapaClientesVendedor) {
        mapaClientesVendedor = L.map("mapa-clientes-vendedor").setView([-9.93, -76.24], 9);
        L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {attribution: "© OpenStreetMap contributors"}).addTo(mapaClientesVendedor);
    }
    mapaClientesVendedor.invalidateSize();
    actualizarMarcadoresMapa();
}

function actualizarMarcadoresMapa() {
    if (!mapaClientesVendedor) return;
    marcadoresClientes.forEach(({marcador}) => marcador.remove()); marcadoresClientes = [];
    const visibles = clientesDetalle.filter((cliente) => (!diaMapaSeleccionado || cliente.dia_visita === diaMapaSeleccionado) && cliente.latitud != null && cliente.longitud != null);
    visibles.forEach((cliente) => {
        const icono = L.divIcon({className: "marcador-dia", html: `<span style="background:${COLORES_DIA[cliente.dia_visita]}"></span>`, iconSize: [18, 18]});
        const marcador = L.marker([cliente.latitud, cliente.longitud], {icon: icono}).addTo(mapaClientesVendedor);
        const popup = document.createElement("div"); popup.appendChild(crearElemento("strong", cliente.nombre_negocio));
        [cliente.direccion, cliente.telefono, cliente.ruta, cliente.dia_visita].filter(Boolean).forEach((valor) => popup.appendChild(crearElemento("div", valor)));
        marcador.bindPopup(popup); marcadoresClientes.push({cliente, marcador});
    });
    if (visibles.length) mapaClientesVendedor.fitBounds(L.latLngBounds(visibles.map((c) => [c.latitud, c.longitud])), {padding: [30, 30], maxZoom: 15});
}

function enfocarCliente(asignacionId) {
    const cliente = clientesDetalle.find((item) => item.asignacion_id === Number(asignacionId));
    const pestanaMapa = document.querySelector('[data-bs-target="#panel-clientes-mapa"]');
    bootstrap.Tab.getOrCreateInstance(pestanaMapa).show();
    if (!cliente || cliente.latitud == null || cliente.longitud == null) { mostrarError("Este cliente no tiene coordenadas registradas."); return; }
    diaMapaSeleccionado = cliente.dia_visita; actualizarMarcadoresMapa();
    const encontrado = marcadoresClientes.find((item) => item.cliente.asignacion_id === cliente.asignacion_id);
    if (encontrado) { mapaClientesVendedor.setView([cliente.latitud, cliente.longitud], 16); encontrado.marcador.openPopup(); }
}

function abrirConfirmacion(vendedor, accion) {
    accionPendiente = {vendedor, accion};
    const texto = accion === "estado"
        ? (vendedor.activo
            ? `¿Desactivar a ${vendedor.nombre}? No podrá iniciar sesión, pero se conservará su historial.`
            : `¿Activar a ${vendedor.nombre}?`)
        : `¿Restablecer la contraseña de ${vendedor.nombre}? La contraseña temporal solo se mostrará una vez.`;
    document.getElementById("texto-confirmar-vendedor").textContent = texto;
    document.getElementById("btn-confirmar-vendedor").textContent = accion === "estado"
        ? (vendedor.activo ? "Desactivar" : "Activar")
        : "Restablecer";
    modalConfirmarVendedor.show();
}

async function confirmarAccion() {
    if (!accionPendiente) return;
    const {vendedor, accion} = accionPendiente;
    const boton = document.getElementById("btn-confirmar-vendedor");
    boton.disabled = true;
    try {
        const esEstado = accion === "estado";
        const respuesta = await fetchConToken(
            esEstado
                ? `/api/vendedores/${vendedor.id}/estado`
                : `/api/vendedores/${vendedor.id}/restablecer-password`,
            {
                method: "PUT",
                headers: {"Content-Type": "application/json"},
                body: esEstado ? JSON.stringify({activo: !vendedor.activo}) : undefined,
            },
        );
        const resultado = await respuesta.json().catch(() => ({}));
        if (!respuesta.ok) throw new Error(resultado.mensaje || "No se pudo completar la acción.");
        modalConfirmarVendedor.hide();
        accionPendiente = null;
        await cargarVendedores();
        mostrarExito(resultado.mensaje || "Acción realizada correctamente.");
        if (resultado.password_temporal) mostrarPasswordTemporal(resultado.password_temporal);
    } catch (error) {
        mostrarError(error.message || "No se pudo completar la acción.");
    } finally {
        boton.disabled = false;
    }
}

async function copiarPasswordTemporal() {
    const password = document.getElementById("password-temporal-vendedor").value;
    const mensaje = document.getElementById("mensaje-copiar-password");
    try {
        await navigator.clipboard.writeText(password);
        mensaje.textContent = "Contraseña copiada al portapapeles.";
    } catch (error) {
        document.getElementById("password-temporal-vendedor").select();
        mensaje.textContent = "Selecciona y copia la contraseña manualmente.";
    }
}

document.addEventListener("DOMContentLoaded", () => {
    modalVendedor = new bootstrap.Modal(document.getElementById("modal-vendedor"));
    modalDetalleVendedor = new bootstrap.Modal(document.getElementById("modal-detalle-vendedor"));
    modalConfirmarVendedor = new bootstrap.Modal(document.getElementById("modal-confirmar-vendedor"));
    modalPasswordTemporal = new bootstrap.Modal(document.getElementById("modal-password-temporal"));

    document.getElementById("btn-nuevo-vendedor").addEventListener("click", abrirNuevoVendedor);
    document.getElementById("form-vendedor").addEventListener("submit", guardarVendedor);
    document.getElementById("filtro-estado-vendedores").addEventListener("change", cargarVendedores);
    document.getElementById("filtro-tipo-vendedor").addEventListener("change", cargarVendedores);
    document.getElementById("buscador-vendedores").addEventListener("input", () => {
        clearTimeout(temporizadorBusqueda);
        temporizadorBusqueda = setTimeout(cargarVendedores, 250);
    });
    document.getElementById("cuerpo-tabla-vendedores").addEventListener("click", (evento) => {
        const boton = evento.target.closest("button[data-vendedor-id]");
        if (!boton) return;
        const vendedor = vendedoresCargados.find((item) => item.id === Number(boton.dataset.vendedorId));
        if (!vendedor) return;
        if (boton.dataset.accion === "ver") verDetalleVendedor(vendedor.id);
        if (boton.dataset.accion === "editar") abrirEdicionVendedor(vendedor);
        if (boton.dataset.accion === "estado" || boton.dataset.accion === "password") {
            abrirConfirmacion(vendedor, boton.dataset.accion);
        }
    });
    document.getElementById("btn-confirmar-vendedor").addEventListener("click", confirmarAccion);
    document.getElementById("btn-copiar-password-vendedor").addEventListener("click", copiarPasswordTemporal);
    document.getElementById("buscador-clientes-vendedor").addEventListener("input", renderizarClientesTodos);
    document.getElementById("contenido-detalle-vendedor").addEventListener("click", (evento) => {
        const cliente = evento.target.closest("button[data-cliente-id]");
        const chip = evento.target.closest("button[data-accion-dia]");
        if (cliente) enfocarCliente(cliente.dataset.clienteId);
        if (chip) {
            if (chip.dataset.accionDia === "lista") {
                diaListaSeleccionado = chip.dataset.dia === "TODOS" ? "" : chip.dataset.dia;
                const conteos = Object.fromEntries(DIAS_VISITA.map((dia) => [dia, new Set(clientesDetalle.filter((c) => c.dia_visita === dia).map((c) => c.cliente_id)).size]));
                renderizarClientesPorDia(conteos, "");
            } else {
                diaMapaSeleccionado = chip.dataset.dia === "TODOS" ? "" : chip.dataset.dia;
                actualizarMarcadoresMapa();
            }
        }
    });
    document.querySelector('[data-bs-target="#panel-clientes-mapa"]').addEventListener("shown.bs.tab", iniciarMapaClientes);
    document.getElementById("modal-detalle-vendedor").addEventListener("shown.bs.modal", () => {
        if (document.getElementById("panel-clientes-mapa").classList.contains("active")) iniciarMapaClientes();
    });
    document.getElementById("modal-detalle-vendedor").addEventListener("hidden.bs.modal", () => {
        if (mapaClientesVendedor) { mapaClientesVendedor.remove(); mapaClientesVendedor = null; marcadoresClientes = []; }
    });
    cargarVendedores();
});
