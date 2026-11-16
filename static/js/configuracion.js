"use strict";

const CFG_MAX_FOTO = 2 * 1024 * 1024;
const CFG_SOPORTE = {telefono: "[NO REGISTRADO]", correo: "[NO REGISTRADO]"};
let cfgPerfil = null;
let cfgFotoUrl = null;
let cfgDesarrollador = "";

function cfgMostrarDesarrollador(valor) {
    cfgDesarrollador = typeof valor === "string" ? valor.trim() : "";
    const lineaSistema = cfgEl("cfg-sistema-desarrollador-linea");
    const valorSistema = cfgEl("cfg-sistema-desarrollador");
    const lineaAyuda = cfgEl("cfg-ayuda-desarrollador-linea");
    const valorAyuda = cfgEl("cfg-ayuda-desarrollador");
    if (!lineaSistema || !valorSistema || !lineaAyuda || !valorAyuda) return;
    valorSistema.textContent = cfgDesarrollador;
    valorAyuda.textContent = cfgDesarrollador;
    lineaSistema.hidden = !cfgDesarrollador;
    lineaAyuda.hidden = !cfgDesarrollador;
}

function cfgEl(id) {
    return document.getElementById(id);
}

function cfgMostrarMensaje(mensaje, tipo = "info") {
    const elemento = cfgEl("cfg-mensaje");
    if (!elemento) return;
    elemento.className = `alert alert-${tipo}`;
    elemento.textContent = mensaje;
}

function cfgOcultarMensaje() {
    const elemento = cfgEl("cfg-mensaje");
    if (elemento) elemento.classList.add("d-none");
}

function cfgBotonCargando(boton, cargando, texto) {
    if (!boton) return;
    if (cargando) {
        boton.dataset.cfgTexto = boton.textContent;
        boton.disabled = true;
        boton.textContent = "Guardando...";
    } else {
        boton.disabled = false;
        boton.textContent = texto || boton.dataset.cfgTexto || "Guardar";
    }
}

async function cfgMensajeRespuesta(respuesta, respaldo) {
    try {
        const datos = await respuesta.json();
        const mensaje = datos.mensaje || respaldo;
        return datos.reintentar_en_segundos ? `${mensaje}. Intenta nuevamente en ${datos.reintentar_en_segundos} segundos.` : mensaje;
    } catch (error) {
        return respaldo;
    }
}

async function cfgFetchJson(url, opciones = {}, respaldo = "No se pudo completar la operación.") {
    const respuesta = await fetchConToken(url, opciones);
    if (!respuesta.ok) {
        const mensaje = await cfgMensajeRespuesta(respuesta, respaldo);
        const error = new Error(mensaje);
        error.status = respuesta.status;
        throw error;
    }
    return respuesta.json();
}

function cfgIniciales(nombre) {
    const partes = String(nombre || "Usuario").trim().split(/\s+/).filter(Boolean);
    return partes.slice(0, 2).map((parte) => parte.charAt(0).toUpperCase()).join("") || "U";
}

function cfgFormatearFecha(valor) {
    if (!valor) return "—";
    const fecha = new Date(valor);
    if (Number.isNaN(fecha.getTime())) return "—";
    return new Intl.DateTimeFormat("es-PE", {
        timeZone: "America/Lima", day: "2-digit", month: "2-digit", year: "numeric",
        hour: "2-digit", minute: "2-digit", hour12: false,
    }).format(fecha);
}

function cfgActualizarFoto(url) {
    const imagen = cfgEl("cfg-foto-preview");
    const iniciales = cfgEl("cfg-foto-iniciales");
    if (!imagen || !iniciales) return;
    if (cfgFotoUrl) URL.revokeObjectURL(cfgFotoUrl);
    cfgFotoUrl = url || null;
    if (url) {
        imagen.src = url;
        imagen.classList.remove("d-none");
        iniciales.classList.add("d-none");
    } else {
        imagen.removeAttribute("src");
        imagen.classList.add("d-none");
        iniciales.classList.remove("d-none");
    }
}

