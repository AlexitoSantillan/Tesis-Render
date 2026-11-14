"use strict";

let productos = [];
let productosParaIngreso = [];
let proveedoresParaIngreso = [];
let catalogoPresentaciones = [];
let panelProducto;
let modalIngreso;
let modalHistorial;
let modalEquivalencias;
let borradorConfirmacion = null;

const ESTADOS = {
    DISPONIBLE: "Disponible",
    STOCK_BAJO: "Stock bajo",
    POR_VENCER: "Por vencer",
    AGOTADO: "Agotado",
    INACTIVO: "Inactivo",
};

function crearElemento(etiqueta, clase, texto) {
    const elemento = document.createElement(etiqueta);
    if (clase) elemento.className = clase;
    if (texto !== undefined && texto !== null) elemento.textContent = texto;
    return elemento;
}

function soles(valor) {
    return new Intl.NumberFormat("es-PE", {style: "currency", currency: "PEN"})
        .format(Number(valor || 0));
}

function fechaLegible(fecha) {
    if (!fecha) return "Sin lote";
    return new Intl.DateTimeFormat("es-PE", {dateStyle: "medium", timeZone: "America/Lima"})
        .format(new Date(`${fecha}T12:00:00Z`));
}

function hoyIso() {
    const partes = new Intl.DateTimeFormat("en-CA", {timeZone: "America/Lima", year: "numeric", month: "2-digit", day: "2-digit"}).formatToParts(new Date());
    const valores = Object.fromEntries(partes.map((parte) => [parte.type, parte.value]));
    return `${valores.year}-${valores.month}-${valores.day}`;
}

function mostrarMensaje(id, mensaje, tipo = "danger") {
    const contenedor = document.getElementById(id);
    contenedor.textContent = mensaje;
    contenedor.className = `alert alert-${tipo}`;
}

function ocultarMensaje(id) {
    const contenedor = document.getElementById(id);
    contenedor.textContent = "";
    contenedor.className = "alert d-none";
}

async function leerRespuesta(respuesta) {
    const datos = await respuesta.json().catch(() => ({}));
    if (!respuesta.ok) {
        throw new Error(datos.mensaje || `No fue posible completar la solicitud (${respuesta.status})`);
    }
    return datos;
}

async function cargarProveedoresIngreso() {
    proveedoresParaIngreso = await leerRespuesta(
        await fetchConToken("/api/proveedores?estado=activos&limite=100")
    );
    const lista = document.getElementById("ingreso-proveedores-list");
    if (!lista) return;
    lista.replaceChildren(new Option("Sin proveedor"));
    proveedoresParaIngreso.forEach((proveedor) => {
        const opcion = new Option(
            `${proveedor.ruc} · ${proveedor.razon_social}`,
            `${proveedor.ruc} · ${proveedor.razon_social}`
        );
        lista.appendChild(opcion);
    });
}

function proveedorSeleccionadoIngreso() {
    const campo = document.getElementById("ingreso-proveedor");
    const oculto = document.getElementById("ingreso-proveedor-id");
    const texto = campo.value.trim();
    if (!texto || texto === "Sin proveedor") {
        oculto.value = "";
        return null;
    }
    const proveedor = proveedoresParaIngreso.find(
        (item) => `${item.ruc} · ${item.razon_social}` === texto
    );
    if (!proveedor) {
        oculto.value = "";
        throw new Error("Selecciona un proveedor activo de la lista o elige Sin proveedor.");
    }
    oculto.value = String(proveedor.id);
    return proveedor;
}

function estadoProducto(producto) {
    return producto.estado || "INACTIVO";
}

function textoStock(producto) {
    let restante = Number(producto.stock_total_base || 0);
    const partes = [];
    const presentaciones = (producto.presentaciones || [])
        .filter((presentacion) => presentacion.activo)
        .sort((uno, dos) => Number(dos.equivalencia) - Number(uno.equivalencia));
    presentaciones.forEach((presentacion) => {
        const equivalencia = Number(presentacion.equivalencia);
        if (equivalencia > 0 && restante >= equivalencia) {
            const cantidad = Math.floor(restante / equivalencia);
            partes.push(`${cantidad} ${presentacion.codigo}`);
            restante %= equivalencia;
        }
    });
    if (!partes.length || restante) {
        partes.push(`${restante} ${(producto.presentacion_base || {}).codigo || "UND"}`);
    }
    return `${partes.join(" + ")} (${Number(producto.stock_total_base || 0)} base)`;
}

function actualizarResumen() {
    const contar = (estado) => productos.filter((producto) => producto.estado === estado).length;
    document.getElementById("resumen-total").textContent = productos.length;
    document.getElementById("resumen-agotados").textContent = contar("AGOTADO");
    document.getElementById("resumen-bajo").textContent = contar("STOCK_BAJO");
    document.getElementById("resumen-vencer").textContent = contar("POR_VENCER");
}

function actualizarCategorias() {
    const select = document.getElementById("filtro-categoria-productos");
    const seleccionada = select.value;
    const categorias = [...new Set(productos.map((producto) => producto.categoria).filter(Boolean))]
        .sort((uno, dos) => uno.localeCompare(dos, "es"));
    select.replaceChildren(new Option("Todas las categorías", ""));
    categorias.forEach((categoria) => select.appendChild(new Option(categoria, categoria)));
    if ([...select.options].some((opcion) => opcion.value === seleccionada)) select.value = seleccionada;
}

function botonAccion(texto, accion, productoId, clase, icono) {
    const boton = crearElemento("button", `btn btn-sm ${clase}`, texto);
    boton.type = "button";
    boton.dataset.accion = accion;
    boton.dataset.productoId = String(productoId);
    const iconoElemento = crearElemento("i", `bi ${icono} me-1`);
    iconoElemento.setAttribute("aria-hidden", "true");
    boton.prepend(iconoElemento);
    return boton;
}

function renderizarProductos() {
    const cuerpo = document.getElementById("tabla-productos-cuerpo");
    cuerpo.replaceChildren();
    if (!productos.length) {
        const fila = document.createElement("tr");
        const celda = crearElemento("td", "text-center text-muted py-5", "Aún no hay productos registrados");
        celda.colSpan = 8;
        fila.appendChild(celda);
        cuerpo.appendChild(fila);
        document.getElementById("productos-conteo").textContent = "0 productos";
        return;
    }
    productos.forEach((producto) => {
        const fila = document.createElement("tr");
        if (estadoProducto(producto) === "AGOTADO") fila.className = "fila-agotada";
        const presentaciones = crearElemento("td");
        (producto.presentaciones || []).filter((p) => p.activo && (p.vendible || p.solo_bonificacion)).forEach((p) => {
            const texto = p.vendible ? `${p.codigo} · ${soles(p.precio)}` : `${p.codigo} · Bonificación`;
            presentaciones.appendChild(crearElemento("span", "chip-presentacion", texto));
        });
        const estado = estadoProducto(producto);
        const estadoCelda = crearElemento("td");
        estadoCelda.appendChild(crearElemento("span", `estado-producto estado-${estado}`, ESTADOS[estado] || estado));
        const acciones = crearElemento("td", "text-end text-nowrap acciones-productos");
        acciones.append(
            botonAccion("Editar", "editar", producto.id, "btn-outline-primary", "bi-pencil"),
            botonAccion(estado === "AGOTADO" ? "Reponer" : "Ingreso", "ingreso", producto.id, estado === "AGOTADO" ? "btn-danger" : "btn-outline-secondary", "bi-box-arrow-in-down")
        );
        fila.append(
            crearElemento("td", "font-monospace small", producto.codigo),
            crearElemento("td", "fw-semibold", producto.nombre),
            crearElemento("td", "", producto.categoria || "—"),
            presentaciones,
            crearElemento("td", "stock-producto", textoStock(producto)),
            crearElemento("td", "fecha-vencimiento", fechaLegible(producto.proximo_vencimiento)),
            estadoCelda,
            acciones,
        );
        cuerpo.appendChild(fila);
    });
    document.getElementById("productos-conteo").textContent = `${productos.length} producto(s) encontrado(s)`;
}

