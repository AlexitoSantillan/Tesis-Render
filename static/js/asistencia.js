"use strict";

(function () {
    const ESTADOS = {
        SIN_ABRIR: {texto: "Sin abrir", clase: "sin-abrir"},
        ABIERTA: {texto: "Abierta", clase: "abierta"},
        CERRADA: {texto: "Cerrada", clase: "cerrada"},
        VENCIDA: {texto: "Vencida", clase: "vencida"},
    };

    let ventana = null;
    let segundosRestantes = 0;
    let cargando = false;
    let temporizadorCuenta;
    let temporizadorServidor;

    function porId(id) {
        return document.getElementById(id);
    }

    function mostrarError(mensaje) {
        const elemento = porId("asistencia-error");
        elemento.textContent = mensaje;
        elemento.classList.remove("d-none");
    }

    function ocultarError() {
        porId("asistencia-error").classList.add("d-none");
    }

    function mostrarMensaje(mensaje) {
        const elemento = porId("asistencia-mensaje");
        elemento.textContent = mensaje;
        elemento.classList.remove("d-none");
        window.setTimeout(() => elemento.classList.add("d-none"), 4000);
    }

    function formatearFecha(valor) {
        if (!valor) return "—";
        const fecha = new Date(valor);
        if (Number.isNaN(fecha.getTime())) return "—";
        return new Intl.DateTimeFormat("es-PE", {
            timeZone: "America/Lima",
            dateStyle: "short",
            timeStyle: "medium",
        }).format(fecha);
    }

    function formatearHora(valor) {
        if (!valor) return "—";
        const fecha = new Date(valor);
        if (Number.isNaN(fecha.getTime())) return "—";
        return new Intl.DateTimeFormat("es-PE", {
            timeZone: "America/Lima",
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit",
        }).format(fecha);
    }

    function formatearContador(segundos) {
        const minutos = Math.floor(Math.max(0, segundos) / 60);
        const segundosMostrar = Math.max(0, segundos) % 60;
        return `${String(minutos).padStart(2, "0")}:${String(segundosMostrar).padStart(2, "0")}`;
    }

    function actualizarBotones(estado) {
        porId("btn-asistencia-abrir").classList.toggle("d-none", estado !== "SIN_ABRIR");
        porId("btn-asistencia-cerrar").classList.toggle("d-none", estado !== "ABIERTA");
        porId("btn-asistencia-reabrir").classList.toggle("d-none", estado !== "CERRADA");
    }

    function renderizar(datos) {
        ventana = datos;
        segundosRestantes = Number(datos.segundos_restantes) || 0;
        const definicion = ESTADOS[datos.estado] || ESTADOS.SIN_ABRIR;
        const etiqueta = porId("asistencia-estado");
        etiqueta.textContent = definicion.texto;
        etiqueta.className = `asistencia-estado ${definicion.clase}`;
        porId("asistencia-hora-actual").textContent = `Hora actual de Lima: ${formatearFecha(datos.hora_actual)}`;
        porId("asistencia-abierta-por").textContent = datos.abierta_por || "—";
        porId("asistencia-abierta-en").textContent = formatearFecha(datos.abierta_en);
        const contador = porId("asistencia-contador");
        if (datos.estado === "ABIERTA") {
            contador.textContent = `Tiempo restante: ${formatearContador(segundosRestantes)}`;
        } else if (datos.estado === "VENCIDA") {
            contador.textContent = "La ventana terminó por tiempo.";
        } else if (datos.estado === "CERRADA") {
            contador.textContent = datos.cerrada_en ? `Cerrada a las ${formatearHora(datos.cerrada_en)}.` : "";
        } else {
            contador.textContent = "";
        }
        actualizarBotones(datos.estado);
    }

    async function leerRespuesta(respuesta) {
        let datos = {};
        try {
            datos = await respuesta.json();
        } catch (error) {
            datos = {};
        }
        if (!respuesta.ok) {
            throw new Error(datos.mensaje || "No se pudo actualizar la ventana de asistencia.");
        }
        return datos;
    }

    async function cargarVentana() {
        if (cargando) return;
        cargando = true;
        ocultarError();
        try {
            const respuesta = await fetchConToken("/api/asistencia/ventana/hoy");
            const datos = await leerRespuesta(respuesta);
            renderizar(datos);
        } catch (error) {
            mostrarError(error.message || "No se pudo consultar la ventana de asistencia.");
        } finally {
            cargando = false;
        }
    }

    async function ejecutarAccion(url, mensajeConfirmacion, mensajeExito) {
        if (cargando) return;
        if (mensajeConfirmacion && !window.confirm(mensajeConfirmacion)) return;
        cargando = true;
        const botones = [porId("btn-asistencia-abrir"), porId("btn-asistencia-cerrar"), porId("btn-asistencia-reabrir")];
        botones.forEach((boton) => { boton.disabled = true; });
        ocultarError();
        try {
            const respuesta = await fetchConToken(url, {method: "POST"});
            const datos = await leerRespuesta(respuesta);
            renderizar(datos);
            mostrarMensaje(mensajeExito);
        } catch (error) {
            mostrarError(error.message || "No se pudo completar la acción.");
        } finally {
            cargando = false;
            if (ventana) actualizarBotones(ventana.estado);
            botones.forEach((boton) => { boton.disabled = false; });
        }
    }

    function iniciarTemporizadores() {
        temporizadorCuenta = window.setInterval(() => {
            if (!ventana || ventana.estado !== "ABIERTA") return;
            segundosRestantes = Math.max(0, segundosRestantes - 1);
            porId("asistencia-contador").textContent = `Tiempo restante: ${formatearContador(segundosRestantes)}`;
            if (segundosRestantes === 0) cargarVentana();
        }, 1000);
        temporizadorServidor = window.setInterval(cargarVentana, 30000);
    }

    document.addEventListener("DOMContentLoaded", () => {
        porId("btn-asistencia-abrir").addEventListener("click", () => {
            ejecutarAccion("/api/asistencia/ventana/abrir", null, "La asistencia quedó abierta.");
        });
        porId("btn-asistencia-cerrar").addEventListener("click", () => {
            ejecutarAccion("/api/asistencia/ventana/cerrar", "¿Seguro que deseas cerrar la asistencia?", "La asistencia quedó cerrada.");
        });
        porId("btn-asistencia-reabrir").addEventListener("click", () => {
            ejecutarAccion("/api/asistencia/ventana/reabrir", null, "La asistencia volvió a abrirse.");
        });
        cargarVentana();
        iniciarTemporizadores();
    });

    window.addEventListener("beforeunload", () => {
        window.clearInterval(temporizadorCuenta);
        window.clearInterval(temporizadorServidor);
    });
}());
