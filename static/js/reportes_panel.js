"use strict";

let pvMes = null;
let pvMesMaximo = null;
let pvGraficoDias = null;
const PV_MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
const pv = (id) => document.getElementById(id);

function pvDinero(valor) {
    return `S/ ${Number(valor || 0).toLocaleString("es-PE", {minimumFractionDigits: 2, maximumFractionDigits: 2})}`;
}

function pvMesValido(mes) {
    return typeof mes === "string" && /^\d{4}-(0[1-9]|1[0-2])$/.test(mes);
}

function pvMesTexto(mes) {
    if (!pvMesValido(mes)) return "Mes seleccionado";
    const partes = mes.split("-");
    return `${PV_MESES[Number(partes[1]) - 1]} ${partes[0]}`;
}

function pvMesAnterior(mes) {
    const partes = mes.split("-").map(Number);
    let ano = partes[0];
    let numero = partes[1] - 1;
    if (numero === 0) { numero = 12; ano -= 1; }
    return `${ano}-${String(numero).padStart(2, "0")}`;
}

function pvMesSiguiente(mes) {
    const partes = mes.split("-").map(Number);
    let ano = partes[0];
    let numero = partes[1] + 1;
    if (numero === 13) { numero = 1; ano += 1; }
    return `${ano}-${String(numero).padStart(2, "0")}`;
}

function pvFechaCorta(fecha) {
    if (typeof fecha !== "string") return "—";
    const partes = fecha.split("-");
    return partes.length === 3 ? `${partes[2]}/${partes[1]}` : fecha;
}

async function pvMensajeRespuesta(respuesta, defecto) {
    try {
        const datos = await respuesta.json();
        return datos && typeof datos.mensaje === "string" ? datos.mensaje : defecto;
    } catch (error) {
        return defecto;
    }
}

function pvMostrarError(mensaje) {
    const nodo = pv("pv-error");
    nodo.textContent = mensaje;
    nodo.classList.remove("d-none");
}

function pvLimpiarError() {
    const nodo = pv("pv-error");
    nodo.textContent = "";
    nodo.classList.add("d-none");
}

function pvCrearSvgElemento(nombre, atributos = {}) {
    const elemento = document.createElementNS("http://www.w3.org/2000/svg", nombre);
    Object.entries(atributos).forEach(([clave, valor]) => elemento.setAttribute(clave, String(valor)));
    return elemento;
}

function pvColorMedidor(progreso) {
    const stops = progreso < 0.5
        ? [[217, 76, 76], [242, 183, 5], progreso * 2]
        : [[242, 183, 5], [84, 189, 117], (progreso - 0.5) * 2];
    return `rgb(${stops[0].map((valor, indice) => Math.round(valor + (stops[1][indice] - valor) * stops[2])).join(",")})`;
}