async function cargarProductos() {
    const parametros = new URLSearchParams();
    const estado = document.getElementById("filtro-estado-productos").value;
    const categoria = document.getElementById("filtro-categoria-productos").value;
    const busqueda = document.getElementById("buscador-productos").value.trim();
    if (estado) parametros.set("estado", estado);
    if (categoria) parametros.set("categoria", categoria);
    if (busqueda) parametros.set("busqueda", busqueda);
    try {
        ocultarMensaje("productos-mensaje");
        const respuesta = await fetchConToken(`/api/productos?${parametros.toString()}`);
        productos = await leerRespuesta(respuesta);
        actualizarCategorias();
        actualizarResumen();
        renderizarProductos();
    } catch (error) {
        productos = [];
        renderizarProductos();
        mostrarMensaje("productos-mensaje", error.message, error.message.includes("403") ? "warning" : "danger");
    }
}

async function cargarPresentaciones() {
    if (catalogoPresentaciones.length) return;
    const respuesta = await fetchConToken("/api/presentaciones");
    catalogoPresentaciones = await leerRespuesta(respuesta);
}

function crearSelectPresentacion(valor) {
    const select = crearElemento("select", "form-select form-select-sm presentacion-id");
    select.appendChild(new Option("Selecciona", ""));
    catalogoPresentaciones.forEach((presentacion) => {
        select.appendChild(new Option(`${presentacion.codigo} — ${presentacion.nombre}`, String(presentacion.id)));
    });
    select.value = valor ? String(valor) : "";
    return select;
}

function actualizarOpcionesBase() {
    const select = document.getElementById("unidad-base");
    const anterior = select.value;
    select.replaceChildren(new Option("Selecciona la unidad base", ""));
    document.querySelectorAll(".tarjeta-presentacion").forEach((tarjeta) => {
        const presentacion = tarjeta.querySelector(".presentacion-id");
        if (presentacion.value) select.appendChild(new Option(presentacion.selectedOptions[0].text, presentacion.value));
    });
    if ([...select.options].some((opcion) => opcion.value === anterior)) select.value = anterior;
}

function actualizarVistaPrevia() {
    const destino = document.getElementById("preview-vendedor");
    destino.replaceChildren();
    const nombre = document.getElementById("producto-nombre").value.trim() || "Producto";
    destino.appendChild(crearElemento("div", "fw-semibold mb-2", nombre));
    document.querySelectorAll(".tarjeta-presentacion").forEach((tarjeta) => {
        const select = tarjeta.querySelector(".presentacion-id");
        const vendible = tarjeta.querySelector(".presentacion-vendible").checked;
        const activa = tarjeta.querySelector(".presentacion-activa").checked;
        const precio = tarjeta.querySelector(".presentacion-precio").value;
        if (!select.value || !vendible || !activa) return;
        destino.appendChild(crearElemento("span", "boton-presentacion-preview", `${select.selectedOptions[0].text.split(" — ")[0]} · ${soles(precio)}`));
    });
    if (!destino.children.length) destino.appendChild(crearElemento("small", "text-muted", "Configura presentaciones vendibles para ver la vista previa."));
}

function agregarFilaPresentacion(datos = {}) {
    const tarjeta = crearElemento("article", "tarjeta-presentacion");
    const cabecera = crearElemento("div", "d-flex justify-content-between align-items-center gap-2 mb-2");
    cabecera.appendChild(crearElemento("strong", "small", "Presentación"));
    const eliminar = crearElemento("button", "btn btn-outline-danger btn-sm", "Quitar");
    eliminar.type = "button";
    eliminar.addEventListener("click", () => { tarjeta.remove(); actualizarOpcionesBase(); actualizarVistaPrevia(); });
    cabecera.appendChild(eliminar);
    const fila = crearElemento("div", "row g-2");
    const campo = (etiqueta, control) => { const contenedor = crearElemento("div", "col-md-4"); contenedor.append(crearElemento("label", "form-label small", etiqueta), control); return contenedor; };
    const select = crearSelectPresentacion(datos.presentacion_id);
    const equivalencia = crearElemento("input", "form-control form-control-sm presentacion-equivalencia"); equivalencia.type = "number"; equivalencia.min = "1"; equivalencia.step = "1"; equivalencia.value = datos.equivalencia || "";
    const precio = crearElemento("input", "form-control form-control-sm presentacion-precio"); precio.type = "number"; precio.min = "0"; precio.step = "0.01"; precio.value = datos.precio ?? "";
    const venta = crearElemento("input", "form-check-input presentacion-vendible"); venta.type = "checkbox"; venta.checked = datos.vendible !== false;
    const bonificacion = crearElemento("input", "form-check-input presentacion-bonificacion"); bonificacion.type = "checkbox"; bonificacion.checked = Boolean(datos.solo_bonificacion);
    const activa = crearElemento("input", "form-check-input presentacion-activa"); activa.type = "checkbox"; activa.checked = datos.activo !== false;
    const checks = crearElemento("div", "col-md-12 d-flex flex-wrap gap-3 pt-1");
    [[venta, "Vendible"], [bonificacion, "Solo bonificación"], [activa, "Activa"]].forEach(([control, texto]) => { const etiqueta = crearElemento("label", "form-check form-check-inline mb-0"); etiqueta.append(control, document.createTextNode(` ${texto}`)); checks.appendChild(etiqueta); });
    fila.append(campo("Presentación", select), campo("Equivalencia base", equivalencia), campo("Precio (S/)", precio), checks);
    tarjeta.append(cabecera, fila);
    tarjeta.querySelectorAll("input, select").forEach((control) => control.addEventListener("input", () => { actualizarOpcionesBase(); actualizarVistaPrevia(); }));
    document.getElementById("lista-presentaciones").appendChild(tarjeta);
}

function obtenerPresentacionesFormulario() {
    return [...document.querySelectorAll(".tarjeta-presentacion")].map((tarjeta) => ({
        presentacion_id: Number(tarjeta.querySelector(".presentacion-id").value),
        equivalencia: Number(tarjeta.querySelector(".presentacion-equivalencia").value),
        precio: tarjeta.querySelector(".presentacion-precio").value === "" ? null : Number(tarjeta.querySelector(".presentacion-precio").value),
        vendible: tarjeta.querySelector(".presentacion-vendible").checked,
        solo_bonificacion: tarjeta.querySelector(".presentacion-bonificacion").checked,
        activo: tarjeta.querySelector(".presentacion-activa").checked,
    }));
}

function validarFormularioProducto(presentaciones, baseId) {
    if (!document.getElementById("producto-codigo").value.trim() || !document.getElementById("producto-nombre").value.trim()) return "Código y nombre son obligatorios";
    if (!Number.isInteger(baseId) || baseId <= 0) return "Selecciona una unidad base";
    if (!presentaciones.length || presentaciones.some((p) => !Number.isInteger(p.presentacion_id) || p.presentacion_id <= 0 || !Number.isInteger(p.equivalencia) || p.equivalencia <= 0)) return "Cada presentación requiere una equivalencia entera mayor que 0";
    if (presentaciones.some((p) => p.vendible && (p.precio === null || Number.isNaN(p.precio) || p.precio < 0))) return "Toda presentación vendible requiere un precio válido";
    if (presentaciones.some((p) => p.vendible && p.solo_bonificacion)) return "Una presentación no puede ser vendible y solo bonificación a la vez";
    const base = presentaciones.find((p) => p.presentacion_id === baseId);
    if (!base || !base.activo || base.equivalencia !== 1) return "La unidad base debe estar activa y tener equivalencia 1";
    return null;
}

async function abrirProducto(productoId = null) {
    try {
        await cargarPresentaciones();
        ocultarMensaje("producto-form-error");
        document.getElementById("form-producto").reset();
        document.getElementById("lista-presentaciones").replaceChildren();
        document.getElementById("tabla-lotes").replaceChildren();
        document.getElementById("seccion-lotes-producto").classList.toggle("d-none", !productoId);
        document.getElementById("producto-id").value = productoId || "";
        document.getElementById("titulo-panel-producto").textContent = productoId ? "Editar producto" : "Nuevo producto";
        if (productoId) {
            const producto = await leerRespuesta(await fetchConToken(`/api/productos/${productoId}`));
            const datosLotes = await leerRespuesta(
                await fetchConToken(`/api/productos/${productoId}/lotes`)
            );
            document.getElementById("producto-codigo").value = producto.codigo;
            document.getElementById("producto-nombre").value = producto.nombre;
            document.getElementById("producto-categoria").value = producto.categoria || "";
            document.getElementById("producto-stock-minimo").value = producto.stock_minimo;
            document.getElementById("producto-activo").checked = producto.activo;
            document.getElementById("producto-afectacion-igv").value = producto.afectacion_igv || "10";
            document.getElementById("producto-codigo-sunat").value = producto.codigo_sunat || "";
            producto.presentaciones.forEach(agregarFilaPresentacion);
            actualizarOpcionesBase();
            document.getElementById("unidad-base").value = String(producto.presentacion_base_id);
            renderizarLotes(datosLotes.lotes || producto.lotes || []);
        } else {
            agregarFilaPresentacion({vendible: true, activo: true});
            actualizarOpcionesBase();
        }
        actualizarVistaPrevia();
        panelProducto.show();
    } catch (error) {
        mostrarMensaje("productos-mensaje", error.message);
    }
}

