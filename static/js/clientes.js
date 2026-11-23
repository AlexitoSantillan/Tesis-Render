"use strict";

const DIAS_CLIENTES = ["LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES", "SABADO", "DOMINGO"];
const COLORES_DIA_CLIENTES = {
    LUNES: "#0e7c86",
    MARTES: "#f2b705",
    MIERCOLES: "#1d6fd8",
    JUEVES: "#8e44ad",
    VIERNES: "#d35400",
    SABADO: "#198754",
    DOMINGO: "#c0392b",
};
const LIMITE_CLIENTES = 20;
const TIPOS_DOCUMENTO_CLIENTE = ["ruc", "dni", "sin_documento"];

let clientes_cargados = [];
let total_resultados_clientes = 0;
let pagina_clientes = 1;
let cliente_pendiente_estado = null;
let temporizador_exito;
let temporizador_busqueda;
let modal_editar_cliente;
let modal_confirmar_estado;
let modal_confirmar_documento_duplicado;
let modal_detalle_cliente;
let mapa_detalle_cliente;
let marcador_detalle_cliente;
let detalle_cliente_id = null;
let detalle_cliente_datos = null;
let preservar_detalle_al_cerrar = false;
let datos_edicion_pendientes_duplicado = null;

function por_id(id) {
    return document.getElementById(id);
}