async function cfgCargarFoto() {
    const respuesta = await fetchConToken("/api/cuenta/foto");
    if (respuesta.status === 404) {
        cfgActualizarFoto(null);
        return;
    }
    if (!respuesta.ok) throw new Error(await cfgMensajeRespuesta(respuesta, "No se pudo cargar la foto."));
    cfgActualizarFoto(URL.createObjectURL(await respuesta.blob()));
}

function cfgActualizarPerfil(datos) {
    cfgPerfil = datos;
    cfgEl("cfg-nombre").value = datos.nombre || "";
    cfgEl("cfg-usuario").value = datos.usuario || "";
    cfgEl("cfg-rol").value = datos.rol || "";
    cfgEl("cfg-telefono").value = datos.telefono || "";
    cfgEl("cfg-foto-iniciales").textContent = cfgIniciales(datos.nombre);
    cfgEl("cfg-ultimo-login").textContent = cfgFormatearFecha(datos.ultimo_login_en);
    cfgEl("cfg-password-cambiado").textContent = cfgFormatearFecha(datos.password_cambiado_en);
    cfgEl("cfg-btn-quitar-foto").disabled = !datos.tiene_foto;
}

async function cfgCargarPerfil() {
    const cargando = cfgEl("cfg-perfil-cargando");
    cargando.classList.remove("d-none");
    try {
        const datos = await cfgFetchJson("/api/cuenta/perfil", {}, "No se pudo cargar tu perfil.");
        cfgActualizarPerfil(datos);
        if (datos.tiene_foto) await cfgCargarFoto();
        else cfgActualizarFoto(null);
    } catch (error) {
        cfgMostrarMensaje(error.message, "danger");
    } finally {
        cargando.classList.add("d-none");
    }
}

function cfgTelefonoValido(valor) {
    return valor === "" || (/^[0-9+ ]{6,20}$/.test(valor) && /[0-9]/.test(valor));
}

async function cfgGuardarPerfil(evento) {
    evento.preventDefault();
    cfgOcultarMensaje();
    const telefono = cfgEl("cfg-telefono").value.trim();
    const error = cfgEl("cfg-telefono-error");
    if (!cfgTelefonoValido(telefono)) {
        error.textContent = "El teléfono debe tener entre 6 y 20 caracteres y solo usar dígitos, + o espacios.";
        error.classList.remove("d-none");
        return;
    }
    error.classList.add("d-none");
    const boton = cfgEl("cfg-btn-guardar-perfil");
    cfgBotonCargando(boton, true);
    try {
        const datos = await cfgFetchJson("/api/cuenta/perfil", {
            method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({telefono: telefono || null}),
        }, "No se pudo actualizar el perfil.");
        cfgEl("cfg-telefono").value = datos.telefono || "";
        cfgMostrarMensaje(datos.mensaje || "Perfil actualizado correctamente.", "success");
    } catch (errorCarga) {
        cfgMostrarMensaje(errorCarga.message, "danger");
    } finally {
        cfgBotonCargando(boton, false, "Guardar");
    }
}

async function cfgLeerArchivoValido(archivo) {
    if (!archivo) return null;
    if (archivo.size > CFG_MAX_FOTO) throw new Error("La foto no puede superar los 2 MB.");
    const bytes = new Uint8Array(await archivo.slice(0, 12).arrayBuffer());
    const jpeg = bytes.length >= 3 && bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff;
    const png = bytes.length >= 8 && bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4e && bytes[3] === 0x47 && bytes[4] === 0x0d && bytes[5] === 0x0a && bytes[6] === 0x1a && bytes[7] === 0x0a;
    const webp = bytes.length >= 12 && String.fromCharCode(...bytes.slice(0, 4)) === "RIFF" && String.fromCharCode(...bytes.slice(8, 12)) === "WEBP";
    if (!jpeg && !png && !webp) throw new Error("La foto debe ser JPEG, PNG o WEBP válida.");
    return archivo;
}