function renderizarLotes(lotes) {
    const cuerpo = document.getElementById("tabla-lotes");
    cuerpo.replaceChildren();
    if (!lotes.length) { const fila = document.createElement("tr"); const celda = crearElemento("td", "text-muted", "Aún no hay lotes."); celda.colSpan = 4; fila.appendChild(celda); cuerpo.appendChild(fila); return; }
    lotes.forEach((lote) => {
        const fila = document.createElement("tr");
        const hoy = new Date(`${hoyIso()}T12:00:00Z`);
        const vencimiento = lote.fecha_vencimiento ? new Date(`${lote.fecha_vencimiento}T12:00:00Z`) : null;
        const vencerPronto = vencimiento && Math.ceil((vencimiento - hoy) / 86400000) <= 30;
        if (vencerPronto) fila.className = "lote-proximo-vencer";
        fila.append(crearElemento("td", "", lote.codigo_lote || `Lote #${lote.id}`), crearElemento("td", "", `${lote.cantidad_actual} base`), crearElemento("td", "", fechaLegible(lote.fecha_vencimiento)), crearElemento("td", "", lote.proveedor || "—"));
        cuerpo.appendChild(fila);
    });
}

function datosProductoFormulario() {
    const presentaciones = obtenerPresentacionesFormulario();
    const baseId = Number(document.getElementById("unidad-base").value);
    const error = validarFormularioProducto(presentaciones, baseId);
    if (error) throw new Error(error);
    return {
        codigo: document.getElementById("producto-codigo").value.trim(), nombre: document.getElementById("producto-nombre").value.trim(), categoria: document.getElementById("producto-categoria").value.trim() || null,
        stock_minimo: Number(document.getElementById("producto-stock-minimo").value), activo: document.getElementById("producto-activo").checked,
        afectacion_igv: document.getElementById("producto-afectacion-igv").value, codigo_sunat: document.getElementById("producto-codigo-sunat").value.trim() || null,
        presentacion_base_id: baseId, presentaciones,
    };
}

