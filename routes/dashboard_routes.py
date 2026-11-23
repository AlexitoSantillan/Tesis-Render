"""Rutas protegidas para las vistas HTML del panel de gestión."""

from functools import wraps

import psycopg2
from flask import Blueprint, abort, current_app, g, redirect, render_template, request, url_for

from utils.auth_utils import verificar_token
from utils.decorators import usuario_activo


dashboard_bp = Blueprint("dashboard", __name__)
ROLES_DASHBOARD_COMPLETO = {"GERENTE", "ADMIN"}
ROLES_DASHBOARD_PRODUCTOS = {"GERENTE", "ADMIN", "SECRETARIA"}
ROLES_DASHBOARD_ASISTENCIA = {"GERENTE", "ADMIN", "SECRETARIA"}
ROLES_DASHBOARD_PROVEEDORES = {"GERENTE", "ADMIN", "SECRETARIA"}
ROLES_DASHBOARD_CONFIGURACION = {"GERENTE", "ADMIN", "SECRETARIA"}
ROLES_DASHBOARD_RUTAS = {"GERENTE", "ADMIN"}


def obtener_payload_dashboard():
    """Lee el JWT del encabezado de prueba o de la cookie del dashboard."""
    encabezado = request.headers.get("Authorization", "")
    esquema, separador, token_encabezado = encabezado.partition(" ")
    token = token_encabezado if esquema == "Bearer" and separador else None
    payload = verificar_token(token or request.cookies.get("dashboard_token", ""))
    if payload is None:
        return None

    try:
        return payload if usuario_activo(payload["usuario_id"]) else None
    except (ConnectionError, psycopg2.Error, KeyError):
        current_app.logger.exception("No se pudo validar el usuario del dashboard")
        abort(500)


def redirigir_login_sin_cookie():
    """Borra una cookie expirada o inválida antes de volver al formulario."""
    respuesta = redirect(url_for("dashboard.login"))
    respuesta.delete_cookie("dashboard_token", path="/")
    return respuesta


def requiere_rol_dashboard(*roles_permitidos):
    """Impide entregar HTML de secciones no autorizadas del panel."""
    def decorador(funcion):
        @wraps(funcion)
        def vista_protegida(*args, **kwargs):
            usuario_actual = obtener_payload_dashboard()
            if usuario_actual is None:
                return redirigir_login_sin_cookie()
            if usuario_actual.get("rol") not in roles_permitidos:
                abort(403)
            g.dashboard_rol = usuario_actual["rol"]
            return funcion(*args, **kwargs)
        return vista_protegida
    return decorador


@dashboard_bp.app_context_processor
def inyectar_contexto_dashboard():
    """Expone el rol validado para construir el menú permitido."""
    return {"dashboard_rol": getattr(g, "dashboard_rol", None)}


@dashboard_bp.get("/")
def inicio():
    """Redirige la raiz del sitio al formulario de inicio de sesión."""
    return redirect(url_for("dashboard.login"))


@dashboard_bp.get("/dashboard")
@requiere_rol_dashboard(*ROLES_DASHBOARD_COMPLETO)
def dashboard_inicio():
    """Muestra el dashboard empresarial para gerencia y administración."""
    return render_template("dashboard/inicio.html")


@dashboard_bp.get("/login")
def login():
    """Muestra el formulario de inicio de sesión del dashboard."""
    return render_template("login.html")


@dashboard_bp.get("/dashboard/mapa")
@requiere_rol_dashboard(*ROLES_DASHBOARD_COMPLETO)
def mapa_clientes():
    """Muestra el contenedor HTML del mapa de clientes."""
    return render_template("dashboard/mapa.html")


@dashboard_bp.get("/dashboard/clientes")
@requiere_rol_dashboard(*ROLES_DASHBOARD_COMPLETO)
def clientes():
    """Muestra la tabla de clientes del dashboard."""
    return render_template("dashboard/clientes.html")


@dashboard_bp.get("/dashboard/vendedores")
@requiere_rol_dashboard(*ROLES_DASHBOARD_COMPLETO)
def vendedores():
    """Muestra la administración de vendedores."""
    return render_template("dashboard/vendedores.html")


@dashboard_bp.get("/dashboard/repartidores")
@requiere_rol_dashboard(*ROLES_DASHBOARD_COMPLETO)
def repartidores():
    """Muestra la administración de repartidores."""
    return render_template("dashboard/repartidores.html")


@dashboard_bp.get("/dashboard/pedidos")
@requiere_rol_dashboard(*ROLES_DASHBOARD_COMPLETO)
def pedidos():
    """Muestra la gestión de pedidos para gerencia y administración."""
    return render_template("dashboard/pedidos.html")


@dashboard_bp.get("/dashboard/cobranzas")
@requiere_rol_dashboard(*ROLES_DASHBOARD_COMPLETO)
def cobranzas():
    """Muestra la gestión de cuentas por cobrar y verificaciones."""
    return render_template("dashboard/cobranzas.html")


@dashboard_bp.get("/dashboard/reportes")
@requiere_rol_dashboard(*ROLES_DASHBOARD_COMPLETO)
def reportes():
    """Muestra los reportes disponibles para gerencia y administración."""
    seccion = request.args.get("seccion")
    if not seccion or seccion == "panel-ventas":
        return redirect(url_for("dashboard.dashboard_inicio"))
    return render_template("dashboard/reportes.html")


@dashboard_bp.get("/dashboard/monitoreo")
@requiere_rol_dashboard(*ROLES_DASHBOARD_COMPLETO)
def monitoreo():
    """Muestra el monitoreo protegido de vendedores en vivo."""
    return render_template("dashboard/monitoreo.html")


@dashboard_bp.get("/dashboard/visitas")
@requiere_rol_dashboard(*ROLES_DASHBOARD_COMPLETO)
def visitas():
    """Muestra el cumplimiento de visitas para gerencia y administración."""
    return render_template("dashboard/visitas.html")


@dashboard_bp.get("/dashboard/productos")
@requiere_rol_dashboard(*ROLES_DASHBOARD_PRODUCTOS)
def productos():
    """Muestra el modulo de gestion de productos del dashboard."""
    return render_template("dashboard/productos.html")


@dashboard_bp.get("/dashboard/proveedores")
@requiere_rol_dashboard(*ROLES_DASHBOARD_PROVEEDORES)
def proveedores():
    """Muestra proveedores, compras y cuentas por pagar."""
    return render_template("dashboard/proveedores.html")


@dashboard_bp.get("/dashboard/rutas")
@requiere_rol_dashboard(*ROLES_DASHBOARD_RUTAS)
def rutas():
    """Muestra la planificación de rutas para gerencia y administración."""
    return render_template("dashboard/rutas.html")


@dashboard_bp.get("/dashboard/asistencia")
@requiere_rol_dashboard(*ROLES_DASHBOARD_ASISTENCIA)
def asistencia():
    """Muestra la administración de la ventana diaria de asistencia."""
    return render_template("dashboard/asistencia.html")


@dashboard_bp.get("/dashboard/configuracion")
@requiere_rol_dashboard(*ROLES_DASHBOARD_CONFIGURACION)
def configuracion():
    """Muestra la configuración de la cuenta del usuario autenticado."""
    return render_template("dashboard/configuracion.html")