function pvRenderMedidor(datos) {
    const contenedor = pv("pv-medidor");
    contenedor.replaceChildren();
    const svg = pvCrearSvgElemento("svg", {viewBox: "0 0 420 285", role: "img", "aria-label": "Medidor de ventas del mes"});
    const defs = pvCrearSvgElemento("defs");
    const gradiente = pvCrearSvgElemento("linearGradient", {id: "pv-gradiente-medidor", x1: "0%", y1: "0%", x2: "100%", y2: "0%"});
    [["0%", "#d94c4c"], ["50%", "#f2b705"], ["100%", "#54bd75"]].forEach(([offset, color]) => gradiente.appendChild(pvCrearSvgElemento("stop", {offset, "stop-color": color})));
    defs.appendChild(gradiente);
    svg.appendChild(defs);

    const centroX = 210;
    const centroY = 245;
    const radio = 174;
    const inicio = 150 * Math.PI / 180;
    const amplitud = 240 * Math.PI / 180;
    const totalMarcas = 40;
    const mesActual = Number(datos.resumen?.total_vendido || 0);
    const mejor = datos.mejor_mes;
    const mejorTotal = mejor ? Number(mejor.total_vendido || 0) : 0;
    const esMejor = Boolean(mejor && mejor.etiqueta === datos.mes);
    const maximo = mejorTotal > 0 ? mejorTotal : (mesActual > 0 ? mesActual * 1.25 : 1);
    const avanceObjetivo = !mejor || mesActual <= 0
        ? 0
        : Math.max(0, Math.min(1, mesActual / maximo));
    const marcas = [];

    for (let indice = 0; indice < totalMarcas; indice += 1) {
        const progreso = indice / (totalMarcas - 1);
        const angulo = inicio + amplitud * progreso;
        const exterior = [centroX + Math.cos(angulo) * radio, centroY + Math.sin(angulo) * radio];
        const interior = [centroX + Math.cos(angulo) * (radio - 17), centroY + Math.sin(angulo) * (radio - 17)];
        const marca = pvCrearSvgElemento("line", {
            x1: interior[0], y1: interior[1], x2: exterior[0], y2: exterior[1],
            "stroke-width": 6, "stroke-linecap": "round", stroke: "#dce5e6",
        });
        svg.appendChild(marca);
        marcas.push({elemento: marca, progreso});
    }

    const aguja = pvCrearSvgElemento("line", {
        x1: centroX, y1: centroY, x2: centroX, y2: centroY - radio + 25,
        stroke: "#173b40", "stroke-width": 3, "stroke-linecap": "round",
    });
    svg.appendChild(aguja);
    svg.appendChild(pvCrearSvgElemento("circle", {cx: centroX, cy: centroY, r: 10, fill: "#fff", stroke: "#173b40", "stroke-width": 3}));
    svg.appendChild(pvCrearSvgElemento("circle", {cx: centroX, cy: centroY, r: 4, fill: "#f2b705"}));
    contenedor.appendChild(svg);

    const centro = document.createElement("div");
    centro.className = "pv-medidor-centro";
    const total = document.createElement("strong");
    total.className = "pv-medidor-total";
    total.textContent = pvDinero(mesActual);
    const texto = document.createElement("span");
    texto.className = esMejor ? "pv-medidor-texto pv-medidor-record" : "pv-medidor-texto";
    if (esMejor) {
        texto.textContent = "🏆 ¡Mejor mes registrado!";
    } else if (!mejor || mejorTotal <= 0) {
        texto.textContent = mesActual > 0 ? "Primer mes registrado" : "Aún no hay ventas en este mes";
    } else if (mesActual <= 0) {
        texto.textContent = `0 % del mejor mes (${pvMesTexto(mejor.etiqueta)})`;
    } else {
        texto.textContent = `${Math.min(100, mesActual / mejorTotal * 100).toFixed(1)} % del mejor mes (${pvMesTexto(mejor.etiqueta)})`;
    }
    const mejorTexto = document.createElement("span");
    mejorTexto.className = "pv-medidor-mejor";
    mejorTexto.textContent = mejor ? `Mejor mes: ${pvMesTexto(mejor.etiqueta)} · ${pvDinero(mejorTotal)}` : "Aún no existe un mes anterior con ventas";
    centro.append(total, texto, mejorTexto);
    contenedor.appendChild(centro);

    const duracion = 900;
    const comienzo = performance.now();
    const animar = (ahora) => {
        const progresoAnimacion = Math.min(1, (ahora - comienzo) / duracion);
        const suavizado = 1 - Math.pow(1 - progresoAnimacion, 3);
        const avance = avanceObjetivo * suavizado;
        marcas.forEach(({elemento, progreso}) => {
            if (progreso <= avance) elemento.setAttribute("stroke", pvColorMedidor(progreso));
        });
        const angulo = inicio + amplitud * avance;
        aguja.setAttribute("x2", String(centroX + Math.cos(angulo) * (radio - 25)));
        aguja.setAttribute("y2", String(centroY + Math.sin(angulo) * (radio - 25)));
        if (progresoAnimacion < 1) window.requestAnimationFrame(animar);
    };
    window.requestAnimationFrame(animar);
}

