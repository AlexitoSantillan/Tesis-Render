"use strict";

document.addEventListener("DOMContentLoaded", () => {
    const panel = document.getElementById("asistente-panel");
    if (!panel) return;

    const SUGERENCIAS_ASISTENTE = [
        "¿Cuánto se vendió este mes?",
        "¿Qué vendedor vendió más?",
        "¿Cómo confirmo un pedido?",
        "¿Cuánto stock hay de Black Out?"
    ];
    const AVATAR_ROBOT_URL = "/static/img/asistente-robot.gif";
    const prefijoStorage = "albeyro_asistente_chat_v1:";
    const claveUsuarioActual = `${prefijoStorage}usuario_actual`;
    const claveUsuarioConocido = `${prefijoStorage}usuario_actual_conocido`;
    const abrir = document.getElementById("asistente-abrir");
    const cerrar = document.getElementById("asistente-cerrar");
    const nueva = document.getElementById("asistente-nueva");
    const expandir = document.getElementById("asistente-expandir");
    const botonImagen = document.getElementById("asistente-boton-imagen");
    const botonFallback = document.getElementById("asistente-boton-fallback");
    const avatarImagen = document.getElementById("asistente-avatar-imagen");
    const avatarFallback = document.getElementById("asistente-avatar-fallback");
    const mensajes = document.getElementById("asistente-mensajes");
    const sugerencias = document.getElementById("asistente-sugerencias");
    const formulario = document.getElementById("asistente-formulario");
    const texto = document.getElementById("asistente-texto");
    const contador = document.getElementById("asistente-contador");
    const enviar = document.getElementById("asistente-enviar");
    const nombresHerramientas = {
        ventas_por_vendedor: "ventas por vendedor",
        ventas_por_cliente: "ventas por cliente",
        estado_de_pedido: "estado de pedido",
        stock_de_producto: "stock de producto",
        clientes_de_vendedor: "clientes de vendedor",
        resumen_general: "resumen general",
        equipo_de_trabajo: "equipo de trabajo",
        ficha_cliente: "ficha de cliente",
        proveedores_con_ingresos: "proveedores con ingresos",
        repartidores_y_entregas: "repartidores y entregas"
    };
    const respuestaFueraDeAmbito = "Solo puedo ayudarte con el sistema de Albeyro: pedidos, clientes, productos y ventas.";
    const respuestaOcupado = "El asistente está ocupado, intenta de nuevo en un minuto.";
    function resolverIdentificadorUsuario() {
        const usuarioSesion = typeof obtenerUsuario === "function" ? obtenerUsuario() : null;
        const identificador = usuarioSesion && (
            usuarioSesion.id
            ?? usuarioSesion.usuario_id
            ?? usuarioSesion.usuario
            ?? usuarioSesion.username
        );
        if (identificador !== undefined && identificador !== null && String(identificador).trim()) {
            return {valor: String(identificador), conocido: true};
        }
        try {
            const guardado = sessionStorage.getItem(claveUsuarioActual);
            if (guardado) return {valor: guardado, conocido: false};
        } catch (error) {
            // Se usa una clave temporal si el almacenamiento no está disponible.
        }
        return {valor: "sin-identificador", conocido: false};
    }
    const identificadorResuelto = resolverIdentificadorUsuario();
    const identificadorUsuario = identificadorResuelto.valor;
    const claveStorage = `${prefijoStorage}${encodeURIComponent(identificadorUsuario)}`;
    let conversacion = [];
    let enviando = false;
    let panelExpandido = false;

    function borrarTodasConversaciones() {
        try {
            const claves = [];
            for (let indice = 0; indice < sessionStorage.length; indice += 1) {
                const clave = sessionStorage.key(indice);
                if (clave && clave.startsWith(prefijoStorage)) claves.push(clave);
            }
            claves.forEach((clave) => sessionStorage.removeItem(clave));
            sessionStorage.removeItem("albeyro_asistente_conversacion");
        } catch (error) {
            // La sesión puede seguir funcionando aunque sessionStorage esté bloqueado.
        }
    }

    function prepararUsuarioStorage() {
        try {
            const anterior = sessionStorage.getItem(claveUsuarioActual);
            const anteriorConocido = sessionStorage.getItem(claveUsuarioConocido) === "1";
            if (identificadorResuelto.conocido) {
                if (anteriorConocido && anterior && anterior !== identificadorUsuario) {
                    borrarTodasConversaciones();
                }
                sessionStorage.setItem(claveUsuarioActual, identificadorUsuario);
                sessionStorage.setItem(claveUsuarioConocido, "1");
            }
        } catch (error) {
            // Sin persistencia, se conserva el chat solo en memoria durante esta página.
        }
    }

    function esRespuestaSistemaNormal(item) {
        if (!item || item.rol !== "asistente") return false;
        if (item.texto === respuestaFueraDeAmbito || item.texto === respuestaOcupado) return false;
        return item.ambito === "sistema" || typeof item.ambito === "undefined";
    }

    function normalizarConversacion(items) {
        if (!Array.isArray(items)) return [];
        const validos = items.filter((item) => (
            item && ["usuario", "asistente"].includes(item.rol)
            && typeof item.texto === "string"
            && item.texto.length <= 500
            && (item.rol !== "asistente" || esRespuestaSistemaNormal(item))
        )).map((item) => ({
            rol: item.rol,
            texto: item.texto,
            herramientas: Array.isArray(item.herramientas)
                ? item.herramientas.filter((nombre) => typeof nombre === "string").slice(0, 10)
                : []
        }));
        return intercambiosConfiables(validos).slice(-50);
    }

    function cargarEstado() {
        try {
            const guardado = JSON.parse(sessionStorage.getItem(claveStorage) || "null");
            if (Array.isArray(guardado)) {
                return {conversacion: normalizarConversacion(guardado), abierto: false};
            }
            return {
                conversacion: normalizarConversacion(guardado && guardado.mensajes),
                abierto: Boolean(guardado && guardado.abierto)
            };
        } catch (error) {
            return {conversacion: [], abierto: false};
        }
    }

    function guardarEstado() {
        try {
            sessionStorage.setItem(claveStorage, JSON.stringify({
                mensajes: conversacion.slice(-50).map((item) => ({
                    rol: item.rol,
                    texto: item.texto,
                    herramientas: item.herramientas || []
                })),
                abierto: panel.classList.contains("abierto")
            }));
        } catch (error) {
            // El chat sigue disponible aunque el navegador bloquee sessionStorage.
        }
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

    function crearTextoEnLinea(contenido) {
        const fragmento = document.createDocumentFragment();
        const tieneMarcadoresDesbalanceados = (
            (contenido.split("**").length - 1) % 2 !== 0
            || (contenido.split("`").length - 1) % 2 !== 0
        );
        if (tieneMarcadoresDesbalanceados) {
            fragmento.appendChild(document.createTextNode(contenido));
            return fragmento;
        }

        const patron = /(\*\*[^*\n]+\*\*|`[^`\n]+`)/g;
        let inicio = 0;
        let coincidencia;
        while ((coincidencia = patron.exec(contenido)) !== null) {
            if (coincidencia.index > inicio) {
                fragmento.appendChild(document.createTextNode(contenido.slice(inicio, coincidencia.index)));
            }
            const token = coincidencia[0];
            if (token.startsWith("**")) {
                const negrita = document.createElement("strong");
                negrita.textContent = token.slice(2, -2);
                fragmento.appendChild(negrita);
            } else {
                const codigo = document.createElement("code");
                codigo.textContent = token.slice(1, -1);
                fragmento.appendChild(codigo);
            }
            inicio = patron.lastIndex;
        }
        if (inicio < contenido.length) {
            fragmento.appendChild(document.createTextNode(contenido.slice(inicio)));
        }
        return fragmento;
    }

    function renderizarMarkdown(contenido) {
        const raiz = document.createElement("div");
        raiz.className = "asistente-contenido";
        const lineas = contenido.replace(/\r\n/g, "\n").split("\n");
        let parrafo = [];

        function vaciarParrafo() {
            if (!parrafo.length) return;
            const elemento = document.createElement("p");
            elemento.appendChild(crearTextoEnLinea(parrafo.join("\n")));
            raiz.appendChild(elemento);
            parrafo = [];
        }

        for (let indice = 0; indice < lineas.length;) {
            const linea = lineas[indice];
            const coincidenciaLista = linea.match(/^\s*([-*])\s+(.+)$/);
            const coincidenciaNumerada = linea.match(/^\s*\d+\.\s+(.+)$/);
            if (!linea.trim()) {
                vaciarParrafo();
                indice += 1;
                continue;
            }
            if (coincidenciaLista || coincidenciaNumerada) {
                vaciarParrafo();
                const esNumerada = Boolean(coincidenciaNumerada);
                const lista = document.createElement(esNumerada ? "ol" : "ul");
                while (indice < lineas.length) {
                    const actual = lineas[indice];
                    const itemLista = actual.match(/^\s*([-*])\s+(.+)$/);
                    const itemNumerado = actual.match(/^\s*\d+\.\s+(.+)$/);
                    if (esNumerada ? !itemNumerado : !itemLista) break;
                    const elemento = document.createElement("li");
                    elemento.appendChild(crearTextoEnLinea((esNumerada ? itemNumerado : itemLista)[2]));
                    lista.appendChild(elemento);
                    indice += 1;
                }
                raiz.appendChild(lista);
                continue;
            }
            parrafo.push(linea);
            indice += 1;
        }
        vaciarParrafo();
        if (!raiz.childNodes.length) raiz.appendChild(document.createTextNode(contenido));
        return raiz;
    }

    function crearMensaje(rol, contenido, herramientas = []) {
        const bloque = document.createElement("article");
        bloque.className = `asistente-mensaje asistente-mensaje-${rol}`;
        if (rol === "asistente") {
            const avatar = document.createElement("span");
            avatar.className = "asistente-mensaje-avatar";
            avatar.setAttribute("aria-hidden", "true");
            const imagen = document.createElement("img");
            imagen.src = AVATAR_ROBOT_URL;
            imagen.alt = "";
            const fallback = document.createElement("span");
            fallback.className = "asistente-mensaje-avatar-fallback";
            fallback.textContent = "✦";
            fallback.hidden = true;
            imagen.addEventListener("error", () => {
                imagen.hidden = true;
                fallback.hidden = false;
            });
            avatar.appendChild(imagen);
            avatar.appendChild(fallback);
            bloque.appendChild(avatar);
        }
        const burbuja = document.createElement("div");
        burbuja.className = "asistente-burbuja";
        if (rol === "asistente") {
            burbuja.appendChild(renderizarMarkdown(contenido));
        } else {
            const parrafo = document.createElement("p");
            parrafo.textContent = contenido;
            burbuja.appendChild(parrafo);
        }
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
        } else {
            sugerencias.hidden = true;
            conversacion.forEach((item) => crearMensaje(item.rol, item.texto, item.herramientas || []));
        }
        mensajes.scrollTop = mensajes.scrollHeight;
    }

    function ajustarAlturaTexto() {
        texto.style.height = "auto";
        const alturaMaxima = 140;
        texto.style.height = `${Math.min(texto.scrollHeight, alturaMaxima)}px`;
        texto.style.overflowY = texto.scrollHeight > alturaMaxima ? "auto" : "hidden";
    }

    function actualizarContador() {
        contador.textContent = `${texto.value.length}/500`;
        enviar.disabled = enviando || !texto.value.trim();
        ajustarAlturaTexto();
    }

    function cambiarEstadoEnvio(ocupado) {
        enviando = ocupado;
        texto.disabled = ocupado;
        panel.querySelectorAll("[data-asistente-sugerencia]").forEach((boton) => {
            boton.disabled = ocupado;
        });
        actualizarContador();
    }

    function mostrarEscribiendo() {
        const indicador = document.createElement("div");
        indicador.className = "asistente-escribiendo";
        indicador.setAttribute("role", "status");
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
        mensajes.scrollTop = mensajes.scrollHeight;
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
                borrarTodasConversaciones();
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
                    mostrarError(datos.mensaje || respuestaOcupado, mensaje);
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
            const herramientas = Array.isArray(datos.herramientas_usadas)
                ? datos.herramientas_usadas.filter((nombre) => typeof nombre === "string")
                : [];
            crearMensaje("asistente", datos.respuesta, herramientas);
            if (datos.ambito === "sistema" && datos.respuesta !== respuestaFueraDeAmbito) {
                conversacion.push(
                    {rol: "usuario", texto: mensaje, herramientas: []},
                    {rol: "asistente", texto: datos.respuesta, herramientas}
                );
                conversacion = conversacion.slice(-50);
                guardarEstado();
            }
        } catch (error) {
            mostrarError("No se pudo conectar con el asistente. Revisa tu conexión e inténtalo nuevamente.", mensaje);
        } finally {
            indicador.remove();
            cambiarEstadoEnvio(false);
            texto.focus();
        }
    }

    function abrirPanel() {
        panel.classList.add("abierto");
        panel.setAttribute("aria-hidden", "false");
        abrir.setAttribute("aria-expanded", "true");
        abrir.hidden = true;
        guardarEstado();
        texto.focus();
    }

    function cerrarPanel() {
        panel.classList.remove("abierto");
        panel.setAttribute("aria-hidden", "true");
        abrir.setAttribute("aria-expanded", "false");
        abrir.hidden = false;
        guardarEstado();
        abrir.focus();
    }

    function alternarExpandir() {
        if (!expandir) return;
        panelExpandido = !panelExpandido;
        panel.classList.toggle("asistente-panel-expandido", panelExpandido);
        expandir.setAttribute("aria-pressed", String(panelExpandido));
        expandir.setAttribute("aria-label", panelExpandido ? "Restaurar tamaño del asistente" : "Expandir asistente");
        expandir.title = panelExpandido ? "Restaurar tamaño" : "Expandir";
    }

    function configurarAvatar() {
        if (!avatarImagen || !avatarFallback) return;
        avatarImagen.addEventListener("error", () => {
            avatarImagen.hidden = true;
            avatarFallback.hidden = false;
        });
        if (avatarImagen.complete && avatarImagen.naturalWidth === 0) {
            avatarImagen.hidden = true;
            avatarFallback.hidden = false;
        }
    }

    function configurarBotonFlotante() {
        if (!botonImagen || !botonFallback) return;
        const activarFallback = () => {
            botonImagen.hidden = true;
            botonFallback.hidden = false;
            abrir.classList.add("asistente-flotante-fallback");
        };
        botonImagen.addEventListener("error", activarFallback);
        if (botonImagen.complete && botonImagen.naturalWidth === 0) activarFallback();
    }

    function instalarLimpiezaSesion() {
        const botonCerrarSesion = document.getElementById("btn-logout");
        if (botonCerrarSesion) botonCerrarSesion.addEventListener("click", borrarTodasConversaciones, {capture: true});
        if (typeof window.cerrarSesion === "function" && !window.__albeyroAsistenteLogoutEnvuelto) {
            const cerrarSesionOriginal = window.cerrarSesion;
            window.cerrarSesion = function cerrarSesionConLimpieza(...argumentos) {
                borrarTodasConversaciones();
                return cerrarSesionOriginal.apply(this, argumentos);
            };
            window.__albeyroAsistenteLogoutEnvuelto = true;
        }
    }

    prepararUsuarioStorage();
    const estadoInicial = cargarEstado();
    conversacion = estadoInicial.conversacion;
    renderizarConversacion();
    instalarLimpiezaSesion();
    configurarAvatar();
    configurarBotonFlotante();
    if (estadoInicial.abierto) abrirPanel();

    abrir.addEventListener("click", abrirPanel);
    cerrar.addEventListener("click", cerrarPanel);
    if (expandir) expandir.addEventListener("click", alternarExpandir);
    document.addEventListener("keydown", (evento) => {
        if (evento.key === "Escape" && panel.classList.contains("abierto")) cerrarPanel();
    });
    nueva.addEventListener("click", () => {
        conversacion = [];
        try { sessionStorage.removeItem(claveStorage); } catch (error) { /* sin persistencia */ }
        renderizarConversacion();
        guardarEstado();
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
        const indice = Number(boton.dataset.asistenteSugerencia);
        const etiqueta = boton.querySelector("[data-asistente-sugerencia-text]");
        if (etiqueta && SUGERENCIAS_ASISTENTE[indice]) etiqueta.textContent = SUGERENCIAS_ASISTENTE[indice];
        boton.addEventListener("click", () => {
            if (SUGERENCIAS_ASISTENTE[indice]) enviarMensaje(SUGERENCIAS_ASISTENTE[indice]);
        });
    });
    actualizarContador();
});
