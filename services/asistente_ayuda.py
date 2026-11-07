"""Ayuda de Albeyro basada en las rutas y utilidades implementadas."""

from pathlib import Path


def _cargar_perfil_empresa():
    """Carga el perfil empresarial sin exceder el contexto reservado para este texto."""
    contenido = (Path(__file__).with_name("asistente_empresa.md")
                 .read_text(encoding="utf-8").strip())
    palabras = contenido.split()
    return " ".join(palabras[:1200])


PERFIL_EMPRESA = _cargar_perfil_empresa()

TEXTO_AYUDA = """
Albeyro permite registrar clientes, pedidos, ingresos y consultar inventario.

Que es Albeyro y que puede hacer este asistente: Albeyro es el sistema comercial
para gestionar clientes, pedidos, inventario, lotes y vencimientos. El asistente
puede explicar los flujos disponibles y consultar, sin modificar datos, ventas,
clientes, pedidos y stock mediante las herramientas autorizadas. El chat esta
habilitado para GERENTE y ADMIN; no realiza acciones de escritura.

Clientes: un VENDEDOR puede registrar un cliente con nombre de negocio, dia de
visita y ubicacion. El cliente queda asignado a ese vendedor. Los vendedores
ven sus asignaciones activas; GERENTE y ADMIN pueden consultar todos los
clientes. Los datos del cliente pueden actualizarse segun los permisos de la
cuenta.

Pedidos: se crean para un cliente asignado al vendedor que inicio sesion. Cada
linea usa un producto y una presentacion activa. El precio se toma de la
presentacion vigente; una bonificacion no tiene precio y solo se permite en
presentaciones configuradas para ello. Un pedido nace PENDIENTE. Puede
confirmarlo el vendedor propietario, GERENTE o ADMIN. La confirmacion aplica
la regla FEFO: descuenta primero los lotes con vencimiento mas cercano y deja
movimientos de stock de salida. Si el stock no alcanza, la confirmacion se
rechaza. Al cancelar un pedido autorizado, el sistema devuelve el stock al
lote correspondiente cuando aplica.

Ingresos y lotes: GERENTE, ADMIN y SECRETARIA pueden registrar ingresos de
mercaderia. Cada linea requiere producto, presentacion, cantidad y fecha de
vencimiento futura. El sistema crea el lote y el movimiento de ingreso. Los
lotes de un producto se consultan ordenados por vencimiento.

Stock: el stock se calcula desde lotes y se muestra tanto en unidades base como
en formato comercial segun las presentaciones configuradas. Por ejemplo,
puede mostrarse como '50 cajas + 2 tiras'. El estado puede ser DISPONIBLE,
STOCK_BAJO, POR_VENCER, AGOTADO o INACTIVO.

Roles: GERENTE y ADMIN tienen acceso al dashboard completo y a sus indicadores.
VENDEDOR trabaja con sus clientes y pedidos asignados. SECRETARIA tiene acceso
al modulo de productos y a ingresos. REPARTIDOR no tiene acceso a estas
herramientas del asistente. En esta fase el endpoint del asistente esta
habilitado solo para GERENTE y ADMIN.

Ventas: para reportes, una venta es un pedido CONFIRMADO, EN_REPARTO o
ENTREGADO. Los pedidos PENDIENTE y CANCELADO no cuentan como venta. Las fechas
comerciales usan la fecha de confirmacion cuando existe; de lo contrario usan
la fecha de creacion, siempre en America/Lima.

Todavia no disponible: OCR, registro de asistencia del personal, datos personales
del personal como DNI, horarios y cargos, seguimiento de entregas y acciones de
escritura mediante el asistente.
""".strip() + "\n\nPerfil de la empresa:\n" + PERFIL_EMPRESA