function pvPintarKpis(datos) {
    const resumen = datos.resumen || {};
    pv("pv-kpi-total").textContent = pvDinero(resumen.total_vendido);
    pv("pv-kpi-pedidos").textContent = String(resumen.cantidad_pedidos || 0);
    pv("pv-kpi-ticket").textContent = pvDinero(resumen.ticket_promedio);
    const variacion = pv("pv-kpi-variacion");
    variacion.className = "";
    const valor = resumen ? datos.mes_anterior?.variacion_porcentual : null;
    if (valor == null) {
        variacion.textContent = "Sin mes anterior para comparar";
        variacion.classList.add("pv-neutral");
    } else if (Number(valor) >= 0) {
        variacion.textContent = `▲ +${Number(valor).toFixed(1)} %`;
        variacion.classList.add("pv-subida");
    } else {
        variacion.textContent = `▼ ${Number(valor).toFixed(1)} %`;
        variacion.classList.add("pv-bajada");
    }
}

function pvPintarRanking(datos) {
    const contenedor = pv("pv-ranking");
    contenedor.replaceChildren();
    const filas = Array.isArray(datos.ranking_vendedores) ? datos.ranking_vendedores : [];
    if (!filas.length) {
        const vacio = document.createElement("div");
        vacio.className = "pv-vacio";
        vacio.textContent = "Aún no hay vendedores activos para mostrar.";
        contenedor.appendChild(vacio);
        return;
    }
    filas.forEach((vendedor) => {
        const fila = document.createElement("div");
        fila.className = `pv-fila${Number(vendedor.total_vendido || 0) === 0 ? " pv-fila-cero" : ""}`;
        const posicion = document.createElement("span");
        posicion.className = "pv-posicion";
        if (Number(vendedor.total_vendido || 0) > 0 && Number(vendedor.posicion) <= 3) {
            posicion.classList.add("pv-medalla");
            posicion.textContent = ["🥇", "🥈", "🥉"][Number(vendedor.posicion) - 1];
        } else {
            posicion.textContent = `#${vendedor.posicion}`;
        }
        const identidad = document.createElement("div");
        if (Number(vendedor.posicion) === 1 && Number(vendedor.total_vendido || 0) > 0) {
            const trofeo = document.createElement("span");
            trofeo.className = "pv-icono-top";
            trofeo.textContent = "🏆 ";
            identidad.appendChild(trofeo);
        }
        const nombre = document.createElement("span");
        nombre.className = "pv-vendedor-nombre";
        nombre.textContent = vendedor.nombre || "Vendedor";
        const tipo = document.createElement("span");
        tipo.className = "pv-tipo";
        tipo.textContent = vendedor.tipo_vendedor === "MAYORISTA" ? "Mayorista" : "Cobertura";
        identidad.append(nombre, tipo);
        const meta = document.createElement("small");
        meta.className = "pv-meta";
        meta.textContent = Number(vendedor.total_vendido || 0) === 0 ? "Sin ventas este mes" : `${vendedor.cantidad_pedidos || 0} pedidos · ${vendedor.clientes_atendidos || 0} clientes`;
        identidad.appendChild(meta);
        const barra = document.createElement("div");
        barra.className = "pv-barra";
        const avance = document.createElement("span");
        avance.style.width = `${Math.max(0, Math.min(100, Number(vendedor.porcentaje_del_lider || 0)))}%`;
        if (Number(vendedor.posicion) === 1 && Number(vendedor.total_vendido || 0) > 0) avance.classList.add("pv-lider");
        barra.appendChild(avance);
        const monto = document.createElement("strong");
        monto.className = "pv-monto";
        monto.textContent = Number(vendedor.total_vendido || 0) === 0 ? "—" : pvDinero(vendedor.total_vendido);
        fila.append(posicion, identidad, barra, monto);
        contenedor.appendChild(fila);
    });
}

function pvPintarProductos(datos) {
    const contenedor = pv("pv-productos");
    contenedor.replaceChildren();
    const productos = Array.isArray(datos.top_productos) ? datos.top_productos : [];
    if (!productos.length) {
        const vacio = document.createElement("div");
        vacio.className = "pv-vacio";
        vacio.textContent = "Aún no hay ventas en este mes.";
        contenedor.appendChild(vacio);
        return;
    }
    const maximo = Math.max(...productos.map((producto) => Number(producto.total_vendido || 0)), 0);
    productos.forEach((producto, indice) => {
        const fila = document.createElement("div");
        fila.className = "pv-producto-fila";
        const nombre = document.createElement("span");
        nombre.className = "pv-producto-nombre";
        nombre.textContent = `${indice === 0 ? "🔥 " : ""}${producto.producto || "Producto"} · ${producto.presentacion || "Presentación"}`;
        const barra = document.createElement("div");
        barra.className = "pv-barra";
        const avance = document.createElement("span");
        avance.style.width = `${maximo ? Number(producto.total_vendido || 0) / maximo * 100 : 0}%`;
        barra.appendChild(avance);
        const monto = document.createElement("strong");
        monto.className = "pv-monto";
        monto.textContent = `${pvDinero(producto.total_vendido)} · ${producto.unidades || 0} uds`;
        fila.append(nombre, barra, monto);
        contenedor.appendChild(fila);
    });
}

