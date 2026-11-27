from flask import Flask, jsonify
from flask_cors import CORS
import psycopg2

from database import get_connection
from routes.auth_routes import auth_bp
from routes.asistencia_routes import asistencia_bp
from routes.asistencia_dashboard_routes import asistencia_dashboard_bp
from routes.asistente_routes import asistente_bp
from routes.clientes_routes import clientes_bp
from routes.cobranzas_routes import cobranzas_bp
from routes.cuenta_routes import cuenta_bp
from routes.dashboard_routes import dashboard_bp
from routes.dashboard_resumen_routes import dashboard_resumen_bp
from routes.ingresos_routes import ingresos_bp
from routes.entregas_routes import entregas_bp
from routes.pedidos_routes import pedidos_bp
from routes.pedido_foto_routes import pedido_foto_bp
from routes.productos_routes import productos_bp
from routes.proveedores_routes import proveedores_bp
from routes.compras_routes import compras_bp
from routes.cuentas_pagar_routes import cuentas_pagar_bp
from routes.repartidores_routes import repartidores_bp
from routes.reportes_routes import reportes_bp
from routes.reportes_panel_routes import reportes_panel_bp
from routes.rutas_routes import rutas_bp
from routes.usuarios_routes import usuarios_bp
from routes.vendedores_routes import vendedores_bp
from routes.visitas_routes import visitas_bp
from routes.vendedor_ventas_routes import vendedor_ventas_bp
from services.monitor_scheduler import iniciar_scheduler

app = Flask(__name__)
CORS(app)
app.register_blueprint(auth_bp)
app.register_blueprint(asistencia_bp)
app.register_blueprint(asistencia_dashboard_bp)
app.register_blueprint(asistente_bp)
app.register_blueprint(clientes_bp)
app.register_blueprint(cobranzas_bp)
app.register_blueprint(cuenta_bp)
app.register_blueprint(dashboard_bp)
app.register_blueprint(dashboard_resumen_bp)
app.register_blueprint(ingresos_bp)
app.register_blueprint(entregas_bp)
app.register_blueprint(pedidos_bp)
app.register_blueprint(pedido_foto_bp)
app.register_blueprint(productos_bp)
app.register_blueprint(proveedores_bp)
app.register_blueprint(compras_bp)
app.register_blueprint(cuentas_pagar_bp)
app.register_blueprint(repartidores_bp)
app.register_blueprint(reportes_bp)
app.register_blueprint(reportes_panel_bp)
app.register_blueprint(rutas_bp)
app.register_blueprint(usuarios_bp)
app.register_blueprint(vendedores_bp)
app.register_blueprint(visitas_bp)
app.register_blueprint(vendedor_ventas_bp)
monitor_scheduler = iniciar_scheduler()

@app.route("/test-db")
def test_db():
    conn = None
    try:
        conn = get_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM usuarios;")
            total = cur.fetchone()[0]
        return jsonify({"conexion": "exitosa", "usuarios_en_bd": total})
    except (ConnectionError, psycopg2.Error):
        app.logger.exception("Error de conexion en /test-db")
        return jsonify({"conexion": "error"}), 500
    finally:
        if conn is not None:
            conn.close()

if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
