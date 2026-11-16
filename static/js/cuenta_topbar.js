"use strict";

(function cargarFotoTopbar() {
    const imagen = document.getElementById("foto-usuario-topbar");
    const iniciales = document.getElementById("iniciales-usuario-topbar");
    if (!imagen || !iniciales || typeof fetchConToken !== "function") return;

    const usuario = typeof obtenerUsuario === "function" ? obtenerUsuario() : null;
    const nombre = usuario?.nombre || "Usuario";
    const partes = nombre.trim().split(/\s+/).filter(Boolean);
    iniciales.textContent = partes.slice(0, 2).map((parte) => parte[0].toUpperCase()).join("") || "U";

    fetchConToken("/api/cuenta/foto").then(async (respuesta) => {
        if (!respuesta.ok) return;
        const url = URL.createObjectURL(await respuesta.blob());
        imagen.src = url;
        imagen.classList.remove("d-none");
        iniciales.classList.add("d-none");
    }).catch(() => {
        // La foto es opcional; las iniciales permanecen visibles.
    });
})();
