"use strict";

let clientes_con_marcadores = [];

function escapar_html(valor) {
    const elemento = document.createElement("div");
    elemento.textContent = valor || "";
    return elemento.innerHTML;
}

function mostrar_error_mapa(mensaje) {
    const contenedorError = document.getElementById("mapa-error");
    contenedorError.textContent = mensaje;
    contenedorError.classList.remove("d-none");
}

function crear_popup_cliente(cliente, latitud, longitud) {
    const direccion = cliente.direccion
        ? `<br><span>${escapar_html(cliente.direccion)}</span>`
        : "";
    const representante = cliente.representante
        ? `<br><span>Representante: ${escapar_html(cliente.representante)}</span>`
        : "";
    const telefono = cliente.telefono
        ? `<br><span>Teléfono: ${escapar_html(cliente.telefono)}</span>`
        : "";
    const vendedor = cliente.vendedor_nombre || "Sin asignar";
    const diaVisita = cliente.dia_visita || "Sin programar";
    const destino = encodeURIComponent(`${latitud},${longitud}`);

    return `
        <strong>${escapar_html(cliente.nombre_negocio)}</strong>
        ${direccion}
        ${representante}
        ${telefono}
        <br><span>Vendedor: ${escapar_html(vendedor)}</span>
        <br><span>Día de visita: ${escapar_html(diaVisita)}</span>
        <br><a href="https://www.google.com/maps/dir/?api=1&destination=${destino}"
            target="_blank" rel="noopener noreferrer">Cómo llegar</a>
    `;
}

function normalizar_texto(texto) {
    return String(texto || "")
        .normalize("NFD")
        .replace(/[\u0300-\u036f]/g, "")
        .toLowerCase();
}

function ocultar_resultados_busqueda() {
    const resultados = document.getElementById("resultados-busqueda");
    resultados.replaceChildren();
    resultados.classList.add("d-none");
}

function inicializar_buscador(mapa) {
    const buscador = document.getElementById("buscador-cliente");
    const resultados = document.getElementById("resultados-busqueda");

    buscador.addEventListener("input", () => {
        const termino = normalizar_texto(buscador.value.trim());
        if (termino.length < 2) {
            ocultar_resultados_busqueda();
            return;
        }

        const coincidencias = clientes_con_marcadores
            .filter(({cliente}) => {
                const coincideNegocio = normalizar_texto(cliente.nombre_negocio).includes(termino);
                const coincideRepresentante = normalizar_texto(cliente.representante).includes(termino);
                return coincideNegocio || coincideRepresentante;
            })
            .slice(0, 8);

        resultados.replaceChildren();
        resultados.classList.remove("d-none");

        if (coincidencias.length === 0) {
            const sinResultados = document.createElement("div");
            sinResultados.className = "resultado-busqueda-vacio";
            sinResultados.textContent = "Sin resultados";
            resultados.appendChild(sinResultados);
            return;
        }

        coincidencias.forEach(({cliente, marcador, latitud, longitud}) => {
            const resultado = document.createElement("button");
            resultado.type = "button";
            resultado.className = "resultado-busqueda-item";
            const nombreRepresentante = cliente.representante
                ? ` <small class="text-muted">(${escapar_html(cliente.representante)})</small>`
                : "";
            resultado.innerHTML = `${escapar_html(cliente.nombre_negocio)}${nombreRepresentante}`;
            resultado.addEventListener("click", () => {
                mapa.setView([latitud, longitud], 15);
                marcador.openPopup();
                buscador.value = "";
                ocultar_resultados_busqueda();
            });
            resultados.appendChild(resultado);
        });
    });
}

async function cargar_clientes_en_mapa(mapa) {
    const contador = document.getElementById("contador-clientes");

    try {
        const respuesta = await fetchConToken("/api/clientes");
        if (!respuesta.ok) {
            let mensaje = "No se pudieron cargar los clientes.";
            try {
                const datosError = await respuesta.json();
                mensaje = datosError.mensaje || mensaje;
            } catch (error) {
                console.error("No se pudo leer el error de clientes:", error);
            }
            throw new Error(mensaje);
        }

        const clientes = await respuesta.json();
        if (!Array.isArray(clientes)) {
            throw new Error("La respuesta de clientes no tiene el formato esperado.");
        }

        clientes_con_marcadores = [];
        clientes.forEach((cliente) => {
            if (cliente.latitud === null || cliente.longitud === null) {
                return;
            }

            const latitud = Number(cliente.latitud);
            const longitud = Number(cliente.longitud);
            if (!Number.isFinite(latitud) || !Number.isFinite(longitud)) {
                return;
            }

            const marcador = L.marker([latitud, longitud])
                .addTo(mapa)
                .bindPopup(crear_popup_cliente(cliente, latitud, longitud));
            clientes_con_marcadores.push({cliente, marcador, latitud, longitud});
        });

        contador.textContent = `Clientes activos: ${clientes_con_marcadores.length}`;
    } catch (error) {
        console.error("Error al cargar el mapa de clientes:", error);
        mostrar_error_mapa(error.message || "No se pudieron cargar los clientes.");
    }
}

document.addEventListener("DOMContentLoaded", async () => {
    if (typeof L === "undefined") {
        mostrar_error_mapa("No se pudo cargar la librería del mapa.");
        return;
    }

    const mapa = L.map("mapa-contenedor").setView([-9.93, -76.24], 9);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        attribution: "&copy; OpenStreetMap contributors",
        maxZoom: 19,
    }).addTo(mapa);

    await cargar_clientes_en_mapa(mapa);
    inicializar_buscador(mapa);
});