async function cfgSubirFoto(archivo) {
    const boton = cfgEl("cfg-btn-quitar-foto");
    try {
        const valido = await cfgLeerArchivoValido(archivo);
        const vista = URL.createObjectURL(valido);
        cfgActualizarFoto(vista);
        cfgFotoUrl = vista;
        const form = new FormData();
        form.append("foto", valido);
        const respuesta = await fetchConToken("/api/cuenta/foto", {method: "POST", body: form});
        if (!respuesta.ok) throw new Error(await cfgMensajeRespuesta(respuesta, "No se pudo guardar la foto."));
        const datos = await respuesta.json();
        cfgEl("cfg-btn-quitar-foto").disabled = false;
        if (cfgPerfil) cfgPerfil.tiene_foto = true;
        cfgMostrarMensaje(datos.mensaje || "Foto de perfil actualizada.", "success");
    } catch (error) {
        cfgMostrarMensaje(error.message, "danger");
        if (cfgPerfil?.tiene_foto) {
            try { await cfgCargarFoto(); } catch (errorCarga) { cfgActualizarFoto(null); }
        } else cfgActualizarFoto(null);
    } finally {
        boton.disabled = !(cfgPerfil?.tiene_foto);
    }
}

async function cfgQuitarFoto() {
    const boton = cfgEl("cfg-btn-quitar-foto");
    if (boton.disabled || !window.confirm("¿Quieres quitar tu foto de perfil?")) return;
    boton.disabled = true;
    try {
        const datos = await cfgFetchJson("/api/cuenta/foto", {method: "DELETE"}, "No se pudo quitar la foto.");
        cfgActualizarFoto(null);
        if (cfgPerfil) cfgPerfil.tiene_foto = false;
        cfgMostrarMensaje(datos.mensaje || "Foto de perfil eliminada.", "success");
    } catch (error) {
        boton.disabled = false;
        cfgMostrarMensaje(error.message, "danger");
    }
}

function cfgActualizarRequisitos() {
    const nueva = cfgEl("cfg-password-nueva").value;
    const confirmacion = cfgEl("cfg-password-confirmacion").value;
    const requisitos = {
        "cfg-req-longitud": nueva.length >= 8,
        "cfg-req-letra": /[A-Za-z]/.test(nueva),
        "cfg-req-numero": /[0-9]/.test(nueva),
        "cfg-req-coincide": nueva !== "" && nueva === confirmacion,
    };
    Object.entries(requisitos).forEach(([id, valido]) => cfgEl(id).classList.toggle("cumplido", valido));
}

async function cfgGuardarPassword(evento) {
    evento.preventDefault();
    cfgOcultarMensaje();
    cfgEl("cfg-password-error").classList.add("d-none");
    const boton = cfgEl("cfg-btn-guardar-password");
    cfgBotonCargando(boton, true, "Cambiar contraseña");
    try {
        const nueva = cfgEl("cfg-password-nueva").value;
        const confirmacion = cfgEl("cfg-password-confirmacion").value;
        if (nueva.length < 8 || !/[A-Za-z]/.test(nueva) || !/[0-9]/.test(nueva)) throw new Error("La nueva contraseña debe cumplir todos los requisitos.");
        if (nueva !== confirmacion) throw new Error("La confirmación no coincide.");
        const datos = await cfgFetchJson("/api/cuenta/password", {
            method: "PUT", headers: {"Content-Type": "application/json"},
            body: JSON.stringify({password_actual: cfgEl("cfg-password-actual").value, password_nueva: nueva, confirmacion}),
        }, "No se pudo cambiar la contraseña.");
        cfgEl("cfg-form-password").reset();
        cfgActualizarRequisitos();
        cfgEl("cfg-password-error").classList.add("d-none");
        cfgMostrarMensaje(datos.mensaje || "Contraseña actualizada correctamente.", "success");
        await cfgCargarPerfil();
    } catch (error) {
        const mensaje = error.status === 429 && error.message ? error.message : error.message;
        cfgEl("cfg-password-error").textContent = mensaje;
        cfgEl("cfg-password-error").classList.remove("d-none");
    } finally {
        cfgBotonCargando(boton, false, "Cambiar contraseña");
    }
}

