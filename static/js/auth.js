"use strict";

let temporizadorExpiracion;

function obtenerToken() {
    return localStorage.getItem("token");
}

function obtenerUsuario() {
    const usuarioGuardado = localStorage.getItem("usuario");
    if (!usuarioGuardado) {
        return null;
    }

    try {
        return JSON.parse(usuarioGuardado);
    } catch (error) {
        console.error("No se pudo leer la sesión guardada:", error);
        return null;
    }
}

function atributosCookieDashboard(maxAge) {
    const secure = window.location.protocol === "https:" ? "; Secure" : "";
    return `Path=/; SameSite=Lax; Max-Age=${maxAge}${secure}`;
}

function payloadToken(token) {
    try {
        const fragmento = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
        return JSON.parse(atob(fragmento));
    } catch (error) {
        return null;
    }
}

function tokenExpirado(token) {
    const payload = payloadToken(token);
    return !payload || typeof payload.exp !== "number" || payload.exp <= Math.floor(Date.now() / 1000);
}

function programarCierrePorExpiracion(token) {
    clearTimeout(temporizadorExpiracion);
    const payload = payloadToken(token);
    if (!payload || typeof payload.exp !== "number") return;
    const milisegundosRestantes = payload.exp * 1000 - Date.now();
    temporizadorExpiracion = setTimeout(cerrarSesion, Math.max(0, milisegundosRestantes));
}

function guardarSesion(token, usuario) {
    localStorage.setItem("token", token);
    localStorage.setItem("usuario", JSON.stringify(usuario));
    // La cookie permite que Flask proteja también las rutas HTML por rol.
    document.cookie = `dashboard_token=${encodeURIComponent(token)}; ${atributosCookieDashboard(43200)}`;
    programarCierrePorExpiracion(token);
}

function cerrarSesion() {
    clearTimeout(temporizadorExpiracion);
    localStorage.clear();
    document.cookie = `dashboard_token=; ${atributosCookieDashboard(0)}`;
    window.location.href = "/login";
}

function verificarSesionORedirigir() {
    const token = obtenerToken();
    if (!token || tokenExpirado(token)) {
        cerrarSesion();
        return;
    }

    const usuario = obtenerUsuario();
    programarCierrePorExpiracion(token);
    const elementoNombre = document.getElementById("nombre-usuario-topbar");
    if (elementoNombre && usuario) {
        elementoNombre.textContent = usuario.nombre || "Usuario";
    }
}

async function fetchConToken(url, opciones = {}) {
    const token = obtenerToken();
    if (!token || tokenExpirado(token)) {
        cerrarSesion();
        return new Response(null, {status: 401});
    }
    const encabezados = new Headers(opciones.headers || {});

    if (token) {
        encabezados.set("Authorization", `Bearer ${token}`);
    }

    const respuesta = await fetch(url, {...opciones, headers: encabezados});
    if (respuesta.status === 401) {
        cerrarSesion();
    }

    return respuesta;
}

document.addEventListener("DOMContentLoaded", () => {
    if (document.body.dataset.requiereSesion === "true") {
        verificarSesionORedirigir();
    }

    const botonCerrarSesion = document.getElementById("btn-logout");
    if (botonCerrarSesion) {
        botonCerrarSesion.addEventListener("click", cerrarSesion);
    }
});
