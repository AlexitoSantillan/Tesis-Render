"use strict";

(function () {
    const API = "/api/asistencia/";
    const CADA_MINUTO = 60000;
    const el = (id) => document.getElementById(id);
    const versiones = {};
    const pendientes = new Set();
    let gestion = false;
    let hoy = null;
    let fechaServidor = null;
    let puntualidad = [];
    let vendedorActual = null;
    let botonDetalle = null;
    let actividadFinalizada = false;
    let temporizador;
    let arrancando = false;
    let cerrado = false;
    const formatoHora = new Intl.DateTimeFormat("es-PE", {timeZone: "America/Lima", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"});
    const formatoCorto = new Intl.DateTimeFormat("es-PE", {timeZone: "America/Lima", hour: "2-digit", minute: "2-digit", hourCycle: "h23"});
    const formatoFechaHora = new Intl.DateTimeFormat("es-PE", {timeZone: "America/Lima", dateStyle: "full", timeStyle: "medium"});
    const formatoFecha = new Intl.DateTimeFormat("es-PE", {timeZone: "America/Lima", dateStyle: "medium"});

    // Solo se interpretan fechas recibidas del servidor o elegidas para consultar.
    // No se usa el reloj del navegador para horarios, categorías ni marcas.
    function hora(valor, corta = false) {
        if (!valor) return "—";
        const fecha = new Date(valor);
        return Number.isNaN(fecha.getTime()) ? "—" : (corta ? formatoCorto : formatoHora).format(fecha);
    }
    function fechaCivil(valor) {
        return valor ? formatoFecha.format(new Date(`${valor}T12:00:00-05:00`)) : "—";
    }
    function texto(tag, contenido, clase) {
        const nodo = document.createElement(tag);
        nodo.textContent = contenido;
        if (clase) nodo.className = clase;
        return nodo;
    }
    function poner(id, contenido) { el(id).textContent = contenido; }
    function aviso(id, contenido) {
        const nodo = el(id);
        nodo.textContent = contenido;
        nodo.hidden = !contenido;
    }
    function chip(categoria, nivel) {
        const colores = {Temprano: "verde", Puntual: "azul", Tarde: "rojo", "Sin marcar": "ambar", Pendiente: "neutro", "No corresponde": "neutro", "Marca por revisar": "ambar"};
        const color = nivel || colores[categoria] || "neutro";
        return texto("span", categoria || "Sin información", `asist-chip asist-chip-${color}`);
    }
    function celda(fila, contenido) {
        const nodo = document.createElement("td");
        if (contenido instanceof Node) nodo.append(contenido);
        else nodo.textContent = contenido;
        fila.append(nodo);
    }
    function vacio(cuerpo, columnas, mensaje) {
        const fila = document.createElement("tr");
        const td = texto("td", mensaje, "asist-vacio");
        td.colSpan = columnas;
        fila.append(td);
        cuerpo.replaceChildren(fila);
    }
    function errorSeccion(nombre, mensaje) {
        const caja = el(`asist-${nombre}-error`);
        if (!caja) return;
        caja.querySelector("span").textContent = mensaje;
        caja.hidden = false;
    }
    async function api(ruta, opciones = {}) {
        const controlador = new AbortController();
        const limite = window.setTimeout(() => controlador.abort(), 20000);
        let respuesta;
        try {
            respuesta = await fetchConToken(API + ruta, {cache: "no-store", ...opciones, signal: controlador.signal});
        } catch (error) {
            throw new Error("No se pudo contactar al servidor. Comprueba la conexión y vuelve a intentar.");
        } finally {
            window.clearTimeout(limite);
        }
        let datos;
        try { datos = await respuesta.json(); }
        catch (error) { throw new Error("El servidor no pudo entregar la información. Vuelve a intentar."); }
        if (!respuesta.ok) throw new Error(datos.mensaje || (respuesta.status === 403 ? "No tienes permiso para consultar esta información." : "No se pudo completar la solicitud. Vuelve a intentar."));
        return datos;
    }
    async function cargar(nombre, tarea) {
        const version = (versiones[nombre] || 0) + 1;
        versiones[nombre] = version;
        pendientes.add(nombre);
        const vigente = () => !cerrado && versiones[nombre] === version;
        const carga = el(`asist-${nombre}-carga`);
        const error = el(`asist-${nombre}-error`);
        if (carga) carga.hidden = false;
        if (error) error.hidden = true;
        try { await tarea(vigente); return vigente(); }
        catch (problema) {
            if (vigente()) errorSeccion(nombre, problema.message || "No se pudo cargar la información.");
            return false;
        } finally {
            if (vigente()) {
                pendientes.delete(nombre);
                if (carga) carga.hidden = true;
            }
        }
    }
    function prepararFechas(fecha) {
        if (!gestion) return;
        el("asist-hasta").max = fecha;
        el("asist-desde").max = fecha;
        el("asist-detalle-fecha").max = fecha;
        if (!el("asist-hasta").value) {
            const inicio = new Date(`${fecha}T00:00:00-05:00`);
            inicio.setUTCDate(inicio.getUTCDate() - 19);
            el("asist-desde").value = inicio.toISOString().slice(0, 10);
            el("asist-hasta").value = fecha;
        }
    }
    function prepararManual() {
        if (!gestion) return;
        const campos = el("asist-manual-campos");
        const selector = el("asist-manual-trabajador");
        const anterior = selector.value;
        const sinMarca = hoy ? hoy.llegadas_hoy.filter((fila) => !fila.hora && fila.categoria === "Sin marcar") : [];
        selector.replaceChildren(new Option("Elige un trabajador", ""));
        sinMarca.forEach((fila) => selector.add(new Option(fila.trabajador, String(fila.usuario_id))));
        if (sinMarca.some((fila) => String(fila.usuario_id) === anterior)) selector.value = anterior;
        const permitido = hoy && hoy.ventana.estado === "VENCIDA" && hoy.esperados > 0;
        campos.disabled = !permitido || !sinMarca.length || pendientes.has("manual");
        const inicioManual = hoy ? hora(new Date(new Date(hoy.ventana.cierra_en).getTime() + 60000).toISOString(), true) : "08:11";
        const mensaje = !hoy ? "Actualiza la información del servidor antes de guardar una marca." :
            hoy.ventana.estado === "SIN_ATENCION" ? `Hoy no hay atención: ${hoy.ventana.motivo || "día no laborable"}.` :
                !permitido ? `Disponible solo después del cierre: hoy desde las ${inicioManual}.` :
                    !sinMarca.length ? "Todos los trabajadores esperados ya marcaron hoy." : "Disponible: el servidor guardará la llegada de hoy como Tarde, con tu nombre y el motivo.";
        poner("asist-manual-disponibilidad", mensaje);
    }
    async function cargarHoy() {
        const correcto = await cargar("hoy", async (vigente) => {
            const datos = await api("dashboard/hoy");
            if (!vigente()) return;
            if (fechaServidor && fechaServidor !== datos.fecha) actividadFinalizada = false;
            fechaServidor = datos.fecha;
            hoy = datos;
            prepararFechas(datos.fecha);
            const apertura = hora(datos.ventana.abierta_en, true);
            const cierre = hora(datos.ventana.cierra_en, true);
            poner("asist-horario", `Asistencia automática: abre a las ${apertura} y cierra a las ${cierre}`);
            poner("asist-reloj", `Fecha y hora de Lima (servidor): ${formatoFechaHora.format(new Date(datos.hora_actual))}`);
            const estados = {SIN_ABRIR: `Aún no abre. Abre a las ${apertura}.`, ABIERTA: `Abierta hasta las ${cierre}.`, VENCIDA: "Terminó la asistencia de hoy.", CERRADA: "Terminó la asistencia de hoy.", SIN_ATENCION: `Hoy no hay atención: ${datos.ventana.motivo || "día no laborable"}.`};
            poner("asist-estado", estados[datos.ventana.estado] || "No se pudo determinar el estado de hoy.");
            poner("asist-presentes", `${datos.presentes} / ${datos.esperados}`);
            const categorias = ["Temprano", "Puntual", "Tarde", "Sin marcar"];
            ["asist-tempranos", "asist-puntuales", "asist-tardes", "asist-sin-marcar"].forEach((id, indice) => poner(id, datos.llegadas_hoy.filter((f) => f.categoria === categorias[indice]).length));
            poner("asist-sin-marcar-ayuda", datos.ventana.estado === "SIN_ATENCION" ? "Hoy no corresponde asistencia." : datos.faltas === null ? "Todavía no se cuentan faltas." : "Pendientes de marcar después del cierre.");
            const cuerpo = el("asist-llegadas");
            cuerpo.replaceChildren();
            datos.llegadas_hoy.forEach((fila) => {
                const tr = document.createElement("tr");
                celda(tr, fila.trabajador); celda(tr, hora(fila.hora)); celda(tr, chip(fila.categoria)); celda(tr, fila.metodo === "MANUAL" ? "Manual" : fila.metodo === "FACIAL" ? "Facial" : "—");
                cuerpo.append(tr);
            });
            if (!datos.llegadas_hoy.length) vacio(cuerpo, 4, "Todavía no hay trabajadores activos para mostrar.");
            prepararManual();
        });
        if (!correcto && gestion && !el("asist-hoy-error").hidden) {
            hoy = null;
            prepararManual();
        }
        return correcto;
    }
    function renderPuntualidad() {
        const cuerpo = el("asist-puntualidad");
        const orden = el("asist-orden").value;
        const filas = [...puntualidad].sort((a, b) => {
            if (orden === "nombre") return a.trabajador.localeCompare(b.trabajador, "es");
            if (a.promedio_margen_minutos === null) return b.promedio_margen_minutos === null ? 0 : 1;
            if (b.promedio_margen_minutos === null) return -1;
            return orden === "temprano" ? b.promedio_margen_minutos - a.promedio_margen_minutos : a.promedio_margen_minutos - b.promedio_margen_minutos;
        });
        cuerpo.replaceChildren();
        filas.forEach((fila) => {
            const tr = document.createElement("tr");
            celda(tr, fila.trabajador);
            celda(tr, fila.promedio_margen_minutos === null ? "Sin datos" : `${fila.promedio_margen_minutos.toFixed(1)} min`);
            [fila.porcentaje_temprano, fila.porcentaje_puntual, fila.porcentaje_tarde].forEach((p) => celda(tr, fila.dias_observados ? `${p.toFixed(1)} %` : "Sin días terminados"));
            celda(tr, fila.intentos_fuera_de_ventana); celda(tr, fila.dias_sin_marcar); cuerpo.append(tr);
        });
        if (!filas.length) vacio(cuerpo, 7, "No hay trabajadores para este periodo.");
    }
    async function cargarPuntualidad() {
        if (!gestion || !el("asist-hasta").value) return;
        const desde = el("asist-desde").value;
        const hasta = el("asist-hasta").value;
        if (!desde || desde > hasta) { errorSeccion("puntualidad", "Elige una fecha inicial anterior o igual a la fecha final."); return; }
        await cargar("puntualidad", async (vigente) => {
            const datos = await api(`dashboard/puntualidad?${new URLSearchParams({desde, hasta})}`);
            if (vigente()) { puntualidad = datos.trabajadores; renderPuntualidad(); }
        });
    }
    async function cargarRiesgo() {
        if (!gestion) return;
        await cargar("riesgo", async (vigente) => {
            const datos = await api("dashboard/riesgo-manana");
            if (!vigente()) return;
            const caja = el("asist-riesgo");
            caja.replaceChildren();
            datos.trabajadores.forEach((fila) => {
                const tarjeta = document.createElement("article"); tarjeta.className = "asist-riesgo";
                tarjeta.append(texto("h3", fila.trabajador));
                const niveles = {verde: "verde", ambar: "ambar", rojo: "rojo", datos_insuficientes: "neutro"};
                tarjeta.append(chip(fila.nivel_texto === "Datos insuficientes" ? fila.nivel_texto : `Nivel ${fila.nivel_texto.toLowerCase()}`, niveles[fila.nivel] || "neutro"));
                tarjeta.append(texto("p", fila.puntaje === null ? "Sin puntaje: hace falta más historial." : `Puntaje: ${fila.puntaje} de 100`));
                tarjeta.append(texto("p", fila.razon_principal)); caja.append(tarjeta);
            });
            if (!datos.trabajadores.length) caja.append(texto("p", "Todavía no hay trabajadores para estimar el riesgo.", "asist-vacio"));
        });
    }
    async function cargarActividad() {
        if (!gestion) return;
        await cargar("actividad", async (vigente) => {
            const datos = await api("dashboard/actividad");
            if (!vigente()) return;
            prepararFechas(datos.fecha);
            const fin = new Date(`${datos.fecha}T${datos.fin_jornada}-05:00`);
            actividadFinalizada = new Date(datos.hora_actual) > fin;
            poner("asist-actividad-actualizacion", actividadFinalizada ? `Jornada finalizada. Resumen del día; última consulta del servidor: ${hora(datos.hora_actual)}.` : `Última consulta del servidor: ${hora(datos.hora_actual)}. Se actualiza cada 60 segundos hasta las ${datos.fin_jornada.slice(0, 5)}.`);
            const cuerpo = el("asist-actividad"); cuerpo.replaceChildren();
            datos.vendedores.forEach((fila) => {
                const tr = document.createElement("tr");
                const boton = texto("button", fila.vendedor, "asist-enlace"); boton.type = "button";
                boton.setAttribute("aria-controls", "asist-detalle-panel");
                boton.setAttribute("aria-expanded", String(vendedorActual === fila.usuario_id && !el("asist-detalle-panel").hidden));
                boton.addEventListener("click", () => abrirDetalle(fila.usuario_id, fila.vendedor, boton));
                celda(tr, boton); celda(tr, fila.estado.replace("Ingresó hoy, sin", "Ingresó hoy sin"));
                celda(tr, fila.ultima_actividad ? `${fila.ultima_actividad.tipo} · ${hora(fila.ultima_actividad.hora)}` : "Todavía sin actividad registrada");
                celda(tr, `${fila.totales.pedidos} pedidos · ${fila.totales.visitas} visitas · S/ ${fila.totales.total_pedidos}`);
                celda(tr, chip(fila.asistencia.categoria)); cuerpo.append(tr);
            });
            if (!datos.vendedores.length) vacio(cuerpo, 5, "Todavía no hay vendedores activos.");
        });
    }
    function abrirDetalle(id, nombre, boton) {
        vendedorActual = id; botonDetalle = boton;
        document.querySelectorAll("[aria-controls='asist-detalle-panel']").forEach((n) => n.setAttribute("aria-expanded", String(n === boton)));
        el("asist-detalle-panel").hidden = false;
        poner("asist-detalle-titulo", `Detalle del día: ${nombre}`);
        el("asist-detalle-fecha").value = fechaServidor || el("asist-hasta").max;
        el("asist-detalle-titulo").focus();
        el("asist-detalle-panel").scrollIntoView({behavior: "smooth", block: "start"});
        cargarDetalle();
    }
    async function cargarDetalle() {
        if (!gestion || vendedorActual === null || el("asist-detalle-panel").hidden) return;
        const id = vendedorActual;
        const fecha = el("asist-detalle-fecha").value;
        if (!fecha) return;
        poner("asist-detalle-totales", "Consultando el día elegido…");
        el("asist-detalle-eventos").replaceChildren();
        poner("asist-detalle-nota", "");
        await cargar("detalle", async (vigente) => {
            const datos = await api(`dashboard/vendedores/${id}/actividad?${new URLSearchParams({fecha})}`);
            if (!vigente()) return;
            poner("asist-detalle-totales", `${fechaCivil(datos.fecha)} · ${datos.totales.pedidos} pedidos · S/ ${datos.totales.total_pedidos} · ${datos.totales.visitas} visitas`);
            const lista = el("asist-detalle-eventos"); lista.replaceChildren();
            datos.eventos.forEach((evento) => {
                const item = document.createElement("li"); item.className = "asist-evento";
                item.append(texto("strong", `${hora(evento.hora)} · ${evento.tipo}`));
                if (evento.tipo === "Asistencia") {
                    item.append(texto("p", `${evento.categoria} · ${evento.metodo === "MANUAL" ? "Manual" : "Facial"}`));
                    if (evento.metodo === "MANUAL") item.append(texto("p", `Hecha por ${evento.marcado_por ? evento.marcado_por.nombre : "responsable no informado"}. Motivo: ${evento.motivo || "no informado"}.`));
                } else if (evento.tipo === "Pedido") {
                    item.append(texto("p", `${evento.cliente.nombre} · S/ ${evento.total} · Origen: ${evento.origen}`));
                } else if (evento.tipo === "Visita") {
                    const duracion = evento.permanencia_segundos === null ? "duración no informada" : `${Math.floor(evento.permanencia_segundos / 60)} min ${evento.permanencia_segundos % 60} s`;
                    const resultado = {SIN_COMPRA: "Sin compra", CON_PEDIDO: "Con pedido"}[evento.resultado] || evento.resultado;
                    item.append(texto("p", `${evento.cliente.nombre} · ${resultado}`));
                    item.append(texto("p", `Inicio: ${hora(evento.hora_inicio)} · Fin: ${hora(evento.hora_fin)} · Duración: ${duracion}`));
                }
                lista.append(item);
            });
            if (!datos.eventos.length) lista.append(texto("li", "No hay eventos registrados para este día.", "asist-vacio"));
            poner("asist-detalle-nota", [datos.dia_esperado ? "" : `Día sin atención: ${datos.motivo || "no laborable"}.`, datos.aclaracion_login || ""].filter(Boolean).join(" "));
        });
    }
    async function guardarManual(evento) {
        evento.preventDefault();
        if (!gestion || pendientes.has("manual")) return;
        const motivo = el("asist-manual-motivo").value.trim();
        if (!motivo) { errorSeccion("manual", "Escribe el motivo de la marca manual."); return; }
        if (!await cargarHoy() || el("asist-manual-campos").disabled) return;
        const usuario = el("asist-manual-trabajador").value;
        if (!usuario) { errorSeccion("manual", "Elige un trabajador que todavía no haya marcado."); return; }
        aviso("asist-manual-mensaje", "");
        await cargar("manual", async (vigente) => {
            prepararManual();
            const datos = await api("marcar-manual", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({usuario_id: Number(usuario), motivo})});
            if (!vigente()) return;
            el("asist-manual-form").reset();
            aviso("asist-manual-mensaje", `${datos.mensaje}. Hora del servidor: ${hora(datos.hora_marcacion)}. Categoría: ${datos.categoria}.`);
            await refrescarTodo();
        });
        prepararManual();
    }
    async function cargarDias() {
        if (!gestion || !el("asist-dias-modal").open) return;
        await cargar("dias", async (vigente) => {
            const datos = await api("dias-sin-atencion");
            if (!vigente()) return;
            const cuerpo = el("asist-dias-lista"); cuerpo.replaceChildren();
            datos.dias.forEach((dia) => {
                const fila = document.createElement("tr");
                celda(fila, fechaCivil(dia.fecha)); celda(fila, dia.motivo); celda(fila, chip(dia.activo ? "Sin atención" : "Quitado", dia.activo ? "ambar" : "neutro"));
                if (dia.activo) {
                    const quitar = texto("button", "Quitar", "btn btn-outline-danger"); quitar.type = "button";
                    quitar.setAttribute("aria-label", `Quitar día sin atención ${fechaCivil(dia.fecha)}`);
                    quitar.addEventListener("click", async () => {
                        if (!window.confirm(`¿Quitar el día sin atención del ${fechaCivil(dia.fecha)}? Volverá a contar según el horario de trabajo.`)) return;
                        quitar.disabled = true;
                        try {
                            const resultado = await api(`dias-sin-atencion/${encodeURIComponent(dia.fecha)}`, {method: "DELETE"});
                            aviso("asist-dias-mensaje", resultado.mensaje); await cargarDias(); await refrescarTodo();
                        } catch (error) { errorSeccion("dias", error.message); quitar.disabled = false; }
                    }); celda(fila, quitar);
                } else celda(fila, "Se conserva el historial");
                cuerpo.append(fila);
            });
            if (!datos.dias.length) vacio(cuerpo, 4, "Todavía no hay días sin atención declarados.");
        });
    }
    async function guardarDia(evento) {
        evento.preventDefault();
        if (!gestion || pendientes.has("dias")) return;
        const fecha = el("asist-dias-fecha").value;
        const motivo = el("asist-dias-motivo").value.trim();
        if (!fecha || !motivo) { errorSeccion("dias", "Indica la fecha y escribe el motivo."); return; }
        const boton = el("asist-dias-guardar"); boton.disabled = true;
        aviso("asist-dias-mensaje", "");
        await cargar("dias", async (vigente) => {
            const datos = await api("dias-sin-atencion", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({fecha, motivo})});
            if (!vigente()) return;
            el("asist-dias-form").reset(); aviso("asist-dias-mensaje", datos.mensaje);
        });
        boton.disabled = false;
        if (!el("asist-dias-error").hidden) return;
        await cargarDias(); await refrescarTodo();
    }
    async function refrescarTodo() {
        if (arrancando) return;
        arrancando = true;
        el("asist-actualizar").disabled = true;
        try {
            await cargarHoy();
            if (gestion) await Promise.allSettled([cargarPuntualidad(), cargarRiesgo(), cargarActividad()]);
        } finally { arrancando = false; el("asist-actualizar").disabled = false; }
    }
    async function actualizarPeriodoVisible() {
        if (document.hidden || cerrado || arrancando || pendientes.has("hoy") || pendientes.has("manual")) return;
        const tareas = [cargarHoy()];
        if (gestion && !actividadFinalizada && !pendientes.has("actividad")) tareas.push(cargarActividad());
        await Promise.allSettled(tareas);
    }
    document.addEventListener("DOMContentLoaded", () => {
        const pantalla = el("asist-pantalla");
        if (!pantalla) return;
        gestion = pantalla.dataset.gestion === "true";
        pantalla.querySelectorAll(".asist-carga").forEach((n) => { n.hidden = true; });
        el("asist-actualizar").addEventListener("click", refrescarTodo);
        const reintentos = {hoy: refrescarTodo, puntualidad: cargarPuntualidad, riesgo: cargarRiesgo, actividad: cargarActividad, detalle: cargarDetalle, dias: cargarDias, manual: () => { el("asist-manual-form").requestSubmit(); }};
        pantalla.querySelectorAll("[data-asist-reintentar]").forEach((boton) => boton.addEventListener("click", reintentos[boton.dataset.asistReintentar]));
        if (gestion) {
            const usuario = obtenerUsuario();
            poner("asist-manual-autor", `La marca la hará: ${usuario && usuario.nombre ? usuario.nombre : "el usuario conectado"}. Quedará constancia de quién la hizo.`);
            el("asist-periodo").addEventListener("submit", (e) => { e.preventDefault(); cargarPuntualidad(); });
            el("asist-orden").addEventListener("change", renderPuntualidad);
            el("asist-manual-form").addEventListener("submit", guardarManual);
            el("asist-detalle-form").addEventListener("submit", (e) => { e.preventDefault(); cargarDetalle(); });
            el("asist-detalle-cerrar").addEventListener("click", () => {
                el("asist-detalle-panel").hidden = true; versiones.detalle = (versiones.detalle || 0) + 1; pendientes.delete("detalle");
                document.querySelectorAll("[aria-controls='asist-detalle-panel']").forEach((n) => n.setAttribute("aria-expanded", "false"));
                if (botonDetalle && botonDetalle.isConnected) botonDetalle.focus();
            });
            el("asist-dias-abrir").addEventListener("click", () => { el("asist-dias-modal").showModal(); cargarDias(); });
            el("asist-dias-cerrar").addEventListener("click", () => el("asist-dias-modal").close());
            el("asist-dias-form").addEventListener("submit", guardarDia);
        }
        refrescarTodo();
        temporizador = window.setInterval(actualizarPeriodoVisible, CADA_MINUTO);
        document.addEventListener("visibilitychange", () => { if (!document.hidden) actualizarPeriodoVisible(); });
    });
    window.addEventListener("pagehide", () => { cerrado = true; window.clearInterval(temporizador); });
}());