function pvPintarGrafico(datos) {
    if (pvGraficoDias) {
        pvGraficoDias.destroy();
        pvGraficoDias = null;
    }
    const ventas = Array.isArray(datos.por_dia) ? datos.por_dia : [];
    const vacio = pv("pv-grafico-vacio");
    const canvas = pv("pv-grafico-dias");
    if (!ventas.length || typeof window.Chart !== "function") {
        vacio.classList.remove("d-none");
        canvas.classList.add("d-none");
        return;
    }
    vacio.classList.add("d-none");
    canvas.classList.remove("d-none");
    const contexto = canvas.getContext("2d");
    const gradiente = contexto.createLinearGradient(0, 0, 0, 300);
    gradiente.addColorStop(0, "#55c6b6");
    gradiente.addColorStop(1, "#0e7c86");
    pvGraficoDias = new Chart(contexto, {
        type: "bar",
        data: {
            labels: ventas.map((venta) => pvFechaCorta(venta.fecha)),
            datasets: [{
                data: ventas.map((venta) => Number(venta.total_vendido || 0)),
                backgroundColor: gradiente,
                borderRadius: 8,
                borderSkipped: false,
                maxBarThickness: 42,
            }],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            animation: {duration: 800, easing: "easeOutQuart"},
            plugins: {
                legend: {display: false},
                tooltip: {
                    callbacks: {
                        label: (contextoTooltip) => `${ventas[contextoTooltip.dataIndex].fecha}: ${pvDinero(contextoTooltip.raw)}`,
                    },
                },
            },
            scales: {
                y: {beginAtZero: true, ticks: {callback: (valor) => pvDinero(valor)}},
                x: {grid: {display: false}},
            },
        },
    });
}

async function pvCargar(mes = null) {
    pvLimpiarError();
    pv("pv-cargando").classList.remove("d-none");
    pv("pv-contenido").classList.toggle("d-none", !pvMes);
    const parametros = mes ? `?mes=${encodeURIComponent(mes)}` : "";
    try {
        const respuesta = await fetchConToken(`/api/reportes/panel-ventas${parametros}`);
        if (!respuesta.ok) throw new Error(await pvMensajeRespuesta(respuesta, "No se pudo cargar el panel de ventas."));
        const datos = await respuesta.json();
        pvMes = datos.mes;
        if (!pvMesMaximo) pvMesMaximo = datos.mes;
        pv("pv-mes-nombre").textContent = pvMesTexto(pvMes);
        pv("pv-mes-anterior").disabled = false;
        pv("pv-mes-siguiente").disabled = pvMes >= pvMesMaximo;
        pvPintarKpis(datos);
        pvRenderMedidor(datos);
        pvPintarRanking(datos);
        pvPintarProductos(datos);
        pvPintarGrafico(datos);
        pv("pv-contenido").classList.remove("d-none");
    } catch (error) {
        pvMostrarError(error.message || "No se pudo cargar el panel de ventas.");
    } finally {
        pv("pv-cargando").classList.add("d-none");
    }
}

document.addEventListener("DOMContentLoaded", () => {
    pv("pv-mes-anterior").disabled = true;
    pv("pv-mes-siguiente").disabled = true;
    pv("pv-mes-anterior").addEventListener("click", () => {
        if (pvMes) pvCargar(pvMesAnterior(pvMes));
    });
    pv("pv-mes-siguiente").addEventListener("click", () => {
        if (pvMes < pvMesMaximo) pvCargar(pvMesSiguiente(pvMes));
    });
    pvCargar();
});