async function guardarProducto(confirmar = false) {
    const boton = document.getElementById("btn-guardar-producto");
    try {
        ocultarMensaje("producto-form-error");
        const datos = borradorConfirmacion || datosProductoFormulario();
        if (confirmar) datos.confirmar_cambio_equivalencias = true;
        const productoId = document.getElementById("producto-id").value;
        boton.disabled = true;
        const respuesta = await fetchConToken(productoId ? `/api/productos/${productoId}` : "/api/productos", {method: productoId ? "PUT" : "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(datos)});
        if (respuesta.status === 409 && productoId && !confirmar) {
            const error = await respuesta.json().catch(() => ({}));
            if ((error.mensaje || "").includes("confirma explícitamente el cambio de equivalencias")) {
                borradorConfirmacion = datos;
                modalEquivalencias.show();
                return;
            }
            throw new Error(error.mensaje || "No fue posible actualizar el producto");
        }
        await leerRespuesta(respuesta);
        borradorConfirmacion = null;
        panelProducto.hide();
        mostrarMensaje("productos-mensaje", "Producto guardado correctamente", "success");
        await cargarProductos();
    } catch (error) {
        mostrarMensaje("producto-form-error", error.message);
    } finally { boton.disabled = false; }
}

function opcionesProductos(select, seleccionado = "") {
    select.replaceChildren(new Option("Selecciona un producto", ""));
    productosParaIngreso.forEach((producto) => select.appendChild(new Option(`${producto.codigo} — ${producto.nombre}`, String(producto.id))));
    select.value = seleccionado ? String(seleccionado) : "";
}

function obtenerContenedorLineasIngreso() {
    // Tolera que el navegador conserve temporalmente una plantilla anterior.
    let contenedor = document.getElementById("lineas-ingreso");
    if (contenedor) return contenedor;

    const cuerpoModal = document.querySelector("#modal-ingreso .modal-body");
    if (!cuerpoModal) {
        throw new Error("No se encontró el formulario de registro de ingreso");
    }
    contenedor = crearElemento("div", "vstack gap-3 mt-3");
    contenedor.id = "lineas-ingreso";
    cuerpoModal.appendChild(contenedor);
    return contenedor;
}

function agregarLineaIngreso(productoId = "") {
    const tarjeta = crearElemento("article", "linea-ingreso border rounded p-3");
    const fila = crearElemento("div", "row g-2");
    const producto = crearElemento("select", "form-select ingreso-producto"); opcionesProductos(producto, productoId);
    const cantidad = crearElemento("input", "form-control ingreso-cantidad"); cantidad.type = "number"; cantidad.min = "1"; cantidad.step = "1"; cantidad.disabled = true;
    const vencimiento = crearElemento("input", "form-control ingreso-vencimiento"); vencimiento.type = "date"; vencimiento.min = hoyIso();
    const lote = crearElemento("input", "form-control ingreso-lote"); lote.maxLength = 40;
    const quitar = crearElemento("button", "btn btn-outline-danger btn-sm mt-4", "Quitar"); quitar.type = "button"; quitar.addEventListener("click", () => tarjeta.remove());
    const campo = (texto, control, clase = "col-md-3") => { const contenedor = crearElemento("div", clase); contenedor.append(crearElemento("label", "form-label small", texto), control); return contenedor; };
    fila.append(campo("Producto", producto, "col-md-3"), campo("Cantidad de cajas", cantidad, "col-md-2"), campo("Vencimiento", vencimiento, "col-md-3"), campo("Lote (opcional)", lote, "col-md-3"), campo("", quitar, "col-md-1"));
    tarjeta.appendChild(fila);
    const avisoCaja = crearElemento("div", "alert alert-warning small mt-2 mb-0 d-none ingreso-aviso-caja");
    tarjeta.appendChild(avisoCaja);
    const detalleTecnico = document.createElement("details");
    detalleTecnico.className = "small text-muted mt-2";
    detalleTecnico.appendChild(crearElemento("summary", "", "Detalle técnico"));
    const equivalencia = crearElemento("span", "d-block mt-1", "Selecciona un producto con Caja habilitada.");
    detalleTecnico.appendChild(equivalencia);
    tarjeta.appendChild(detalleTecnico);
    const cargarCajaProducto = () => {
        const seleccionado = productosParaIngreso.find((item) => item.id === Number(producto.value));
        const caja = (seleccionado?.presentaciones || []).find((item) => item.activo && item.codigo === "CJA");
        tarjeta.dataset.presentacionId = caja ? String(caja.presentacion_id) : "";
        cantidad.disabled = !caja;
        if (!caja && producto.value) {
            avisoCaja.textContent = "Este producto no tiene la presentación Caja (CJA) habilitada y no puede registrarse desde este formulario.";
            avisoCaja.classList.remove("d-none");
        } else avisoCaja.classList.add("d-none");
        actualizarComprobacion();
    };
    const actualizarComprobacion = () => {
        const seleccionado = productosParaIngreso.find((item) => item.id === Number(producto.value));
        const caja = (seleccionado?.presentaciones || []).find((item) => item.activo && item.codigo === "CJA");
        const cantidadComercial = Number(cantidad.value);
        if (!caja || !Number.isInteger(cantidadComercial) || cantidadComercial <= 0) {
            equivalencia.textContent = caja ? "Escribe una cantidad de cajas entera y positiva." : "Selecciona un producto con Caja habilitada.";
            return;
        }
        equivalencia.textContent = `${cantidadComercial} ${cantidadComercial === 1 ? "caja" : "cajas"} = ${cantidadComercial * Number(caja.equivalencia)} unidades base`;
    };
    producto.addEventListener("change", cargarCajaProducto);
    cantidad.addEventListener("input", actualizarComprobacion);
    cargarCajaProducto();
    obtenerContenedorLineasIngreso().appendChild(tarjeta);
}

async function abrirIngreso(productoId = "") {
    try {
        ocultarMensaje("ingreso-error");
        document.getElementById("form-ingreso").reset();
        obtenerContenedorLineasIngreso().replaceChildren();
        productosParaIngreso = await leerRespuesta(await fetchConToken("/api/productos"));
        await cargarProveedoresIngreso();
        agregarLineaIngreso(productoId);
        modalIngreso.show();
    } catch (error) {
        mostrarMensaje("productos-mensaje", error.message);
    }
}

async function guardarIngreso() {
    const boton = document.getElementById("btn-guardar-ingreso");
    try {
        ocultarMensaje("ingreso-error");
        const lineas = [...document.querySelectorAll(".linea-ingreso")].map((linea) => ({producto_id: Number(linea.querySelector(".ingreso-producto").value), presentacion_id: Number(linea.dataset.presentacionId), cantidad: Number(linea.querySelector(".ingreso-cantidad").value), fecha_vencimiento: linea.querySelector(".ingreso-vencimiento").value, codigo_lote: linea.querySelector(".ingreso-lote").value.trim() || null}));
        if (!lineas.length) throw new Error("Agrega al menos una línea de ingreso");
        if (lineas.some((linea) => !Number.isInteger(linea.producto_id) || !Number.isInteger(linea.presentacion_id) || !Number.isInteger(linea.cantidad) || linea.cantidad <= 0 || !linea.fecha_vencimiento)) throw new Error("Cada línea requiere producto con Caja habilitada, cantidad de cajas entera positiva y vencimiento");
        const proveedor = proveedorSeleccionadoIngreso();
        boton.disabled = true;
        await leerRespuesta(await fetchConToken("/api/ingresos", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({proveedor: proveedor?.razon_social || null, proveedor_id: proveedor?.id || null, documento_ref: document.getElementById("ingreso-documento").value.trim() || null, observaciones: document.getElementById("ingreso-observaciones").value.trim() || null, lineas})}));
        modalIngreso.hide();
        mostrarMensaje("productos-mensaje", "Ingreso registrado correctamente", "success");
        await cargarProductos();
    } catch (error) { mostrarMensaje("ingreso-error", error.message); } finally { boton.disabled = false; }
}

async function cargarHistorial() {
    try {
        ocultarMensaje("historial-error");
        const parametros = new URLSearchParams();
        const producto = document.getElementById("historial-producto").value;
        const desde = document.getElementById("historial-desde").value;
        const hasta = document.getElementById("historial-hasta").value;
        if (producto) parametros.set("producto_id", producto); if (desde) parametros.set("fecha_desde", desde); if (hasta) parametros.set("fecha_hasta", hasta);
        const ingresos = await leerRespuesta(await fetchConToken(`/api/ingresos?${parametros.toString()}`));
        const cuerpo = document.getElementById("tabla-historial-ingresos");
        if (!cuerpo) throw new Error("No se encontró la tabla del historial de ingresos");
        cuerpo.replaceChildren();
        if (!ingresos.length) { const fila = document.createElement("tr"); const celda = crearElemento("td", "text-center text-muted", "No hay ingresos para los filtros seleccionados."); celda.colSpan = 6; fila.appendChild(celda); cuerpo.appendChild(fila); return; }
        ingresos.forEach((ingreso) => {
            const fila = document.createElement("tr");
            const resumen = crearElemento("td", "");
            (ingreso.resumen_comercial || []).forEach((linea) => {
                resumen.appendChild(crearElemento("div", "", `${linea.producto_nombre}: ${linea.cantidad_comercial?.texto || "—"}`));
                if (linea.cantidad_comercial?.sobrante_interno) resumen.appendChild(crearElemento("small", "text-muted d-block", linea.cantidad_comercial.sobrante_interno));
            });
            if (!resumen.children.length) resumen.textContent = "—";
            fila.append(
                crearElemento("td", "", fechaLegible(ingreso.fecha_ingreso)),
                crearElemento("td", "", ingreso.proveedor || "—"),
                crearElemento("td", "", ingreso.documento_ref || "—"),
                crearElemento("td", "", ingreso.cantidad_lineas ?? "—"),
                resumen,
                crearElemento("td", "", ingreso.usuario_nombre || "—"),
            );
            cuerpo.appendChild(fila);
        });
    } catch (error) { mostrarMensaje("historial-error", error.message); }
}

async function abrirHistorial() {
    if (!productosParaIngreso.length) {
        try {
            productosParaIngreso = await leerRespuesta(await fetchConToken("/api/productos"));
        } catch (error) {
            mostrarMensaje("productos-mensaje", error.message);
            return;
        }
    }
    const select = document.getElementById("historial-producto");
    select.replaceChildren(new Option("Todos los productos", ""));
    productosParaIngreso.forEach((producto) => select.appendChild(new Option(`${producto.codigo} — ${producto.nombre}`, String(producto.id))));
    modalHistorial.show();
    cargarHistorial();
}

document.addEventListener("DOMContentLoaded", async () => {
    panelProducto = new bootstrap.Modal(document.getElementById("panel-producto"));
    modalIngreso = new bootstrap.Modal(document.getElementById("modal-ingreso"));
    modalHistorial = new bootstrap.Modal(document.getElementById("modal-historial-ingresos"));
    modalEquivalencias = new bootstrap.Modal(document.getElementById("modal-confirmar-equivalencias"));
    document.getElementById("btn-nuevo-producto").addEventListener("click", () => abrirProducto());
    document.getElementById("btn-ver-ingresos").addEventListener("click", abrirHistorial);
    document.getElementById("form-producto").addEventListener("submit", (evento) => { evento.preventDefault(); guardarProducto(); });
    document.getElementById("btn-confirmar-equivalencias").addEventListener("click", () => { modalEquivalencias.hide(); guardarProducto(true); });
    document.getElementById("btn-agregar-linea-ingreso").addEventListener("click", () => agregarLineaIngreso());
    document.getElementById("ingreso-proveedor").addEventListener("input", () => { document.getElementById("ingreso-proveedor-id").value = ""; });
    document.getElementById("form-ingreso").addEventListener("submit", (evento) => { evento.preventDefault(); guardarIngreso(); });
    document.getElementById("btn-filtrar-historial").addEventListener("click", cargarHistorial);
    document.getElementById("tabla-productos-cuerpo").addEventListener("click", (evento) => { const boton = evento.target.closest("button[data-accion]"); if (!boton) return; const id = Number(boton.dataset.productoId); if (boton.dataset.accion === "editar") abrirProducto(id); else if (boton.dataset.accion === "ingreso") abrirIngreso(id); });
    let temporizadorBusqueda;
    document.getElementById("buscador-productos").addEventListener("input", () => { clearTimeout(temporizadorBusqueda); temporizadorBusqueda = setTimeout(cargarProductos, 250); });
    document.getElementById("filtro-estado-productos").addEventListener("change", cargarProductos);
    document.getElementById("filtro-categoria-productos").addEventListener("change", cargarProductos);
    await cargarProductos();
});

/* Formulario comercial: conserva el contrato de la API y oculta detalles técnicos. */
let estructuraComercial = [];
let productoEdicionComercial = null;

function enteroComercial(id) {
    const valor = Number(document.getElementById(id).value);
    return Number.isInteger(valor) && valor > 0 ? valor : null;
}

function presentacionPorCodigo(codigo) {
    return catalogoPresentaciones.find((item) => item.codigo === codigo);
}

function opcionesComerciales(select, incluirCaja = false) {
    const anterior = select.value;
    select.replaceChildren(new Option("Selecciona", ""));
    catalogoPresentaciones
        .filter((item) => !item.es_armada && (incluirCaja || item.codigo !== "CJA"))
        .forEach((item) => select.appendChild(new Option(item.nombre, String(item.id))));
    if ([...select.options].some((opcion) => opcion.value === anterior)) select.value = anterior;
}

function obtenerCadenaComercial() {
    const caja = presentacionPorCodigo("CJA");
    const base = catalogoPresentaciones.find((item) => item.id === Number(document.getElementById("empaque-base").value));
    if (!caja || !base) return [];
    const modo = document.querySelector('input[name="estructura-empaque"]:checked').value;
    if (modo === "directo") {
        const porCaja = enteroComercial("directo-por-caja");
        return porCaja ? [{...base, equivalencia: 1}, {...caja, equivalencia: porCaja}] : [];
    }
    const nivelUno = catalogoPresentaciones.find((item) => item.id === Number(document.getElementById("nivel-uno-presentacion").value));
    const porCaja = enteroComercial("nivel-uno-por-caja");
    const porBase = enteroComercial("nivel-uno-por-base");
    if (!nivelUno || !porCaja || !porBase || nivelUno.id === base.id) return [];
    const segundoVisible = !document.getElementById("configuracion-segundo-nivel").classList.contains("d-none");
    if (!segundoVisible) return [{...base, equivalencia: 1}, {...nivelUno, equivalencia: porBase}, {...caja, equivalencia: porBase * porCaja}];
    const nivelDos = catalogoPresentaciones.find((item) => item.id === Number(document.getElementById("nivel-dos-presentacion").value));
    const porCajaDos = enteroComercial("nivel-dos-por-caja");
    const porNivelDos = enteroComercial("nivel-uno-por-nivel-dos");
    if (!nivelDos || !porCajaDos || !porNivelDos || new Set([base.id, nivelUno.id]).has(nivelDos.id)) return [];
    return [{...base, equivalencia: 1}, {...nivelUno, equivalencia: porBase}, {...nivelDos, equivalencia: porBase * porNivelDos}, {...caja, equivalencia: porBase * porNivelDos * porCajaDos}];
}

function estadoVentaGuardado(id) {
    const previo = productoEdicionComercial?.presentaciones?.find((item) => item.presentacion_id === id);
    if (!previo) return "interno";
    if (previo.vendible) return "venta";
    return previo.solo_bonificacion ? "bonificacion" : "interno";
}

function renderizarVentasComerciales() {
    const contenedor = document.getElementById("ventas-presentaciones");
    const anterior = new Map([...contenedor.querySelectorAll("[data-venta-id]")].map((fila) => [Number(fila.dataset.ventaId), {estado: fila.querySelector("select").value, precio: fila.querySelector("input").value}]));
    contenedor.replaceChildren();
    estructuraComercial = obtenerCadenaComercial();
    estructuraComercial.forEach((presentacion) => {
        const fila = crearElemento("div", "venta-comercial rounded border p-3");
        fila.dataset.ventaId = presentacion.id;
        const encabezado = crearElemento("div", "d-flex flex-wrap gap-2 justify-content-between align-items-center");
        encabezado.appendChild(crearElemento("strong", "", presentacion.nombre));
        encabezado.appendChild(crearElemento("small", "text-muted", "Habilitada para pedidos nuevos"));
        const controles = crearElemento("div", "row g-2 mt-1");
        const select = document.createElement("select"); select.className = "form-select estado-venta";
        [["venta", "Se vende"], ["bonificacion", "Solo se entrega como bonificación"], ["interno", "No se vende (solo control interno)"]].forEach(([valor, texto]) => select.appendChild(new Option(texto, valor)));
        const esCaja = presentacion.codigo === "CJA";
        select.value = esCaja ? "venta" : (anterior.get(presentacion.id)?.estado || estadoVentaGuardado(presentacion.id));
        select.disabled = esCaja;
        const precio = document.createElement("input"); precio.type = "number"; precio.min = "0"; precio.step = "0.01"; precio.className = "form-control precio-venta";
        const previo = productoEdicionComercial?.presentaciones?.find((item) => item.presentacion_id === presentacion.id);
        precio.value = anterior.get(presentacion.id)?.precio ?? (previo?.precio ?? "");
        const campoEstado = crearElemento("div", "col-md-6"); campoEstado.append(crearElemento("label", "form-label small", "Disponibilidad"), select);
        const campoPrecio = crearElemento("div", "col-md-6"); campoPrecio.append(crearElemento("label", "form-label small", `Precio de ${presentacion.nombre} (S/)`), precio);
        controles.append(campoEstado, campoPrecio); fila.append(encabezado, controles);
        const actualizar = () => { const venta = select.value === "venta"; precio.disabled = !venta; precio.required = venta; if (venta && presentacion.equivalencia > 1 && precio.value !== "") fila.querySelector(".referencia-unidad")?.replaceWith(crearElemento("small", "referencia-unidad text-muted d-block mt-2", `equivale a ${soles(Number(precio.value) / presentacion.equivalencia)} por unidad`)); actualizarVistaPrevia(); };
        precio.addEventListener("input", actualizar); select.addEventListener("change", actualizar); actualizar(); contenedor.appendChild(fila);
    });
    actualizarComprobacionEmpaque();
}

function actualizarComprobacionEmpaque() {
    estructuraComercial = obtenerCadenaComercial();
    const destino = document.getElementById("comprobacion-empaque");
    if (!estructuraComercial.length) { destino.textContent = "Completa cantidades enteras positivas para comprobar el empaque."; return; }
    destino.textContent = estructuraComercial.slice().reverse().map((item, indice) => `${indice ? item.equivalencia : 1} ${item.nombre.toLowerCase()}${item.equivalencia === 1 ? "" : "s"}`).join(" = ").replace(/^1 caja/i, "1 caja");
}

function actualizarVistaPrevia() {
    const destino = document.getElementById("preview-vendedor");
    destino.replaceChildren();
    destino.appendChild(crearElemento("div", "fw-semibold mb-2", document.getElementById("producto-nombre").value.trim() || "Producto"));
    document.querySelectorAll("[data-venta-id]").forEach((fila) => { const select = fila.querySelector("select"); const precio = fila.querySelector("input"); const p = estructuraComercial.find((item) => item.id === Number(fila.dataset.ventaId)); if (select.value === "venta" && precio.value !== "" && p) destino.appendChild(crearElemento("span", "boton-presentacion-preview", `${p.nombre} ${soles(precio.value)}`)); });
    if (destino.children.length === 1) destino.appendChild(crearElemento("small", "text-muted", "Elige las presentaciones que estarán disponibles para venta."));
}

function configurarFormularioComercial() {
    const base = document.getElementById("empaque-base"); opcionesComerciales(base); opcionesComerciales(document.getElementById("nivel-uno-presentacion")); opcionesComerciales(document.getElementById("nivel-dos-presentacion"));
    const refrescar = () => renderizarVentasComerciales();
    document.querySelectorAll('input[name="estructura-empaque"]').forEach((radio) => radio.addEventListener("change", () => { const intermedio = radio.value === "intermedio"; document.getElementById("campo-directo").classList.toggle("d-none", intermedio); document.getElementById("configuracion-intermedia").classList.toggle("d-none", !intermedio); refrescar(); }));
    ["empaque-base", "directo-por-caja", "nivel-uno-presentacion", "nivel-uno-por-caja", "nivel-uno-por-base", "nivel-dos-presentacion", "nivel-dos-por-caja", "nivel-uno-por-nivel-dos"].forEach((id) => document.getElementById(id).addEventListener("input", refrescar));
    document.getElementById("btn-agregar-segundo-nivel").addEventListener("click", () => { document.getElementById("configuracion-segundo-nivel").classList.remove("d-none"); document.getElementById("btn-agregar-segundo-nivel").classList.add("d-none"); refrescar(); });
    document.getElementById("malla-habilitada").addEventListener("change", (evento) => document.getElementById("configuracion-malla").classList.toggle("d-none", !evento.target.checked));
}

function datosProductoFormulario() {
    const cadena = obtenerCadenaComercial();
    if (!cadena.length) throw new Error("Completa la estructura de empaque con cantidades enteras mayores que 0");
    const caja = cadena.find((item) => item.codigo === "CJA");
    const ventas = [...document.querySelectorAll("[data-venta-id]")].map((fila) => ({id: Number(fila.dataset.ventaId), estado: fila.querySelector("select").value, precio: fila.querySelector("input").value}));
    const presentaciones = cadena.map((item) => { const venta = ventas.find((fila) => fila.id === item.id); return {presentacion_id: item.id, equivalencia: item.equivalencia, precio: venta?.precio === "" || venta?.precio == null ? null : Number(venta.precio), vendible: venta?.estado === "venta", solo_bonificacion: venta?.estado === "bonificacion", activo: true}; });
    if (!caja || !presentaciones.find((item) => item.presentacion_id === caja.id && item.vendible && item.precio > 0)) throw new Error("La caja debe venderse y tener un precio mayor que 0");
    if (document.getElementById("malla-habilitada").checked) { const malla = presentacionPorCodigo("MLL"); const equivalencia = enteroComercial("malla-equivalencia"); const precio = Number(document.getElementById("malla-precio").value); if (!malla || !equivalencia || !Number.isFinite(precio) || precio < 0) throw new Error("Completa la cantidad y el precio de la malla"); presentaciones.push({presentacion_id:malla.id,equivalencia,precio,vendible:true,solo_bonificacion:false,activo:true}); }
    return {codigo:document.getElementById("producto-codigo").value.trim(), nombre:document.getElementById("producto-nombre").value.trim(), categoria:document.getElementById("producto-categoria").value.trim() || null, activo:document.getElementById("producto-activo").checked, afectacion_igv:document.getElementById("producto-afectacion-igv").value, codigo_sunat:document.getElementById("producto-codigo-sunat").value.trim() || null, presentacion_base_id:cadena[0].id, stock_minimo:Number(document.getElementById("stock-minimo-cajas").value || 0) * caja.equivalencia, presentaciones};
}

function textoPreciosComerciales(presentaciones) {
    const vendibles = (presentaciones || []).filter((presentacion) => presentacion.vendible !== false);
    const caja = vendibles.find((presentacion) => presentacion.codigo === "CJA");
    const otras = vendibles.filter((presentacion) => presentacion.codigo !== "CJA");
    const partes = [
        `Mayor ${caja?.precio_mayor == null ? "—" : soles(caja.precio_mayor)}`,
    ];
    if (caja) partes.push(`${caja.nombre} ${soles(caja.precio_menor ?? caja.precio)}`);
    partes.push(...otras.map((presentacion) => `${presentacion.nombre} ${soles(presentacion.precio_menor ?? presentacion.precio)}`));
    return partes.join(" · ");
}

function renderizarProductos(productosMostrados = productos) {
    const cuerpo = document.getElementById("tabla-productos-cuerpo"); cuerpo.replaceChildren();
    if (!productosMostrados.length) { const fila=document.createElement("tr"), celda=crearElemento("td","text-center text-muted py-5","Aún no hay productos registrados."); celda.colSpan=8; fila.appendChild(celda); cuerpo.appendChild(fila); document.getElementById("productos-conteo").textContent="0 productos"; return; }
    productosMostrados.forEach((producto) => { const fila=document.createElement("tr"); if (producto.estado === "AGOTADO") fila.className="fila-agotada"; const precios=textoPreciosComerciales(producto.precios_venta); const stock=producto.stock_comercial || {texto:"0 cajas"}; const celdaStock=crearElemento("td","stock-producto",stock.texto); if (stock.sobrante_interno) celdaStock.appendChild(crearElemento("small","text-muted d-block",stock.sobrante_interno)); const acciones=crearElemento("td","text-end acciones-productos"); [["detalle","Ver","btn-outline-primary"],["editar","Editar","btn-outline-secondary"],["ingreso",producto.estado === "AGOTADO" ? "Reponer" : "Registrar ingreso","btn-vino"]].forEach(([accion,texto,clase])=>{const b=crearElemento("button",`btn btn-sm ${clase}`,texto);b.type="button";b.dataset.accion=accion;b.dataset.productoId=producto.id;acciones.appendChild(b);}); fila.append(crearElemento("td","",producto.codigo),crearElemento("td","fw-semibold",producto.nombre),crearElemento("td","",producto.categoria || "—"),crearElemento("td","",precios),celdaStock,crearElemento("td","fecha-vencimiento",fechaLegible(producto.proximo_vencimiento)),crearElemento("td","",producto.estado.replace("_"," ")),acciones); cuerpo.appendChild(fila); }); document.getElementById("productos-conteo").textContent=`${productosMostrados.length} producto(s) encontrado(s)`;
}

async function abrirProducto(productoId = null) {
    await cargarPresentaciones(); opcionesComerciales(document.getElementById("empaque-base")); opcionesComerciales(document.getElementById("nivel-uno-presentacion")); opcionesComerciales(document.getElementById("nivel-dos-presentacion")); productoEdicionComercial = null; document.getElementById("form-producto").reset(); document.getElementById("producto-id").value=productoId || ""; document.getElementById("titulo-panel-producto").textContent=productoId ? "Editar producto" : "Nuevo producto"; document.getElementById("configuracion-segundo-nivel").classList.add("d-none"); document.getElementById("btn-agregar-segundo-nivel").classList.remove("d-none"); document.getElementById("empaque-directo").checked=true; document.getElementById("campo-directo").classList.remove("d-none"); document.getElementById("configuracion-intermedia").classList.add("d-none");
    if (productoId) { const producto=await leerRespuesta(await fetchConToken(`/api/productos/${productoId}`)); productoEdicionComercial=producto; document.getElementById("producto-codigo").value=producto.codigo; document.getElementById("producto-nombre").value=producto.nombre; document.getElementById("producto-categoria").value=producto.categoria || ""; document.getElementById("producto-activo").checked=producto.activo; document.getElementById("producto-afectacion-igv").value=producto.afectacion_igv || "10"; document.getElementById("producto-codigo-sunat").value=producto.codigo_sunat || ""; const cadena=producto.presentaciones.filter((p)=>p.activo&&!p.es_armada).sort((a,b)=>a.equivalencia-b.equivalencia); const caja=cadena.find((p)=>p.codigo==="CJA"); const intermedias=cadena.filter((p)=>p.codigo!=="CJA"&&p.equivalencia!==1); document.getElementById("empaque-base").value=String(producto.presentacion_base_id); if (intermedias.length) { document.getElementById("empaque-intermedio").checked=true; document.getElementById("campo-directo").classList.add("d-none"); document.getElementById("configuracion-intermedia").classList.remove("d-none"); const uno=intermedias[0]; document.getElementById("nivel-uno-presentacion").value=String(uno.presentacion_id); document.getElementById("nivel-uno-por-base").value=uno.equivalencia; document.getElementById("nivel-uno-por-caja").value=caja.equivalencia/uno.equivalencia; } else if(caja) document.getElementById("directo-por-caja").value=caja.equivalencia; document.getElementById("stock-minimo-cajas").value=caja ? Math.ceil(producto.stock_minimo/caja.equivalencia) : 0; const malla=producto.presentaciones.find((p)=>p.es_armada&&p.activo); if(malla){document.getElementById("malla-habilitada").checked=true;document.getElementById("configuracion-malla").classList.remove("d-none");document.getElementById("malla-equivalencia").value=malla.equivalencia;document.getElementById("malla-precio").value=malla.precio ?? "";} }
    renderizarVentasComerciales(); panelProducto.show();
}

async function guardarProducto(confirmar = false) {
    const boton=document.getElementById("btn-guardar-producto"); try { ocultarMensaje("producto-form-error"); const datos=borradorConfirmacion || datosProductoFormulario(); if(confirmar) datos.confirmar_cambio_equivalencias=true; boton.disabled=true; const id=document.getElementById("producto-id").value; const respuesta=await fetchConToken(id?`/api/productos/${id}`:"/api/productos",{method:id?"PUT":"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(datos)}); if(respuesta.status===409&&id&&!confirmar){const error=await respuesta.json(); if((error.mensaje||"").includes("confirma explícitamente")){borradorConfirmacion=datos;modalEquivalencias.show();return;} throw new Error(error.mensaje||"No fue posible guardar el producto");} const resultado=await leerRespuesta(respuesta); panelProducto.hide(); if(resultado.advertencias?.length) mostrarMensaje("productos-mensaje",resultado.advertencias.join(" "),"warning"); else mostrarMensaje("productos-mensaje","Producto guardado correctamente","success"); await cargarProductos(); } catch(error){mostrarMensaje("producto-form-error",error.message);} finally {boton.disabled=false;} }

async function verDetalleProducto(productoId) { const producto=await leerRespuesta(await fetchConToken(`/api/productos/${productoId}`)); const lotes=await leerRespuesta(await fetchConToken(`/api/productos/${productoId}/lotes`)); const contenedor=document.getElementById("contenido-detalle-producto"); contenedor.replaceChildren(); document.getElementById("titulo-detalle-producto").textContent=producto.nombre; contenedor.appendChild(crearElemento("p","fw-semibold",`Stock: ${producto.stock_comercial?.texto || "0 cajas"}`)); if(producto.stock_comercial?.sobrante_interno) contenedor.appendChild(crearElemento("p","text-muted",producto.stock_comercial.sobrante_interno)); contenedor.appendChild(crearElemento("p","mb-3",textoPreciosComerciales(producto.presentaciones))); const lista=crearElemento("ul","list-group mb-3"); producto.presentaciones.forEach((p)=>{const estado=p.vendible?"Disponible para venta":p.solo_bonificacion?"Solo bonificación":"Control interno";lista.appendChild(crearElemento("li","list-group-item d-flex justify-content-between",p.nombre,p.activo?estado:"Deshabilitada"));}); contenedor.appendChild(lista); const detalle=document.createElement("details"); detalle.appendChild(crearElemento("summary","fw-semibold","Detalle técnico")); detalle.appendChild(crearElemento("p","small text-muted mt-2",`Stock base: ${producto.stock_total_base}. Unidad base: ${producto.presentacion_base.nombre}.`)); contenedor.appendChild(detalle); const titulo=crearElemento("h3","h6 mt-3","Lotes (FEFO)"); contenedor.appendChild(titulo); (lotes.lotes || producto.lotes || []).forEach((l)=>contenedor.appendChild(crearElemento("p","border-bottom pb-2",`${l.codigo_lote || `Lote #${l.id}`} · ${l.cantidad_comercial?.texto || "0 cajas"} · vence ${fechaLegible(l.fecha_vencimiento)}`))); new bootstrap.Modal(document.getElementById("modal-detalle-producto")).show(); }

document.addEventListener("DOMContentLoaded", () => {
    document.getElementById("tabla-productos-cuerpo").addEventListener("click", (evento) => {
        const boton = evento.target.closest("button[data-accion='detalle']");
        if (boton) verDetalleProducto(Number(boton.dataset.productoId)).catch((error) => mostrarMensaje("productos-mensaje", error.message));
    });
});

// Modal comercial B-bis. Mantiene el contrato actual de POST/PUT /api/productos.
let npCatalogo = [];
let npModo = "CJA";
let npProducto = null;
let npVentas = new Map();
let npPrecios = new Map();
let npPreciosMayor = new Map();

const npElemento = (id) => document.getElementById(id);
const npCodigo = (codigo) => npCatalogo.find((item) => item.codigo === codigo);
const npEntero = (id) => {
    const valor = Number(npElemento(id).value);
    return Number.isInteger(valor) && valor > 0 ? valor : null;
};

async function npCargarCatalogo() {
    if (!npCatalogo.length) npCatalogo = await leerRespuesta(await fetchConToken("/api/presentaciones"));
}

function npComponenteActual() {
    if (["PQT", "TIRA", "POMO"].includes(npModo)) return npCodigo(npModo);
    return npCatalogo.find((item) => item.id === Number(npElemento("np-componente").value));
}

function npEsDirecto(componente) {
    return componente && ["UND", "BTL"].includes(componente.codigo);
}

function npCadena() {
    const caja = npCodigo("CJA");
    const componente = npComponenteActual();
    const porCaja = npEntero("np-por-caja");
    const porComponente = npEntero("np-por-componente");
    if (!caja || !componente || !porCaja || !porComponente) return [];
    if (npEsDirecto(componente)) return [{...componente, equivalencia: 1}, {...caja, equivalencia: porCaja}];
    const base = npCodigo("UND") || npCodigo("BTL");
    if (!base) return [];
    return [{...base, equivalencia: 1}, {...componente, equivalencia: porComponente}, {...caja, equivalencia: porCaja * porComponente}];
}

function npNombreCantidad(cantidad, presentacion) {
    const nombre = presentacion.nombre.toLowerCase();
    return `${cantidad} ${nombre}${cantidad === 1 ? "" : "s"}`;
}

function npConstruirSelectComponente() {
    const select = npElemento("np-componente");
    const anterior = select.value;
    select.replaceChildren();
    const permitidos = ["PQT", "TIRA", "POMO", "BLS", "UND", "DSP", "MLL", "BTL"];
    npCatalogo.filter((item) => permitidos.includes(item.codigo)).forEach((item) => select.appendChild(new Option(item.nombre, String(item.id))));
    const porDefecto = npModo === "UND" ? (npCodigo("UND") || npCodigo("BTL")) : npModo === "OTRO" ? (npCodigo("DSP") || npCodigo("BLS")) : npCodigo(npModo) || npCodigo("PQT");
    select.value = npModo === "CJA" && anterior ? anterior : String(porDefecto?.id || "");
    select.disabled = ["PQT", "TIRA", "POMO", "UND"].includes(npModo);
}

function npActualizarEtiquetas() {
    const componente = npComponenteActual();
    if (!componente) return;
    const directo = npEsDirecto(componente);
    npElemento("np-etiqueta-por-caja").textContent = directo ? `¿Cuántas ${componente.nombre.toLowerCase()}s contiene una caja?` : `¿Cuántos ${componente.nombre.toLowerCase()}s contiene una caja?`;
    npElemento("np-etiqueta-por-unidad").parentElement.classList.toggle("d-none", directo);
    npElemento("np-etiqueta-por-unidad").textContent = `¿Cuántas unidades contiene un ${componente.nombre.toLowerCase()}?`;
    npElemento("np-por-componente").parentElement.classList.toggle("d-none", directo);
}

function npPresentacionesVenta() {
    const cadena = npCadena();
    if (!cadena.length) return [];
    const caja = cadena.find((item) => item.codigo === "CJA");
    const componente = npComponenteActual();
    const venta = [caja];
    if (npEsDirecto(componente)) venta.push(cadena[0]);
    else venta.push(componente);
    return venta.filter(Boolean);
}

function npRenderizarVentaYPrecios() {
    const opciones = npElemento("np-opciones-venta");
    const precios = npElemento("np-precios");
    const precioMayorCaja = npElemento("np-precio-mayor-caja");
    const preservadas = new Map([...opciones.querySelectorAll("input[data-venta]")].map((input) => {
        const id = Number(input.dataset.venta);
        return [id, {
            venta: input.checked,
            menor: npElemento(`np-precio-${id}`)?.value ?? npPrecios.get(id) ?? "",
        }];
    }));
    const cadena = npCadena();
    const caja = cadena.find((presentacion) => presentacion.codigo === "CJA");
    const mayorAnterior = npElemento("np-precio-mayor-caja-input")?.value
        ?? npPreciosMayor.get(caja?.id) ?? "";
    opciones.replaceChildren(); precios.replaceChildren(); precioMayorCaja.replaceChildren();
    const soloCajas = npElemento("np-solo-cajas").checked;
    npPresentacionesVenta().forEach((presentacion) => {
        const esCaja = presentacion.codigo === "CJA";
        const etiqueta = crearElemento("label", "opcion-venta");
        const casilla = document.createElement("input"); casilla.type = "checkbox"; casilla.dataset.venta = presentacion.id;
        casilla.checked = esCaja || (!soloCajas && (preservadas.get(presentacion.id)?.venta ?? npVentas.get(presentacion.id) ?? false));
        casilla.disabled = esCaja || soloCajas;
        etiqueta.append(casilla, crearElemento("span", "", `Por ${presentacion.nombre.toLowerCase()}${presentacion.nombre === "Caja" ? "s" : ""}`));
        casilla.addEventListener("change", npRenderizarVentaYPrecios); opciones.appendChild(etiqueta);
        npVentas.set(presentacion.id, casilla.checked);
        if (!casilla.checked) return;
        const columna = crearElemento("div", "col-md-6");
        const precioMenor = document.createElement("input");
        precioMenor.id = `np-precio-${presentacion.id}`;
        precioMenor.type = "number";
        precioMenor.min = "0";
        precioMenor.step = "0.01";
        precioMenor.className = "form-control";
        const previo = npProducto?.presentaciones?.find((p) => p.presentacion_id === presentacion.id);
        precioMenor.value = preservadas.get(presentacion.id)?.menor ?? npPrecios.get(presentacion.id) ?? previo?.precio_menor ?? previo?.precio ?? "";
        precioMenor.addEventListener("input", () => { npPrecios.set(presentacion.id, precioMenor.value); npActualizarAdvertenciasYVista(); });
        const menor = crearElemento("div");
        menor.append(crearElemento("label", "form-label", `Precio por menor de ${presentacion.nombre.toLowerCase()} (S/)`), precioMenor);
        columna.append(menor);
        precios.appendChild(columna);
    });
    if (caja) {
        const columna = crearElemento("div", "col-md-6");
        const precioMayor = document.createElement("input");
        precioMayor.id = "np-precio-mayor-caja-input";
        precioMayor.type = "number";
        precioMayor.min = "0.01";
        precioMayor.step = "0.01";
        precioMayor.className = "form-control";
        const previo = npProducto?.presentaciones?.find((p) => p.presentacion_id === caja.id);
        precioMayor.value = mayorAnterior || previo?.precio_mayor || "";
        precioMayor.addEventListener("input", () => {
            npPreciosMayor.set(caja.id, precioMayor.value);
            npActualizarAdvertenciasYVista();
        });
        columna.append(crearElemento("label", "form-label", "Precio por mayor de caja (S/)"), precioMayor);
        precioMayorCaja.appendChild(columna);
    }
    npActualizarAdvertenciasYVista();
}

function npActualizarAdvertenciasYVista() {
    const advertencias = [];
    const destino = npElemento("np-preview-vendedor");
    const aviso = npElemento("np-advertencias-precio");
    destino.replaceChildren(crearElemento("div", "fw-semibold mb-2", npElemento("np-nombre").value.trim() || "Producto"));
    const presentacionesVista = [];
    npPresentacionesVenta().forEach((presentacion) => {
        const menor = Number(npElemento(`np-precio-${presentacion.id}`)?.value);
        const mayorTexto = presentacion.codigo === "CJA"
            ? npElemento("np-precio-mayor-caja-input")?.value : null;
        const mayor = mayorTexto === "" || mayorTexto == null ? null : Number(mayorTexto);
        if (Number.isFinite(menor) && menor > 0) {
            presentacionesVista.push({
                ...presentacion,
                vendible: true,
                precio: menor,
                precio_menor: menor,
                precio_mayor: presentacion.codigo === "CJA" && Number.isFinite(mayor) && mayor > 0 ? mayor : null,
            });
        }
        if (presentacion.codigo === "CJA" && Number.isFinite(menor) && menor > 0 && Number.isFinite(mayor) && mayor > menor) {
            advertencias.push("El precio por mayor de Caja es mayor que su precio por menor.");
        }
    });
    destino.appendChild(crearElemento(
        "span",
        presentacionesVista.length ? "boton-presentacion-preview" : "small text-muted",
        presentacionesVista.length
            ? textoPreciosComerciales(presentacionesVista)
            : "Ingresa los precios de las presentaciones que vendes.",
    ));
    aviso.textContent = advertencias.join(" ");
    aviso.classList.toggle("d-none", !advertencias.length);
}

function npActualizarEmpaque() {
    npActualizarEtiquetas();
    const cadena = npCadena(); const caja = cadena.find((item) => item.codigo === "CJA"); const componente = npComponenteActual();
    const total = caja?.equivalencia;
    npElemento("np-total-caja").textContent = total ? `${total} unidades` : "—";
    npElemento("np-formula-caja").textContent = total ? (npEsDirecto(componente) ? `${npElemento("np-por-caja").value} ${componente.nombre.toLowerCase()}s = ${total} unidades` : `${npElemento("np-por-caja").value} ${componente.nombre.toLowerCase()}s × ${npElemento("np-por-componente").value} unidades = ${total} unidades`) : "Completa las cantidades para ver la fórmula.";
    npRenderizarVentaYPrecios();
}

function npSeleccionarModo(modo) {
    npModo = modo;
    document.querySelectorAll("#np-tarjetas-empaque button").forEach((boton) => boton.classList.toggle("activa", boton.dataset.empaque === modo));
    npConstruirSelectComponente(); npActualizarEmpaque();
}

function npDatosFormulario() {
    const cadena = npCadena(); const caja = cadena.find((item) => item.codigo === "CJA");
    if (!npElemento("np-codigo").value.trim() || !npElemento("np-categoria").value.trim() || !npElemento("np-nombre").value.trim()) throw new Error("Completa código interno, categoría y nombre comercial");
    if (!cadena.length || !caja) throw new Error("Completa cantidades enteras mayores que 0 para el empaque");
    const presentaciones = cadena.map((item) => {
        const vendible = npVentas.get(item.id) || item.codigo === "CJA";
        const valor = vendible ? Number(npElemento(`np-precio-${item.id}`)?.value) : null;
        const valorMayorTexto = item.codigo === "CJA"
            ? npElemento("np-precio-mayor-caja-input")?.value : null;
        const valorMayor = valorMayorTexto === "" || valorMayorTexto == null ? null : Number(valorMayorTexto);
        if (vendible && (!Number.isFinite(valor) || valor <= 0)) throw new Error(`Falta el precio por menor de ${item.nombre.toLowerCase()}`);
        if (valorMayor !== null && (!Number.isFinite(valorMayor) || valorMayor <= 0)) throw new Error(`El precio por mayor de ${item.nombre.toLowerCase()} debe ser mayor que 0`);
        return {presentacion_id:item.id, equivalencia:item.equivalencia, precio:valor, precio_mayor:valorMayor, vendible, solo_bonificacion:false, activo:true};
    });
    return {codigo:npElemento("np-codigo").value.trim(), categoria:npElemento("np-categoria").value.trim(), nombre:npElemento("np-nombre").value.trim(), afectacion_igv:npElemento("np-igv").value, codigo_sunat:npElemento("np-sunat").value.trim() || null, activo:npElemento("np-activo").checked, stock_minimo:Number(npElemento("np-stock-minimo").value || 0) * caja.equivalencia, presentacion_base_id:cadena[0].id, presentaciones};
}

async function abrirProducto(productoId = null) {
    await npCargarCatalogo(); npProducto = null; npVentas = new Map(); npPrecios = new Map(); npPreciosMayor = new Map(); npElemento("form-producto").reset(); npElemento("producto-id").value = productoId || ""; npElemento("titulo-panel-producto").textContent = productoId ? "Editar producto" : "Nuevo producto";
    if (productoId) { npProducto = await leerRespuesta(await fetchConToken(`/api/productos/${productoId}`)); const p=npProducto; npElemento("np-codigo").value=p.codigo; npElemento("np-categoria").value=p.categoria || ""; npElemento("np-nombre").value=p.nombre; npElemento("np-igv").value=p.afectacion_igv || "10"; npElemento("np-sunat").value=p.codigo_sunat || ""; npElemento("np-activo").checked=p.activo; const cadena=p.presentaciones.filter((x)=>x.activo&&!x.es_armada).sort((a,b)=>a.equivalencia-b.equivalencia); const caja=cadena.find((x)=>x.codigo==="CJA"); const intermedia=cadena.find((x)=>x.equivalencia>1&&x.codigo!=="CJA"); npModo=intermedia?.codigo || (p.presentacion_base?.codigo === "BTL" ? "UND" : "CJA"); npConstruirSelectComponente(); if(intermedia) npElemento("np-componente").value=String(intermedia.presentacion_id); npElemento("np-por-caja").value=caja && intermedia ? caja.equivalencia/intermedia.equivalencia : caja?.equivalencia || 1; npElemento("np-por-componente").value=intermedia?.equivalencia || 1; npElemento("np-stock-minimo").value=caja ? Math.ceil(p.stock_minimo/caja.equivalencia) : 0; p.presentaciones.forEach((x)=>{npVentas.set(x.presentacion_id, x.vendible);npPrecios.set(x.presentacion_id,x.precio_menor ?? x.precio);npPreciosMayor.set(x.presentacion_id,x.precio_mayor);}); }
    npSeleccionarModo(npModo); panelProducto.show();
}

function datosProductoFormulario() { return npDatosFormulario(); }

document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("#np-tarjetas-empaque button").forEach((boton) => boton.addEventListener("click", () => npSeleccionarModo(boton.dataset.empaque)));
    ["np-componente", "np-por-caja", "np-por-componente"].forEach((id) => npElemento(id).addEventListener("input", npActualizarEmpaque));
    npElemento("np-solo-cajas").addEventListener("change", npRenderizarVentaYPrecios);
    npElemento("np-nombre").addEventListener("input", npActualizarAdvertenciasYVista);
    npCargarCatalogo().then(() => npSeleccionarModo("CJA")).catch((error) => mostrarMensaje("productos-mensaje", error.message));
});