function normalizar_texto(texto) {
    return String(texto || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

function nombre_dia(dia) {
    if (!dia) return "Sin día";
    return dia.charAt(0) + dia.slice(1).toLowerCase();
}

function formatear_fecha(valor) {
    if (!valor) return "—";
    const fecha = new Date(valor);
    if (Number.isNaN(fecha.getTime())) return "—";
    return new Intl.DateTimeFormat("es-PE", {
        timeZone: "America/Lima",
        day: "2-digit",
        month: "2-digit",
        year: "numeric",
    }).format(fecha);
}

function crear_elemento(etiqueta, texto, clases = "") {
    const elemento = document.createElement(etiqueta);
    if (clases) elemento.className = clases;
    if (texto !== undefined && texto !== null) elemento.textContent = String(texto);
    return elemento;
}

function mostrar_error_clientes(mensaje) {
    por_id("clientes-error-text").textContent = mensaje;
    por_id("clientes-error").classList.remove("d-none");
}

function ocultar_error_clientes() {
    por_id("clientes-error").classList.add("d-none");
}

function mostrar_exito_clientes(mensaje) {
    const contenedor = por_id("clientes-exito");
    clearTimeout(temporizador_exito);
    contenedor.textContent = mensaje;
    contenedor.classList.remove("d-none");
    temporizador_exito = setTimeout(() => contenedor.classList.add("d-none"), 3500);
}

async function leer_error_respuesta(respuesta, predeterminado) {
    try {
        const datos = await respuesta.json();
        return datos.mensaje || predeterminado;
    } catch (error) {
        return predeterminado;
    }
}

async function leer_datos_error(respuesta, predeterminado) {
    try {
        const datos = await respuesta.json();
        return {
            mensaje: datos.mensaje || predeterminado,
            codigo: datos.codigo || null,
        };
    } catch (error) {
        return {mensaje: predeterminado, codigo: null};
    }
}

function filtros_gestion() {
    const parametros = new URLSearchParams({
        estado: por_id("filtro-estado-clientes").value,
        pagina: String(pagina_clientes),
        limite: String(LIMITE_CLIENTES),
    });
    const vendedor = por_id("filtro-vendedor-clientes").value;
    const zona = por_id("filtro-zona-clientes").value;
    const ruta = por_id("filtro-ruta-clientes").value;
    const dia = por_id("filtro-dia-clientes").value;
    const documento = por_id("filtro-documento-clientes").value;
    const q = por_id("buscador-tabla-clientes").value.trim();
    if (vendedor) parametros.set("vendedor_id", vendedor);
    if (zona) parametros.set("zona_id", zona);
    if (ruta) parametros.set("ruta_id", ruta);
    if (dia) parametros.set("dia_visita", dia);
    if (documento) parametros.set("documento", documento);
    if (q) parametros.set("q", q);
    return parametros;
}

function crear_insignia_dia(dia) {
    const insignia = crear_elemento("span", nombre_dia(dia), "badge cliente-dia-badge");
    if (!dia) {
        insignia.classList.add("sin-dia");
        return insignia;
    }
    insignia.style.backgroundColor = COLORES_DIA_CLIENTES[dia] || "#6c757d";
    if (dia === "MARTES") insignia.style.color = "#2c2400";
    return insignia;
}

function crear_boton_accion(clase, titulo, icono, cliente, accion) {
    const boton = document.createElement("button");
    boton.type = "button";
    boton.className = `btn btn-sm ${clase}`;
    boton.title = titulo;
    boton.setAttribute("aria-label", titulo);
    boton.dataset.clienteId = cliente.id;
    boton.dataset.accion = accion;
    boton._cliente = cliente;
    const iconoBoton = crear_elemento("i", "", `bi ${icono}`);
    iconoBoton.setAttribute("aria-hidden", "true");
    boton.appendChild(iconoBoton);
    return boton;
}

function actualizar_resumen(resumen) {
    por_id("clientes-resumen-total").textContent = resumen?.total ?? "0";
    por_id("clientes-resumen-activos").textContent = resumen?.activos ?? "0";
    por_id("clientes-resumen-desactivados").textContent = resumen?.desactivados ?? "0";
    por_id("clientes-resumen-sin-asignar").textContent = resumen?.sin_asignar ?? "0";
    renderizar_dias_resumen(resumen?.conteo_por_dia || {});
    renderizar_documentos_resumen(resumen || {});
}

function renderizar_dias_resumen(conteos) {
    const contenedor = por_id("clientes-dias-botones");
    contenedor.replaceChildren();
    DIAS_CLIENTES.slice(0, 6).forEach((dia) => {
        contenedor.appendChild(crear_boton_dia_resumen(dia, conteos[dia] || 0));
    });
    if ((conteos.DOMINGO || 0) > 0) contenedor.appendChild(crear_boton_dia_resumen("DOMINGO", conteos.DOMINGO));
}

function crear_boton_dia_resumen(dia, cantidad) {
    const activo = por_id("filtro-dia-clientes").value === dia;
    const boton = crear_elemento("button", "", `btn cliente-dia-filtro ${activo ? "activo" : ""}`);
    boton.type = "button";
    boton.dataset.dia = dia;
    boton.setAttribute("aria-pressed", activo ? "true" : "false");
    boton.style.setProperty("--color-dia", COLORES_DIA_CLIENTES[dia]);
    boton.append(crear_elemento("strong", nombre_dia(dia)), crear_elemento("span", cantidad));
    return boton;
}

function renderizar_documentos_resumen(resumen) {
    const contenedor = por_id("clientes-documentos-botones");
    contenedor.replaceChildren();
    const opciones = [
        ["ruc", "Con RUC", resumen.con_ruc || 0],
        ["dni", "Con DNI", resumen.con_dni || 0],
        ["sin_documento", "Sin documento", resumen.sin_documento || 0],
    ];
    opciones.forEach(([tipo, etiqueta, cantidad]) => {
        const activo = por_id("filtro-documento-clientes").value === tipo;
        const boton = crear_elemento("button", "", `btn cliente-dia-filtro ${activo ? "activo" : ""}`);
        boton.type = "button";
        boton.dataset.documento = tipo;
        boton.setAttribute("aria-pressed", activo ? "true" : "false");
        boton.style.setProperty("--color-dia", tipo === "ruc" ? "#0e7c86" : tipo === "dni" ? "#1d6fd8" : "#6c757d");
        boton.append(crear_elemento("strong", etiqueta), crear_elemento("span", cantidad));
        contenedor.appendChild(boton);
    });
}

function renderizar_tabla_clientes() {
    const cuerpo = por_id("cuerpo-tabla-clientes");
    cuerpo.replaceChildren();
    clientes_cargados.forEach((cliente) => {
        const fila = document.createElement("tr");
        const negocio = crear_elemento("div", cliente.nombre_negocio || "—", "fw-semibold");
        if (cliente.ruta) negocio.appendChild(crear_elemento("small", cliente.ruta, "d-block text-muted fw-normal"));
        const celdaNegocio = document.createElement("td");
        celdaNegocio.appendChild(negocio);
        fila.append(
            celdaNegocio,
            crear_celda_documento(cliente),
            crear_celda_cliente(cliente.representante),
            crear_celda_cliente(cliente.telefono),
            crear_celda_cliente(cliente.direccion),
            crear_celda_cliente(cliente.zona?.nombre),
            crear_celda_cliente(cliente.ruta_detalle?.nombre),
            crear_celda_cliente(cliente.vendedor?.nombre),
            crear_celda_dia(cliente.dia_visita),
            crear_celda_estado(cliente.activo),
            crear_celda_cliente(formatear_fecha(cliente.creado_en)),
        );

        const acciones = document.createElement("td");
        acciones.className = "acciones-clientes d-flex gap-1";
        acciones.append(
            crear_boton_accion("btn-outline-primary", "Ver detalle del cliente", "bi-eye", cliente, "detalle"),
            crear_boton_accion("btn-outline-primary", "Editar cliente", "bi-pencil", cliente, "editar"),
            crear_boton_accion(
                cliente.activo ? "btn-outline-danger" : "btn-outline-success",
                cliente.activo ? "Desactivar cliente" : "Reactivar cliente",
                cliente.activo ? "bi-lock-fill" : "bi-check-circle-fill",
                cliente,
                "cambiar-estado",
            ),
        );
        fila.appendChild(acciones);
        cuerpo.appendChild(fila);
    });
    por_id("clientes-vacio").classList.toggle("d-none", clientes_cargados.length > 0);
}

function crear_celda_cliente(valor) {
    return crear_elemento("td", valor || "—");
}

function crear_celda_documento(cliente) {
    const celda = crear_elemento("td", "", "documento-celda");
    if (!cliente.tipo_documento || cliente.tipo_documento === "SIN_DOCUMENTO") {
        celda.textContent = "—";
        return celda;
    }
    celda.appendChild(crear_elemento("span", `${cliente.tipo_documento} ${cliente.numero_documento || "—"}`, "badge badge-documento"));
    if (cliente.tipo_documento === "RUC" && cliente.razon_social) {
        celda.appendChild(crear_elemento("small", cliente.razon_social));
    }
    if (cliente.documento_verificado) {
        const verificado = crear_elemento("span", "Verificado", "badge badge-documento-verificado");
        verificado.title = cliente.documento_verificado_en ? `Verificado el ${formatear_fecha(cliente.documento_verificado_en)}` : "Documento verificado";
        celda.appendChild(verificado);
    } else {
        const noVerificado = crear_elemento("span", "No verificado", "badge badge-documento-no-verificado");
        noVerificado.title = "Aún no se ha verificado con SUNAT";
        celda.appendChild(noVerificado);
    }
    return celda;
}

function crear_celda_dia(dia) {
    const celda = document.createElement("td");
    celda.appendChild(crear_insignia_dia(dia));
    return celda;
}

function crear_celda_estado(activo) {
    const celda = document.createElement("td");
    const insignia = crear_elemento("span", activo ? "Activo" : "Desactivado", `badge estado-cliente-badge ${activo ? "activo" : "inactivo"}`);
    celda.appendChild(insignia);
    return celda;
}

function renderizar_paginacion() {
    const total = total_resultados_clientes;
    const paginas = Math.max(1, Math.ceil(total / LIMITE_CLIENTES));
    const inicio = total ? ((pagina_clientes - 1) * LIMITE_CLIENTES) + 1 : 0;
    const fin = Math.min(pagina_clientes * LIMITE_CLIENTES, total);
    por_id("clientes-paginacion-info").textContent = total ? `Mostrando ${inicio}-${fin} de ${total}` : "0 clientes";
    const lista = por_id("clientes-paginacion");
    lista.replaceChildren();
    if (paginas <= 1) return;

    const agregar = (texto, pagina, deshabilitado, etiqueta) => {
        const item = crear_elemento("li", "", `page-item ${deshabilitado ? "disabled" : ""}`);
        const boton = crear_elemento("button", texto, "page-link");
        boton.type = "button";
        boton.disabled = deshabilitado;
        boton.setAttribute("aria-label", etiqueta);
        boton.dataset.pagina = pagina;
        item.appendChild(boton);
        lista.appendChild(item);
    };
    agregar("Anterior", pagina_clientes - 1, pagina_clientes === 1, "Página anterior");
    const maxPagina = Math.min(paginas, Math.max(5, pagina_clientes + 2));
    const minPagina = Math.max(1, Math.min(pagina_clientes - 2, maxPagina - 4));
    for (let pagina = minPagina; pagina <= maxPagina; pagina += 1) {
        const item = crear_elemento("li", "", `page-item ${pagina === pagina_clientes ? "active" : ""}`);
        const boton = crear_elemento("button", pagina, "page-link");
        boton.type = "button";
        boton.dataset.pagina = pagina;
        boton.setAttribute("aria-label", `Página ${pagina}`);
        boton.setAttribute("aria-current", pagina === pagina_clientes ? "page" : "false");
        item.appendChild(boton);
        lista.appendChild(item);
    }
    agregar("Siguiente", pagina_clientes + 1, pagina_clientes === paginas, "Página siguiente");
}

function obtener_cliente_por_id(clienteId) {
    return clientes_cargados.find((cliente) => cliente.id === Number(clienteId));
}

function mostrar_error_documento_formulario(mensaje) {
    const contenedor = por_id("editar-documento-error");
    contenedor.textContent = mensaje || "Revisa los datos del documento.";
    contenedor.classList.remove("d-none");
}

function limpiar_errores_documento_formulario() {
    ["editar-numero-documento", "editar-razon-social"].forEach((id) => por_id(id).classList.remove("is-invalid"));
    ["editar-numero-documento-error", "editar-razon-social-error"].forEach((id) => {
        por_id(id).textContent = "";
    });
    por_id("editar-documento-error").textContent = "";
    por_id("editar-documento-error").classList.add("d-none");
}

function actualizar_campos_documento_edicion() {
    const tipo = por_id("editar-tipo-documento").value;
    const contenedor = por_id("editar-documento-campos");
    const numero = por_id("editar-numero-documento");
    const razonContenedor = por_id("editar-razon-social-contenedor");
    const direccionContenedor = por_id("editar-direccion-fiscal-contenedor");
    const visible = tipo !== "SIN_DOCUMENTO";
    contenedor.classList.toggle("d-none", !visible);
    razonContenedor.classList.toggle("d-none", tipo !== "RUC");
    direccionContenedor.classList.toggle("d-none", tipo !== "RUC");
    numero.maxLength = tipo === "RUC" ? 11 : 8;
    numero.placeholder = tipo === "RUC" ? "11 dígitos" : "8 dígitos";
    numero.required = visible;
    por_id("editar-razon-social").required = tipo === "RUC";
}

function validar_ruc_cliente(numero) {
    if (!/^\d{11}$/.test(numero)) return false;
    const pesos = [5, 4, 3, 2, 7, 6, 5, 4, 3, 2];
    const suma = pesos.reduce((total, peso, indice) => total + Number(numero[indice]) * peso, 0);
    const resto = 11 - (suma % 11);
    const digito = resto === 10 ? 0 : resto === 11 ? 1 : resto;
    return digito === Number(numero[10]);
}

function validar_documento_edicion() {
    limpiar_errores_documento_formulario();
    const tipo = por_id("editar-tipo-documento").value;
    if (tipo === "SIN_DOCUMENTO") return true;
    const numero = por_id("editar-numero-documento").value.trim();
    const numeroError = por_id("editar-numero-documento-error");
    if ((tipo === "DNI" && !/^\d{8}$/.test(numero)) || (tipo === "RUC" && !validar_ruc_cliente(numero))) {
        numeroError.textContent = tipo === "DNI" ? "El DNI debe tener exactamente 8 dígitos." : "El RUC no es válido: revisa el número.";
        por_id("editar-numero-documento").classList.add("is-invalid");
        return false;
    }
    if (tipo === "RUC" && !por_id("editar-razon-social").value.trim()) {
        por_id("editar-razon-social-error").textContent = "La razón social es obligatoria para un RUC.";
        por_id("editar-razon-social").classList.add("is-invalid");
        return false;
    }
    return true;
}

function abrir_modal_edicion(cliente) {
    por_id("editar-cliente-id").value = cliente.id;
    por_id("editar-nombre-negocio").value = cliente.nombre_negocio || "";
    por_id("editar-representante").value = cliente.representante || "";
    por_id("editar-telefono").value = cliente.telefono || "";
    por_id("editar-direccion").value = cliente.direccion || "";
    por_id("editar-ruta").value = cliente.ruta || "";
    por_id("editar-tipo-documento").value = cliente.tipo_documento || "SIN_DOCUMENTO";
    por_id("editar-numero-documento").value = cliente.numero_documento || "";
    por_id("editar-razon-social").value = cliente.razon_social || "";
    por_id("editar-direccion-fiscal").value = cliente.direccion_fiscal || "";
    limpiar_errores_documento_formulario();
    actualizar_campos_documento_edicion();
    modal_editar_cliente.show();
}

function abrir_confirmacion_estado(cliente) {
    cliente_pendiente_estado = cliente;
    const accion = cliente.activo ? "Desactivar" : "Reactivar";
    por_id("texto-confirmar-estado").textContent = cliente.activo
        ? `¿Desactivar a ${cliente.nombre_negocio}?`
        : `¿Reactivar a ${cliente.nombre_negocio}?`;
    por_id("btn-confirmar-estado").textContent = accion;
    modal_confirmar_estado.show();
}

function abrir_detalle_cliente(clienteId) {
    detalle_cliente_id = Number(clienteId);
    detalle_cliente_datos = null;
    por_id("detalle-cliente-titulo").textContent = "Detalle del cliente";
    por_id("detalle-cliente-ruta").textContent = "";
    por_id("detalle-cliente-cargando").classList.remove("d-none");
    por_id("detalle-cliente-contenido").classList.add("d-none");
    por_id("detalle-cliente-error").classList.add("d-none");
    por_id("btn-detalle-cliente-editar").disabled = true;
    por_id("btn-detalle-cliente-estado").disabled = true;
    modal_detalle_cliente.show();
    cargar_detalle_cliente();
}

function mostrar_error_detalle(mensaje) {
    por_id("detalle-cliente-error-text").textContent = mensaje;
    por_id("detalle-cliente-error").classList.remove("d-none");
}

function renderizar_historial_asignaciones(historial) {
    const destino = por_id("detalle-historial-asignaciones");
    destino.replaceChildren();
    if (!historial?.length) {
        destino.appendChild(crear_elemento("p", "No hay historial de asignaciones.", "text-muted small mb-0"));
        return;
    }
    const tabla = crear_elemento("table", "", "table table-sm align-middle mb-0");
    const encabezado = crear_elemento("thead", "");
    const filaEncabezado = crear_elemento("tr", "");
    ["Vendedor", "Día", "Desde", "Hasta", "Estado"].forEach((texto) => filaEncabezado.appendChild(crear_elemento("th", texto)));
    encabezado.appendChild(filaEncabezado);
    const cuerpo = crear_elemento("tbody", "");
    historial.forEach((asignacion) => {
        const fila = crear_elemento("tr", "");
        fila.append(
            crear_elemento("td", asignacion.vendedor?.nombre || "—"),
            crear_elemento("td", nombre_dia(asignacion.dia_visita)),
            crear_elemento("td", asignacion.fecha_inicio || "—"),
            crear_elemento("td", asignacion.fecha_fin || "—"),
            crear_elemento("td", asignacion.activo ? "Activa" : "Cerrada"),
        );
        cuerpo.appendChild(fila);
    });
    tabla.append(encabezado, cuerpo);
    destino.appendChild(tabla);
}

function renderizar_ultimos_pedidos(pedidos) {
    const cuerpo = por_id("detalle-ultimos-pedidos");
    cuerpo.replaceChildren();
    por_id("detalle-pedidos-vacio").classList.toggle("d-none", pedidos?.length > 0);
    (pedidos || []).forEach((pedido) => {
        const fila = crear_elemento("tr", "");
        fila.append(
            crear_elemento("td", `#${pedido.id}`),
            crear_elemento("td", formatear_fecha(pedido.fecha_creacion)),
            crear_elemento("td", pedido.estado || "—"),
            crear_elemento("td", pedido.condicion_pago === "CREDITO" ? "Crédito" : "Contado"),
            crear_elemento("td", pedido.vendedor_nombre || "—"),
            crear_elemento("td", `S/ ${Number(pedido.total || 0).toFixed(2)}`),
        );
        cuerpo.appendChild(fila);
    });
}

function renderizar_detalle_cliente(datos) {
    const cliente = datos.cliente;
    const asignacion = datos.asignacion_actual;
    const comercial = datos.comercial || {};
    detalle_cliente_datos = datos;
    por_id("detalle-cliente-titulo").textContent = cliente.nombre_negocio || "Detalle del cliente";
    por_id("detalle-cliente-ruta").textContent = cliente.ruta || "Sin ruta registrada";
    const estado = por_id("detalle-cliente-estado");
    estado.textContent = cliente.activo ? "Activo" : "Desactivado";
    estado.className = `badge estado-cliente-badge ${cliente.activo ? "activo" : "inactivo"}`;
    por_id("detalle-cliente-foto").textContent = "Foto no disponible";
    por_id("detalle-cliente-representante").textContent = cliente.representante || "—";
    por_id("detalle-cliente-telefono").textContent = cliente.telefono || "—";
    por_id("detalle-cliente-direccion").textContent = cliente.direccion || "—";
    por_id("detalle-cliente-vendedor").textContent = asignacion?.vendedor?.nombre || "Sin vendedor asignado";
    por_id("detalle-cliente-desde").textContent = asignacion?.desde || "—";
    por_id("detalle-cliente-registrado").textContent = formatear_fecha(cliente.creado_en);
    por_id("detalle-cliente-asignacion-dia").textContent = asignacion ? nombre_dia(asignacion.dia_visita) : "Sin día";
    por_id("detalle-cliente-asignacion-dia").style.backgroundColor = asignacion ? (COLORES_DIA_CLIENTES[asignacion.dia_visita] || "#6c757d") : "#6c757d";
    por_id("detalle-cliente-ultima-visita").textContent = datos.ultima_visita ? `${formatear_fecha(datos.ultima_visita.fecha)} · ${datos.ultima_visita.resultado}` : "Sin visitas registradas";
    const tieneDocumento = cliente.tipo_documento && cliente.tipo_documento !== "SIN_DOCUMENTO";
    por_id("detalle-documento-sin").classList.toggle("d-none", Boolean(tieneDocumento));
    por_id("detalle-documento-datos").classList.toggle("d-none", !tieneDocumento);
    if (tieneDocumento) {
        por_id("detalle-documento-tipo").textContent = cliente.tipo_documento;
        por_id("detalle-documento-numero").textContent = cliente.numero_documento || "—";
        por_id("detalle-documento-razon").textContent = cliente.razon_social || "—";
        por_id("detalle-documento-direccion").textContent = cliente.direccion_fiscal || "—";
        por_id("detalle-documento-estado").textContent = cliente.estado_sunat || "—";
        por_id("detalle-documento-condicion").textContent = cliente.condicion_sunat || "—";
        const verificacion = por_id("detalle-documento-verificacion");
        verificacion.textContent = cliente.documento_verificado ? "Verificado" : "No verificado";
        verificacion.className = `badge ${cliente.documento_verificado ? "badge-documento-verificado" : "badge-documento-no-verificado"}`;
        verificacion.title = cliente.documento_verificado
            ? (cliente.documento_verificado_en ? `Verificado el ${formatear_fecha(cliente.documento_verificado_en)}` : "Documento verificado")
            : "Aún no se ha verificado con SUNAT";
    }
    por_id("detalle-resumen-pedidos").textContent = comercial.total_pedidos ?? 0;
    por_id("detalle-resumen-ventas").textContent = `S/ ${Number(comercial.ventas_total || 0).toFixed(2)}`;
    por_id("detalle-resumen-ultimo-pedido").textContent = comercial.ultimo_pedido ? `#${comercial.ultimo_pedido.id}` : "—";
    const deuda = Number(comercial.deuda_pendiente || 0);
    por_id("detalle-resumen-deuda").textContent = `S/ ${deuda.toFixed(2)} (${comercial.cuentas_pendientes || 0})`;
    renderizar_historial_asignaciones(datos.historial_asignaciones);
    renderizar_ultimos_pedidos(datos.ultimos_pedidos);
    const tieneCoordenadas = cliente.tiene_coordenadas && cliente.latitud != null && cliente.longitud != null;
    por_id("detalle-cliente-sin-coordenadas").classList.toggle("d-none", tieneCoordenadas);
    por_id("mapa-detalle-cliente").classList.toggle("d-none", !tieneCoordenadas);
    const enlaceMapa = por_id("detalle-cliente-google-maps");
    enlaceMapa.classList.toggle("d-none", !tieneCoordenadas);
    if (tieneCoordenadas) enlaceMapa.href = `https://www.google.com/maps/dir/?api=1&destination=${encodeURIComponent(`${cliente.latitud},${cliente.longitud}`)}`;
    por_id("btn-detalle-cliente-editar").disabled = false;
    por_id("btn-detalle-cliente-estado").disabled = false;
    por_id("btn-detalle-cliente-estado").textContent = cliente.activo ? "Desactivar" : "Reactivar";
    por_id("btn-detalle-cliente-estado").className = `btn ${cliente.activo ? "btn-outline-danger" : "btn-outline-success"}`;
    por_id("detalle-cliente-cargando").classList.add("d-none");
    por_id("detalle-cliente-contenido").classList.remove("d-none");
    if (tieneCoordenadas) setTimeout(inicializar_mapa_detalle, 0);
}

async function cargar_detalle_cliente() {
    if (!detalle_cliente_id) return;
    por_id("detalle-cliente-cargando").classList.remove("d-none");
    try {
        const respuesta = await fetchConToken(`/api/clientes/gestion/${detalle_cliente_id}`);
        if (!respuesta.ok) throw new Error(await leer_error_respuesta(respuesta, "No se pudo cargar el detalle del cliente."));
        renderizar_detalle_cliente(await respuesta.json());
    } catch (error) {
        por_id("detalle-cliente-cargando").classList.add("d-none");
        mostrar_error_detalle(error.message || "No se pudo cargar el detalle del cliente.");
    }
}

function inicializar_mapa_detalle() {
    const cliente = detalle_cliente_datos?.cliente;
    if (!cliente?.tiene_coordenadas) return;
    if (mapa_detalle_cliente) mapa_detalle_cliente.remove();
    mapa_detalle_cliente = L.map("mapa-detalle-cliente").setView([cliente.latitud, cliente.longitud], 16);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {attribution: "© OpenStreetMap contributors"}).addTo(mapa_detalle_cliente);
    marcador_detalle_cliente = L.marker([cliente.latitud, cliente.longitud]).addTo(mapa_detalle_cliente);
    const popup = document.createElement("div");
    popup.appendChild(crear_elemento("strong", cliente.nombre_negocio || "Cliente"));
    if (cliente.direccion) popup.appendChild(crear_elemento("div", cliente.direccion));
    marcador_detalle_cliente.bindPopup(popup).openPopup();
    mapa_detalle_cliente.invalidateSize();
}

function limpiar_mapa_detalle() {
    if (mapa_detalle_cliente) mapa_detalle_cliente.remove();
    mapa_detalle_cliente = null;
    marcador_detalle_cliente = null;
}

function cerrar_detalle_y_luego(callback) {
    const elemento = por_id("modal-detalle-cliente");
    preservar_detalle_al_cerrar = true;
    elemento.addEventListener("hidden.bs.modal", () => {
        callback();
        preservar_detalle_al_cerrar = false;
    }, {once: true});
    modal_detalle_cliente.hide();
}

function renderizar_clientes_vendedor(contenedor, clientes) {
    contenedor.replaceChildren();
    if (!clientes.length) {
        contenedor.appendChild(crear_elemento("p", "No hay clientes con estos filtros.", "text-muted small mb-0"));
        return;
    }
    const lista = crear_elemento("div", "", "list-group list-group-flush clientes-vendedor-lista");
    clientes.forEach((cliente) => {
        const fila = crear_elemento("div", "", "list-group-item px-0");
        const principal = crear_elemento("div", "", "d-flex flex-wrap justify-content-between align-items-center gap-2");
        const datos = crear_elemento("div", "");
        datos.appendChild(crear_elemento("strong", cliente.nombre_negocio || "—"));
        datos.appendChild(crear_elemento("div", [cliente.direccion, cliente.telefono].filter(Boolean).join(" · ") || "Sin dirección ni teléfono", "small text-muted"));
        datos.appendChild(crear_elemento("div", [cliente.zona?.nombre, cliente.ruta_detalle?.nombre].filter(Boolean).join(" · ") || "Sin zona ni ruta", "small text-muted"));
        principal.append(datos, crear_celda_dia(cliente.dia_visita).firstChild);
        fila.appendChild(principal);
        fila.appendChild(crear_elemento("div", cliente.activo ? "Activo" : "Desactivado", `small ${cliente.activo ? "text-success" : "text-secondary"}`));
        const acciones = crear_elemento("div", "", "mt-2");
        acciones.appendChild(crear_boton_accion("btn-outline-primary", "Ver detalle del cliente", "bi-eye", cliente, "detalle"));
        fila.appendChild(acciones);
        lista.appendChild(fila);
    });
    contenedor.appendChild(lista);
}

async function cargar_clientes_de_vendedor(vendedorId, dia = "") {
    const contenedor = por_id(`clientes-vendedor-${vendedorId}`);
    if (!contenedor) return;
    contenedor.replaceChildren(crear_elemento("p", "Cargando clientes...", "text-muted small mb-0"));
    const parametros = new URLSearchParams({estado: por_id("filtro-estado-clientes").value, vendedor_id: vendedorId, limite: "100", pagina: "1"});
    if (dia) parametros.set("dia_visita", dia);
    const documento = por_id("filtro-documento-clientes").value;
    if (documento) parametros.set("documento", documento);
    const zona = por_id("filtro-zona-clientes").value;
    const ruta = por_id("filtro-ruta-clientes").value;
    if (zona) parametros.set("zona_id", zona);
    if (ruta) parametros.set("ruta_id", ruta);
    try {
        const respuesta = await fetchConToken(`/api/clientes/gestion?${parametros}`);
        if (!respuesta.ok) throw new Error(await leer_error_respuesta(respuesta, "No se pudieron cargar los clientes."));
        const datos = await respuesta.json();
        renderizar_clientes_vendedor(contenedor, datos.clientes || []);
    } catch (error) {
        contenedor.replaceChildren(crear_elemento("p", error.message || "No se pudieron cargar los clientes.", "text-danger small mb-0"));
    }
}

function crear_tarjeta_vendedor(vendedor) {
    const columna = crear_elemento("div", "", "col-12 col-xl-6");
    const tarjeta = crear_elemento("article", "", "tarjeta-vendedor-clientes h-100");
    const cabecera = crear_elemento("div", "", "d-flex flex-wrap justify-content-between align-items-start gap-2");
    const titulo = crear_elemento("button", "", "btn btn-link p-0 text-start enlace-vendedor-clientes");
    titulo.type = "button";
    titulo.dataset.vendedorId = vendedor.id;
    titulo.dataset.accionVendedor = "todos";
    titulo.appendChild(crear_elemento("span", vendedor.nombre || "Vendedor"));
    const resumen = crear_elemento("span", `${vendedor.total_clientes} cliente(s)`, "d-block text-muted small");
    titulo.appendChild(resumen);
    cabecera.appendChild(titulo);
    if (!vendedor.usuario_activo) cabecera.appendChild(crear_elemento("span", "Usuario inactivo", "badge text-bg-secondary"));
    tarjeta.appendChild(cabecera);
    const chips = crear_elemento("div", "", "d-flex flex-wrap gap-1 mt-3 clientes-chips-vendedor");
    DIAS_CLIENTES.slice(0, 6).forEach((dia) => chips.appendChild(crear_chip_vendedor(vendedor.id, dia, vendedor.conteo_por_dia?.[dia] || 0)));
    if ((vendedor.conteo_por_dia?.DOMINGO || 0) > 0) chips.appendChild(crear_chip_vendedor(vendedor.id, "DOMINGO", vendedor.conteo_por_dia.DOMINGO));
    tarjeta.appendChild(chips);
    tarjeta.appendChild(crear_elemento("div", "", "mt-3 clientes-vendedor-desplegados")).id = `clientes-vendedor-${vendedor.id}`;
    columna.appendChild(tarjeta);
    return columna;
}

function crear_chip_vendedor(vendedorId, dia, cantidad) {
    const boton = crear_elemento("button", `${nombre_dia(dia)} (${cantidad})`, "btn btn-sm btn-outline-secondary");
    boton.type = "button";
    boton.dataset.vendedorId = vendedorId;
    boton.dataset.diaVendedor = dia;
    boton.setAttribute("aria-label", `Ver clientes del ${nombre_dia(dia)}`);
    return boton;
}

function crear_tarjeta_sin_asignar(total) {
    const columna = crear_elemento("div", "", "col-12");
    const tarjeta = crear_elemento("article", "", "tarjeta-vendedor-clientes tarjeta-sin-asignar");
    const titulo = crear_elemento("button", "Sin vendedor asignado", "btn btn-link p-0 text-start enlace-vendedor-clientes");
    titulo.type = "button";
    titulo.dataset.vendedorId = "sin_asignar";
    titulo.dataset.accionVendedor = "todos";
    tarjeta.append(titulo, crear_elemento("span", `${total} cliente(s)`, "d-block text-muted small"));
    tarjeta.appendChild(crear_elemento("div", "", "mt-3 clientes-vendedor-desplegados")).id = "clientes-vendedor-sin_asignar";
    columna.appendChild(tarjeta);
    return columna;
}

function renderizar_por_vendedor(datos) {
    const contenedor = por_id("clientes-por-vendedor-contenedor");
    contenedor.replaceChildren();
    const vendedores = datos.vendedores || [];
    vendedores.forEach((vendedor) => contenedor.appendChild(crear_tarjeta_vendedor(vendedor)));
    if ((datos.sin_asignar?.total_clientes || 0) > 0) contenedor.appendChild(crear_tarjeta_sin_asignar(datos.sin_asignar.total_clientes));
    por_id("clientes-vendedor-vacio").classList.toggle("d-none", vendedores.length > 0 || (datos.sin_asignar?.total_clientes || 0) > 0);
}

function llenar_filtro_vendedores(vendedores) {
    const selector = por_id("filtro-vendedor-clientes");
    const valorAnterior = selector.value;
    selector.replaceChildren();
    selector.appendChild(new Option("Todos los vendedores", ""));
    selector.appendChild(new Option("Sin vendedor asignado", "sin_asignar"));
    (vendedores || []).forEach((vendedor) => selector.appendChild(new Option(vendedor.nombre, vendedor.id)));
    selector.value = [...selector.options].some((opcion) => opcion.value === valorAnterior) ? valorAnterior : "";
}

async function cargar_gestion_clientes() {
    const respuesta = await fetchConToken(`/api/clientes/gestion?${filtros_gestion().toString()}`);
    if (!respuesta.ok) throw new Error(await leer_error_respuesta(respuesta, "No se pudieron cargar los clientes."));
    const datos = await respuesta.json();
    if (!Array.isArray(datos.clientes) || !datos.resumen) throw new Error("La respuesta de clientes no tiene el formato esperado.");
    clientes_cargados = datos.clientes;
    total_resultados_clientes = Number(respuesta.headers.get("X-Total-Resultados") || 0);
    renderizar_tabla_clientes();
    renderizar_paginacion();
    actualizar_resumen(datos.resumen);
}

async function cargar_por_vendedor() {
    const parametros = new URLSearchParams({estado: por_id("filtro-estado-clientes").value});
    const documento = por_id("filtro-documento-clientes").value;
    if (documento) parametros.set("documento", documento);
    const zona = por_id("filtro-zona-clientes").value;
    const ruta = por_id("filtro-ruta-clientes").value;
    if (zona) parametros.set("zona_id", zona);
    if (ruta) parametros.set("ruta_id", ruta);
    const respuesta = await fetchConToken(`/api/clientes/gestion/por-vendedor?${parametros}`);
    if (!respuesta.ok) throw new Error(await leer_error_respuesta(respuesta, "No se pudo cargar el resumen por vendedor."));
    const datos = await respuesta.json();
    llenar_filtro_vendedores(datos.vendedores);
    renderizar_por_vendedor(datos);
}

async function cargar_filtros_rutas() {
    const [zonasRespuesta, rutasRespuesta] = await Promise.all([
        fetchConToken("/api/rutas/zonas"),
        fetchConToken("/api/rutas"),
    ]);
    if (!zonasRespuesta.ok || !rutasRespuesta.ok) throw new Error("No se pudieron cargar zonas y rutas.");
    const zonas = await zonasRespuesta.json();
    const rutasDatos = await rutasRespuesta.json();
    const rutas = Array.isArray(rutasDatos) ? rutasDatos : (rutasDatos.rutas || []);
    const zonaSelector = por_id("filtro-zona-clientes");
    const rutaSelector = por_id("filtro-ruta-clientes");
    const zonaAnterior = zonaSelector.value;
    const rutaAnterior = rutaSelector.value;
    zonaSelector.replaceChildren(new Option("Todas las zonas", ""));
    (Array.isArray(zonas) ? zonas : (zonas.zonas || [])).forEach((zona) => zonaSelector.appendChild(new Option(zona.nombre, zona.id)));
    zonaSelector.value = [...zonaSelector.options].some((opcion) => opcion.value === zonaAnterior) ? zonaAnterior : "";
    rutaSelector.replaceChildren(new Option("Todas las rutas", ""));
    rutas.forEach((ruta) => rutaSelector.appendChild(new Option(ruta.zona ? `${ruta.zona.nombre} · ${ruta.nombre}` : ruta.nombre, ruta.id)));
    rutaSelector.value = [...rutaSelector.options].some((opcion) => opcion.value === rutaAnterior) ? rutaAnterior : "";
}

async function cargar_todo() {
    por_id("clientes-cargando").classList.remove("d-none");
    por_id("clientes-vendedor-cargando").classList.remove("d-none");
    ocultar_error_clientes();
    const resultados = [];
    try { await cargar_filtros_rutas(); } catch (error) { resultados.push({status: "rejected", reason: error}); }
    resultados.push(...await Promise.allSettled([cargar_gestion_clientes(), cargar_por_vendedor()]));
    const fallos = resultados.filter((resultado) => resultado.status === "rejected");
    if (fallos.length) mostrar_error_clientes(fallos[0].reason?.message || "No se pudieron cargar los clientes.");
    por_id("clientes-cargando").classList.add("d-none");
    por_id("clientes-vendedor-cargando").classList.add("d-none");
}

function construir_datos_edicion_cliente() {
    const campos = {
        nombre_negocio: por_id("editar-nombre-negocio").value.trim(),
        representante: por_id("editar-representante").value.trim(),
        telefono: por_id("editar-telefono").value.trim(),
        direccion: por_id("editar-direccion").value.trim(),
        ruta: por_id("editar-ruta").value.trim(),
    };
    const datos = Object.fromEntries(Object.entries(campos).filter(([, valor]) => valor));
    const tipo = por_id("editar-tipo-documento").value;
    datos.tipo_documento = tipo;
    if (tipo !== "SIN_DOCUMENTO") {
        datos.numero_documento = por_id("editar-numero-documento").value.trim();
        if (tipo === "RUC") {
            datos.razon_social = por_id("editar-razon-social").value.trim();
            datos.direccion_fiscal = por_id("editar-direccion-fiscal").value.trim();
        }
    }
    return datos;
}

async function enviar_edicion_cliente(datosActualizacion) {
    const clienteId = por_id("editar-cliente-id").value;
    const respuesta = await fetchConToken(`/api/clientes/${clienteId}`, {
        method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(datosActualizacion),
    });
    if (!respuesta.ok) {
        const error = await leer_datos_error(respuesta, "No se pudo actualizar el cliente.");
        if (respuesta.status === 409 && error.codigo === "DOCUMENTO_DUPLICADO") {
            datos_edicion_pendientes_duplicado = datosActualizacion;
            por_id("texto-confirmar-documento-duplicado").textContent = `${error.mensaje} ¿Deseas guardar de todos modos?`;
            modal_confirmar_documento_duplicado.show();
            return false;
        }
        mostrar_error_documento_formulario(error.mensaje);
        return false;
    }
    modal_editar_cliente.hide();
    mostrar_exito_clientes("Cliente actualizado correctamente.");
    await cargar_todo();
    if (detalle_cliente_id) abrir_detalle_cliente(detalle_cliente_id);
    return true;
}

async function guardar_edicion_cliente(evento) {
    evento.preventDefault();
    limpiar_errores_documento_formulario();
    const boton = por_id("form-editar-cliente").querySelector("button[type='submit']");
    const datosActualizacion = construir_datos_edicion_cliente();
    if (!datosActualizacion.nombre_negocio) {
        mostrar_error_documento_formulario("El nombre del negocio es obligatorio.");
        return;
    }
    if (!validar_documento_edicion()) return;
    boton.disabled = true;
    try {
        await enviar_edicion_cliente(datosActualizacion);
    } catch (error) {
        mostrar_error_documento_formulario(error.message || "No se pudo actualizar el cliente.");
    } finally {
        boton.disabled = false;
    }
}

async function confirmar_documento_duplicado() {
    if (!datos_edicion_pendientes_duplicado) return;
    const boton = por_id("btn-confirmar-documento-duplicado");
    boton.disabled = true;
    try {
        await enviar_edicion_cliente({
            ...datos_edicion_pendientes_duplicado,
            confirmar_duplicado: true,
        });
        datos_edicion_pendientes_duplicado = null;
        modal_confirmar_documento_duplicado.hide();
    } catch (error) {
        mostrar_error_documento_formulario(error.message || "No se pudo actualizar el cliente.");
    } finally {
        boton.disabled = false;
    }
}

async function confirmar_cambio_estado() {
    if (!cliente_pendiente_estado) return;
    const cliente = cliente_pendiente_estado;
    const activo = cliente.activo === true;
    const boton = por_id("btn-confirmar-estado");
    boton.disabled = true;
    try {
        const respuesta = await fetchConToken(activo ? `/api/clientes/${cliente.id}` : `/api/clientes/${cliente.id}/reactivar`, {method: activo ? "DELETE" : "POST"});
        if (!respuesta.ok) throw new Error(await leer_error_respuesta(respuesta, "No se pudo actualizar el estado del cliente."));
        modal_confirmar_estado.hide();
        cliente_pendiente_estado = null;
        mostrar_exito_clientes(activo ? "Cliente desactivado correctamente." : "Cliente reactivado correctamente.");
        await cargar_todo();
        if (detalle_cliente_id) abrir_detalle_cliente(detalle_cliente_id);
    } catch (error) {
        mostrar_error_clientes(error.message || "No se pudo actualizar el estado del cliente.");
    } finally {
        boton.disabled = false;
    }
}

function cambiar_vista(vista) {
    const general = vista === "general";
    por_id("panel-clientes-general").classList.toggle("d-none", !general);
    por_id("panel-clientes-vendedor").classList.toggle("d-none", general);
    por_id("tab-clientes-general").classList.toggle("active", general);
    por_id("tab-clientes-vendedor").classList.toggle("active", !general);
    por_id("tab-clientes-general").setAttribute("aria-selected", general ? "true" : "false");
    por_id("tab-clientes-vendedor").setAttribute("aria-selected", general ? "false" : "true");
}

document.addEventListener("DOMContentLoaded", () => {
    modal_editar_cliente = new bootstrap.Modal(por_id("modal-editar-cliente"));
    modal_confirmar_estado = new bootstrap.Modal(por_id("modal-confirmar-estado"));
    modal_confirmar_documento_duplicado = new bootstrap.Modal(por_id("modal-confirmar-documento-duplicado"));
    modal_detalle_cliente = new bootstrap.Modal(por_id("modal-detalle-cliente"));

    por_id("filtro-estado-clientes").addEventListener("change", () => { pagina_clientes = 1; cargar_todo(); });
    por_id("filtro-vendedor-clientes").addEventListener("change", () => { pagina_clientes = 1; cargar_todo(); });
    por_id("filtro-zona-clientes").addEventListener("change", () => { pagina_clientes = 1; cargar_todo(); });
    por_id("filtro-ruta-clientes").addEventListener("change", () => { pagina_clientes = 1; cargar_todo(); });
    por_id("filtro-dia-clientes").addEventListener("change", () => { pagina_clientes = 1; cargar_todo(); });
    por_id("filtro-documento-clientes").addEventListener("change", () => { pagina_clientes = 1; cargar_todo(); });
    por_id("buscador-tabla-clientes").addEventListener("input", () => {
        clearTimeout(temporizador_busqueda);
        temporizador_busqueda = setTimeout(() => { pagina_clientes = 1; cargar_todo(); }, 350);
    });
    por_id("btn-limpiar-filtros-clientes").addEventListener("click", () => {
        por_id("filtro-estado-clientes").value = "activos";
        por_id("filtro-vendedor-clientes").value = "";
        por_id("filtro-zona-clientes").value = "";
        por_id("filtro-ruta-clientes").value = "";
        por_id("filtro-dia-clientes").value = "";
        por_id("filtro-documento-clientes").value = "";
        por_id("buscador-tabla-clientes").value = "";
        pagina_clientes = 1;
        cargar_todo();
    });
    por_id("clientes-dias-botones").addEventListener("click", (evento) => {
        const boton = evento.target.closest("button[data-dia]");
        if (!boton) return;
        const dia = boton.dataset.dia;
        const selector = por_id("filtro-dia-clientes");
        selector.value = selector.value === dia ? "" : dia;
        pagina_clientes = 1;
        cargar_todo();
    });
    por_id("clientes-documentos-botones").addEventListener("click", (evento) => {
        const boton = evento.target.closest("button[data-documento]");
        if (!boton) return;
        const selector = por_id("filtro-documento-clientes");
        const tipo = boton.dataset.documento;
        selector.value = selector.value === tipo ? "" : tipo;
        pagina_clientes = 1;
        cargar_todo();
    });
    por_id("clientes-paginacion").addEventListener("click", (evento) => {
        const boton = evento.target.closest("button[data-pagina]");
        if (!boton || boton.disabled) return;
        pagina_clientes = Number(boton.dataset.pagina);
        cargar_gestion_clientes().catch((error) => mostrar_error_clientes(error.message));
    });
    document.querySelectorAll("[data-vista-clientes]").forEach((boton) => boton.addEventListener("click", () => cambiar_vista(boton.dataset.vistaClientes)));
    por_id("cuerpo-tabla-clientes").addEventListener("click", (evento) => {
        const boton = evento.target.closest("button[data-cliente-id]");
        if (!boton || boton.disabled) return;
        const cliente = obtener_cliente_por_id(boton.dataset.clienteId);
        if (!cliente) return;
        if (boton.dataset.accion === "detalle") abrir_detalle_cliente(cliente.id);
        if (boton.dataset.accion === "editar") abrir_modal_edicion(cliente);
        if (boton.dataset.accion === "cambiar-estado") abrir_confirmacion_estado(cliente);
    });
    por_id("clientes-por-vendedor-contenedor").addEventListener("click", (evento) => {
        const botonDetalle = evento.target.closest("button[data-accion='detalle'][data-cliente-id]");
        if (botonDetalle) {
            abrir_detalle_cliente(botonDetalle.dataset.clienteId);
            return;
        }
        const control = evento.target.closest("[data-vendedor-id]");
        if (!control) return;
        const vendedorId = control.dataset.vendedorId;
        if (control.dataset.diaVendedor) cargar_clientes_de_vendedor(vendedorId, control.dataset.diaVendedor);
        if (control.dataset.accionVendedor === "todos") cargar_clientes_de_vendedor(vendedorId);
    });
    por_id("form-editar-cliente").addEventListener("submit", guardar_edicion_cliente);
    por_id("editar-tipo-documento").addEventListener("change", () => {
        actualizar_campos_documento_edicion();
        limpiar_errores_documento_formulario();
    });
    por_id("editar-numero-documento").addEventListener("input", (evento) => {
        evento.target.value = evento.target.value.replace(/\D/g, "");
    });
    por_id("btn-confirmar-estado").addEventListener("click", confirmar_cambio_estado);
    por_id("btn-confirmar-documento-duplicado").addEventListener("click", confirmar_documento_duplicado);
    por_id("modal-confirmar-documento-duplicado").addEventListener("hidden.bs.modal", () => {
        datos_edicion_pendientes_duplicado = null;
    });
    por_id("clientes-reintentar").addEventListener("click", cargar_todo);
    por_id("detalle-cliente-reintentar").addEventListener("click", cargar_detalle_cliente);
    por_id("modal-detalle-cliente").addEventListener("shown.bs.modal", () => {
        if (detalle_cliente_datos?.cliente?.tiene_coordenadas) inicializar_mapa_detalle();
    });
    por_id("modal-detalle-cliente").addEventListener("hidden.bs.modal", () => {
        limpiar_mapa_detalle();
        if (!preservar_detalle_al_cerrar) {
            detalle_cliente_id = null;
            detalle_cliente_datos = null;
        }
    });
    por_id("btn-detalle-cliente-editar").addEventListener("click", () => {
        if (!detalle_cliente_datos?.cliente) return;
        const cliente = detalle_cliente_datos.cliente;
        cerrar_detalle_y_luego(() => abrir_modal_edicion(cliente));
    });
    por_id("btn-detalle-cliente-estado").addEventListener("click", () => {
        if (!detalle_cliente_datos?.cliente) return;
        const cliente = detalle_cliente_datos.cliente;
        cerrar_detalle_y_luego(() => abrir_confirmacion_estado(cliente));
    });
    cambiar_vista("general");
    cargar_todo();
});
