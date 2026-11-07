"use strict";

document.addEventListener("DOMContentLoaded", () => {
    const panel = document.getElementById("asistente-panel");
    if (!panel) return;

    const claveStorage = "albeyro_asistente_conversacion";
    const abrir = document.getElementById("asistente-abrir");
    const cerrar = document.getElementById("asistente-cerrar");
    const nueva = document.getElementById("asistente-nueva");
    const mensajes = document.getElementById("asistente-mensajes");
    const sugerencias = document.getElementById("asistente-sugerencias");
    const formulario = document.getElementById("asistente-formulario");
    const texto = document.getElementById("asistente-texto");
    const contador = document.getElementById("asistente-contador");
    const enviar = document.getElementById("asistente-enviar");
    let conversacion = cargarConversacion();
    let enviando = false;

    const nombresHerramientas = {
        ventas_por_vendedor: "ventas por vendedor",
        ventas_por_cliente: "ventas por cliente",
        estado_de_pedido: "estado de pedido",
        stock_de_producto: "stock de producto",
        clientes_de_vendedor: "clientes de vendedor",
        resumen_general: "resumen general"
    };
    const respuestaFueraDeAmbito = "Solo puedo ayudarte con el sistema de Albeyro: pedidos, clientes, productos y ventas.";
    const respuestaOcupado = "El asistente está ocupado, intenta de nuevo en un minuto.";

    function cargarConversacion() {
        try {
            const guardada = JSON.parse(sessionStorage.getItem(claveStorage) || "[]");
            if (!Array.isArray(guardada)) return [];
            const validos = guardada.filter((item) => (
                item && ["usuario", "asistente"].includes(item.rol)
                && typeof item.texto === "string" && item.texto.length <= 500
            ));
            return intercambiosConfiables(validos).slice(-12);
        } catch (error) {
            return [];
        }
    }

    function guardarConversacion() {
        try {
            sessionStorage.setItem(claveStorage, JSON.stringify(conversacion.slice(-12)));
        } catch (error) {
            // El chat sigue disponible aunque el navegador bloquee sessionStorage.
        }
    }

    function esRespuestaSistemaNormal(item) {
        if (!item || item.rol !== "asistente") return false;
        if (item.texto === respuestaFueraDeAmbito || item.texto === respuestaOcupado) return false;
        return item.ambito === "sistema" || typeof item.ambito === "undefined";
    }

    function intercambiosConfiables(items) {
        const confiables = [];
        for (let indice = 0; indice < items.length - 1; indice += 1) {
            const pregunta = items[indice];
            const respuesta = items[indice + 1];
            if (pregunta.rol === "usuario" && esRespuestaSistemaNormal(respuesta)) {
                confiables.push(pregunta, respuesta);
                indice += 1;
            }
        }
        return confiables;
    }

    function historialParaServidor() {
        return intercambiosConfiables(conversacion)
            .slice(-6)
            .map((item) => ({rol: item.rol, texto: item.texto.slice(0, 500)}));
    }

    function crearMensaje(rol, contenido, herramientas = []) {
        const bloque = document.createElement("article");
        bloque.className = `asistente-mensaje asistente-mensaje-${rol}`;
        const burbuja = document.createElement("div");
        burbuja.className = "asistente-burbuja";
        const parrafo = document.createElement("p");
        parrafo.textContent = contenido;
        burbuja.appendChild(parrafo);
        bloque.appendChild(burbuja);
        if (rol === "asistente" && herramientas.length) {
            const nota = document.createElement("small");
            nota.className = "asistente-herramientas";
            const legibles = herramientas.map((nombre) => nombresHerramientas[nombre] || nombre);
            nota.textContent = `Consultó: ${legibles.join(", ")}`;
            bloque.appendChild(nota);
        }
        mensajes.appendChild(bloque);
        mensajes.scrollTop = mensajes.scrollHeight;
        return bloque;
    }

    function renderizarConversacion() {
        mensajes.replaceChildren();
        if (!conversacion.length) {
            crearMensaje("asistente", "Hola, soy el Asistente Albeyro. Puedo ayudarte con pedidos, clientes, productos y ventas.");
            sugerencias.hidden = false;
            return;
        }
        sugerencias.hidden = true;
        conversacion.forEach((item) => crearMensaje(item.rol, item.texto, item.herramientas || []));
    }

    function actualizarContador() {
        contador.textContent = `${texto.value.length}/500`;
    }

    function cambiarEstadoEnvio(ocupado) {
        enviando = ocupado;
        texto.disabled = ocupado;
        enviar.disabled = ocupado;
        panel.querySelectorAll("[data-asistente-sugerencia]").forEach((boton) => {
            boton.disabled = ocupado;
        });
    }

    function mostrarEscribiendo() {
        const indicador = document.createElement("div");
        indicador.className = "asistente-escribiendo";
        indicador.textContent = "escribiendo...";
        mensajes.appendChild(indicador);
        mensajes.scrollTop = mensajes.scrollHeight;
        return indicador;
    }

    function mostrarError(mensaje, reintentar) {
        crearMensaje("asistente", mensaje);
        if (!reintentar) return;
        const boton = document.createElement("button");
        boton.type = "button";
        boton.className = "asistente-reintentar";
        boton.textContent = "Reintentar";
        boton.addEventListener("click", () => enviarMensaje(reintentar));
        mensajes.appendChild(boton);
    }

    async function enviarMensaje(mensajeForzado) {
        const mensaje = (mensajeForzado || texto.value).trim();
        if (!mensaje || enviando) return;
        const historial = historialParaServidor();
        if (!mensajeForzado) texto.value = "";
        actualizarContador();
        cambiarEstadoEnvio(true);
        crearMensaje("usuario", mensaje);
        sugerencias.hidden = true;
        const indicador = mostrarEscribiendo();
        try {
            const respuesta = await fetchConToken("/api/asistente", {
                method: "POST",
                headers: {"Content-Type": "application/json"},
                body: JSON.stringify({mensaje, historial})
            });
            if (respuesta.status === 401) {
                cerrarSesion();
                return;
            }
            let datos = {};
            try {
                datos = await respuesta.json();
            } catch (error) {
                datos = {};
            }
            if (!respuesta.ok) {
                if (respuesta.status === 503) {
                    mostrarError(datos.mensaje || "El asistente está ocupado, intenta de nuevo en un minuto.", mensaje);
                } else if (respuesta.status === 403) {
                    mostrarError("No tienes permisos para usar el asistente.");
                } else if (respuesta.status === 400) {
                    mostrarError(datos.mensaje || "No se pudo procesar la consulta.");
                } else {
                    mostrarError("No se pudo obtener una respuesta del asistente.");
                }
                return;
            }
            if (typeof datos.respuesta !== "string") {
                mostrarError("El asistente no devolvió una respuesta válida.");
                return;
            }
            const herramientas = Array.isArray(datos.herramientas_usadas) ? datos.herramientas_usadas : [];
            crearMensaje("asistente", datos.respuesta, herramientas);
            if (datos.ambito === "sistema" && datos.respuesta !== respuestaFueraDeAmbito) {
                conversacion.push(
                    {rol: "usuario", texto: mensaje},
                    {rol: "asistente", texto: datos.respuesta, herramientas, ambito: "sistema"}
                );
                guardarConversacion();
            }
        } catch (error) {
            mostrarError("No se pudo conectar con el asistente. Revisa tu conexión e inténtalo nuevamente.", mensaje);
        } finally {
            indicador.remove();
            cambiarEstadoEnvio(false);
            texto.focus();
        }
    }

    abrir.addEventListener("click", () => {
        panel.classList.add("abierto");
        panel.setAttribute("aria-hidden", "false");
        abrir.setAttribute("aria-expanded", "true");
        texto.focus();
    });
    cerrar.addEventListener("click", () => {
        panel.classList.remove("abierto");
        panel.setAttribute("aria-hidden", "true");
        abrir.setAttribute("aria-expanded", "false");
        abrir.focus();
    });
    nueva.addEventListener("click", () => {
        conversacion = [];
        try { sessionStorage.removeItem(claveStorage); } catch (error) { /* sin persistencia */ }
        renderizarConversacion();
        texto.focus();
    });
    formulario.addEventListener("submit", (evento) => {
        evento.preventDefault();
        enviarMensaje();
    });
    texto.addEventListener("input", actualizarContador);
    texto.addEventListener("keydown", (evento) => {
        if (evento.key === "Enter" && !evento.shiftKey) {
            evento.preventDefault();
            enviarMensaje();
        }
    });
    panel.querySelectorAll("[data-asistente-sugerencia]").forEach((boton) => {
        boton.addEventListener("click", () => enviarMensaje(boton.dataset.asistenteSugerencia));
    });
    actualizarContador();
    renderizarConversacion();
});