async function cfgCargarSistema() {
    const cargando = cfgEl("cfg-sistema-cargando");
    cargando.classList.remove("d-none");
    try {
        const datos = await cfgFetchJson("/api/sistema/info", {}, "No se pudo cargar la información del sistema.");
        cfgMostrarDesarrollador(datos.desarrollador);
        cfgEl("cfg-sistema-version").textContent = datos.version || "—";
        cfgEl("cfg-sistema-nombre").textContent = datos.nombre_sistema || "—";
        cfgEl("cfg-sistema-empresa").textContent = datos.empresa || "—";
        cfgEl("cfg-sistema-hora").textContent = cfgFormatearFecha(datos.hora_servidor);
        cfgEl("cfg-sistema-zona").textContent = datos.zona_horaria || "America/Lima";
        const estado = cfgEl("cfg-sistema-bd");
        estado.textContent = datos.base_datos === "operativa" ? "Operativa" : "No disponible";
        estado.className = `cfg-estado-bd ${datos.base_datos === "operativa" ? "operativa" : "no-disponible"}`;
    } catch (error) {
        cfgMostrarDesarrollador("");
        cfgMostrarMensaje(error.message, "danger");
    } finally {
        cargando.classList.add("d-none");
    }
}

function cfgActivarTab(tab) {
    const permitido = ["perfil", "seguridad", "sistema", "ayuda", "legal"].includes(tab) ? tab : "perfil";
    document.querySelectorAll("[data-cfg-tab]").forEach((boton) => boton.classList.toggle("active", boton.dataset.cfgTab === permitido));
    document.querySelectorAll("[data-cfg-panel]").forEach((panel) => panel.classList.toggle("d-none", panel.dataset.cfgPanel !== permitido));
    window.history.replaceState(null, "", `#${permitido}`);
    if (permitido === "sistema" || permitido === "ayuda") cfgCargarSistema();
}

document.addEventListener("DOMContentLoaded", () => {
    if (!cfgEl("cfg-app")) return;
    cfgEl("cfg-soporte-telefono").textContent = CFG_SOPORTE.telefono;
    cfgEl("cfg-soporte-correo").textContent = CFG_SOPORTE.correo;
    document.querySelectorAll("[data-cfg-tab]").forEach((boton) => boton.addEventListener("click", () => cfgActivarTab(boton.dataset.cfgTab)));
    cfgEl("cfg-form-perfil").addEventListener("submit", cfgGuardarPerfil);
    cfgEl("cfg-foto-archivo").addEventListener("change", (evento) => { const archivo = evento.target.files[0]; evento.target.value = ""; if (archivo) cfgSubirFoto(archivo); });
    cfgEl("cfg-btn-quitar-foto").addEventListener("click", cfgQuitarFoto);
    cfgEl("cfg-form-password").addEventListener("submit", cfgGuardarPassword);
    ["cfg-password-nueva", "cfg-password-confirmacion"].forEach((id) => cfgEl(id).addEventListener("input", cfgActualizarRequisitos));
    document.querySelectorAll(".cfg-toggle-password").forEach((boton) => boton.addEventListener("click", () => { const campo = cfgEl(boton.dataset.cfgPassword); const mostrar = campo.type === "password"; campo.type = mostrar ? "text" : "password"; boton.textContent = mostrar ? "Ocultar" : "Mostrar"; }));
    cfgEl("cfg-btn-actualizar-sistema").addEventListener("click", cfgCargarSistema);
    cfgEl("cfg-btn-cerrar-sesion").addEventListener("click", cerrarSesion);
    cfgActivarTab(window.location.hash.slice(1));
    cfgCargarPerfil();
});
