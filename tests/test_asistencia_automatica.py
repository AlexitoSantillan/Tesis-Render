"""Integración PostgreSQL. Se niega a conectar fuera de albeyro_test.

Ejecutar con DB_NAME=albeyro_test y ENABLE_SCHEDULER=0:
python -B -m unittest discover -s tests -p test_asistencia_automatica.py -v
Las fotos/modelos se simulan; autenticación, SQL y concurrencia son reales.
"""
import io
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from uuid import uuid4
from unittest.mock import patch
from zoneinfo import ZoneInfo

import numpy as np
import psycopg2
from psycopg2 import sql
from flask import Flask

from config import Config
from routes import asistencia_routes as rutas
from services.asistencia_horario import horario_asistencia
from utils.auth_utils import generar_token

LIMA = ZoneInfo("America/Lima")
BASE = date(2092, 1, 1)
while BASE.weekday() != 0:
    BASE += timedelta(days=1)


def conexion_prueba():
    if os.getenv("DB_NAME") != "albeyro_test" or Config.DB_NAME != "albeyro_test":
        raise RuntimeError("Estas pruebas solo pueden conectar a albeyro_test")
    return psycopg2.connect(host=Config.DB_HOST, port=Config.DB_PORT,
                            dbname="albeyro_test", user=Config.DB_USER,
                            password=Config.DB_PASSWORD,
                            options="-c timezone=America/Lima", connect_timeout=5)


def conteos(conexion):
    with conexion.cursor() as cursor:
        cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")
        nombres = [f[0] for f in cursor.fetchall()]
        salida = {}
        for nombre in nombres:
            cursor.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(nombre)))
            salida[nombre] = cursor.fetchone()[0]
        return salida


class AsistenciaAutomaticaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.getenv("DB_NAME") != "albeyro_test" or Config.DB_NAME != "albeyro_test":
            raise unittest.SkipTest("Se requiere DB_NAME=albeyro_test; no se abrió ninguna conexión")
        cls.ids = {}
        c = conexion_prueba()
        try:
            cls.antes = conteos(c)
            with c.cursor() as q:
                q.execute("SELECT version FROM schema_migraciones WHERE version='025'")
                if q.fetchone() is None:
                    raise RuntimeError("Aplica primero la 025 únicamente en albeyro_test")
                q.execute("SELECT 1 FROM asistencia_ventanas WHERE fecha BETWEEN %s AND %s", (BASE, BASE+timedelta(days=40)))
                if q.fetchone():
                    raise RuntimeError("Las fechas reservadas para pruebas ya tienen datos; no se modificaron")
                q.execute("SELECT 1 FROM asistencia_dias_sin_atencion WHERE fecha BETWEEN %s AND %s", (BASE, BASE+timedelta(days=40)))
                if q.fetchone():
                    raise RuntimeError("Las fechas reservadas para pruebas ya tienen excepciones")
                for rol in ("GERENTE", "ADMIN", "SECRETARIA", "VENDEDOR", "REPARTIDOR"):
                    q.execute("""INSERT INTO usuarios(nombre,usuario,password_hash,rol,activo,primer_login,tipo_vendedor)
                                 VALUES (%s,%s,%s,%s,TRUE,FALSE,%s) RETURNING id""",
                              ("Prueba automática", "prueba025_"+uuid4().hex, "sin acceso por contraseña",
                               rol, "COBERTURA" if rol == "VENDEDOR" else None))
                    cls.ids[rol] = q.fetchone()[0]
                q.execute("""INSERT INTO usuarios_rostros(usuario_id,foto_perfil_ruta,modelo_version,registrado_por,consentimiento_en)
                             VALUES (%s,'solo-prueba-sin-archivo','prueba025',%s,CURRENT_TIMESTAMP) RETURNING id""",
                          (cls.ids["VENDEDOR"],cls.ids["GERENTE"]))
                cls.rostro_id = q.fetchone()[0]
                q.execute("""INSERT INTO usuarios_rostro_muestras(rostro_id,pose,embedding_cifrado,calidad)
                             VALUES (%s,'FRENTE',%s,1)""", (cls.rostro_id,b"muestra simulada"))
            c.commit()
        finally:
            c.close()
        cls.app = Flask(__name__)
        cls.app.config["TESTING"] = True
        cls.app.register_blueprint(rutas.asistencia_bp)
        cls.tokens = {r: {"Authorization": "Bearer "+generar_token(i,r)} for r,i in cls.ids.items()}

    @classmethod
    def limpiar_dias(cls):
        c = conexion_prueba()
        try:
            with c.cursor() as q:
                q.execute("DELETE FROM asistencia_verificaciones WHERE usuario_id=ANY(%s)", (list(cls.ids.values()),))
                q.execute("DELETE FROM asistencias WHERE usuario_id=ANY(%s)", (list(cls.ids.values()),))
                q.execute("DELETE FROM asistencia_dias_sin_atencion WHERE creado_por=ANY(%s)", (list(cls.ids.values()),))
                q.execute("DELETE FROM asistencia_ventanas WHERE fecha BETWEEN %s AND %s AND automatica", (BASE,BASE+timedelta(days=40)))
            c.commit()
        finally:
            c.close()

    @classmethod
    def tearDownClass(cls):
        cls.limpiar_dias()
        c = conexion_prueba()
        try:
            with c.cursor() as q:
                q.execute("DELETE FROM usuarios_rostro_muestras WHERE rostro_id=%s", (cls.rostro_id,))
                q.execute("DELETE FROM usuarios_rostros WHERE id=%s", (cls.rostro_id,))
                q.execute("DELETE FROM usuarios WHERE id=ANY(%s)", (list(cls.ids.values()),))
            c.commit()
            despues = conteos(c)
            if despues != cls.antes:
                raise AssertionError("Los conteos no quedaron iguales: "+str({k:(v,despues.get(k)) for k,v in cls.antes.items() if v!=despues.get(k)}))
            print("\nConteos de todas las tablas restaurados después de las pruebas.")
        finally:
            c.close()

    def setUp(self):
        self.client = self.app.test_client()
        self.ahora = datetime.combine(BASE, time(8), tzinfo=LIMA)
        self.reloj = patch.object(rutas, "ahora_lima", side_effect=lambda: self.ahora)
        self.mock_reloj = self.reloj.start()
        self.addCleanup(self.reloj.stop)
        for destino in ("routes.asistencia_routes.get_connection", "utils.decorators.get_connection"):
            p = patch(destino, side_effect=conexion_prueba)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.limpiar_dias)

    def pedir(self, metodo, ruta, rol="VENDEDOR", **kwargs):
        return self.client.open("/api/asistencia/"+ruta, method=metodo, headers=self.tokens[rol], **kwargs)

    def facial(self, cliente=None):
        image = np.zeros((20,20,3),dtype=np.uint8)
        with patch.object(rutas, "_leer_imagen_rostro", return_value=(b"foto",image)), \
             patch.object(rutas.rostro_service, "detectar_rostro_unico", return_value=(object(),None)), \
             patch.object(rutas.rostro_service, "generar_embedding_desde_deteccion", return_value=np.ones(3)), \
             patch.object(rutas.rostro_service, "descifrar_embedding", return_value=np.ones(3)), \
             patch.object(rutas.rostro_service, "comparar", return_value=1.0):
            return (cliente or self.client).post("/api/asistencia/marcar",headers=self.tokens["VENDEDOR"],
                data={"foto":(io.BytesIO(b"foto"),"foto.jpg"),"fecha":"2000-01-01","hora":"00:01"})

    def manual(self, rol="GERENTE", **datos):
        payload = {"usuario_id":self.ids["VENDEDOR"],"motivo":"Llegó después del cierre",
                   "fecha":"2000-01-01","hora":"07:30"}
        payload.update(datos)
        return self.pedir("POST","marcar-manual",rol,json=payload)

    def test_categoria_consultada_es_la_de_la_marca(self):
        self.ahora=self.ahora.replace(hour=7,minute=45)
        self.assertEqual(self.facial().status_code,201)
        self.ahora=self.ahora.replace(hour=9)
        r=self.pedir("GET","mi-estado")
        self.assertEqual(r.json["categoria"],"Temprano")
        self.assertTrue(r.json["ya_marco"])

    def test_trabajador_inactivo_y_token_inactivo(self):
        c=conexion_prueba()
        try:
            with c.cursor() as q:
                q.execute("UPDATE usuarios SET activo=FALSE WHERE id=%s",(self.ids["VENDEDOR"],))
            c.commit()
            self.ahora=self.ahora.replace(hour=9)
            self.assertEqual(self.manual().status_code,404)
            self.assertEqual(self.pedir("GET","mi-estado").status_code,401)
        finally:
            with c.cursor() as q:
                q.execute("UPDATE usuarios SET activo=TRUE WHERE id=%s",(self.ids["VENDEDOR"],))
            c.commit();c.close()

    def test_json_invalido_y_token_invalido(self):
        self.assertEqual(self.pedir("POST","marcar-manual","GERENTE",json=[1]).status_code,400)
        self.assertEqual(self.pedir("POST","dias-sin-atencion","GERENTE",json=[1]).status_code,400)
        self.assertEqual(self.client.get("/api/asistencia/mi-estado",headers={"Authorization":"Bearer invalido"}).status_code,401)

    def test_ventana_reinicio_y_un_reloj(self):
        for hora in (time(7,30),time(8),time(8,10,59),time(8,11)):
            self.ahora = datetime.combine(BASE,hora,tzinfo=LIMA)
            self.mock_reloj.reset_mock()
            r = self.pedir("GET","mi-estado",query_string={"fecha":"2000-01-01","hora":"01:00"})
            self.assertEqual(r.status_code,200)
            self.assertEqual(self.mock_reloj.call_count,1)
            self.assertTrue(r.json["cierre"].endswith("08:10:00-05:00"))
            self.assertEqual(r.json["hora_actual"],self.ahora.isoformat())
        r = self.pedir("GET","ventana/hoy","SECRETARIA")
        self.assertEqual(r.json["estado"],"VENCIDA")
        c=conexion_prueba()
        try:
            with c.cursor() as q:
                q.execute("SELECT count(*),min(abierta_en),max(cierra_en) FROM asistencia_ventanas WHERE fecha=%s",(BASE,))
                n,a,b=q.fetchone()
                self.assertEqual(n,1);self.assertEqual(a.hour,7);self.assertEqual(a.minute,30)
                self.assertEqual((b.hour,b.minute),(8,10))
        finally:
            c.close()

    def test_domingo(self):
        self.ahora = datetime.combine(BASE+timedelta(days=6),time(8),tzinfo=LIMA)
        self.assertEqual(self.pedir("GET","mi-estado").json["estado_ventana"],"SIN_ATENCION")
        self.assertEqual(self.facial().status_code,409)
        self.ahora = self.ahora.replace(hour=9)
        self.assertEqual(self.manual().status_code,409)

    def test_dia_sin_atencion_y_quitar_con_historial(self):
        for rol in ("GERENTE","ADMIN"):
            fecha = BASE+timedelta(days=0 if rol=="GERENTE" else 1)
            r=self.pedir("POST","dias-sin-atencion",rol,json={"fecha":str(fecha),"motivo":"Feriado de prueba"})
            self.assertEqual(r.status_code,201)
        self.assertEqual(len(self.pedir("GET","dias-sin-atencion","GERENTE").json["dias"]) >= 2,True)
        self.assertEqual(self.pedir("GET","mi-estado").json["motivo"],"Feriado de prueba")
        self.assertEqual(self.facial().status_code,409)
        self.ahora=self.ahora.replace(hour=9)
        self.assertEqual(self.manual().status_code,409)
        self.assertEqual(self.pedir("DELETE","dias-sin-atencion/"+str(BASE),"ADMIN").status_code,200)
        self.assertEqual(self.pedir("GET","mi-estado").json["estado_ventana"],"VENCIDA")
        filas=self.pedir("GET","dias-sin-atencion","GERENTE").json["dias"]
        fila=next(f for f in filas if f["fecha"]==str(BASE))
        self.assertFalse(fila["activo"]);self.assertEqual(fila["quitado_por"],self.ids["ADMIN"])

    def test_no_se_declara_dia_con_marcas(self):
        self.assertEqual(self.facial().status_code,201)
        r=self.pedir("POST","dias-sin-atencion","GERENTE",json={"fecha":str(BASE),"motivo":"Cierre"})
        self.assertEqual(r.status_code,409)
        self.assertIn("ya tiene marcas",r.json["mensaje"])

    def test_validaciones_excepciones(self):
        for datos in ({"fecha":"no-fecha","motivo":"x"},{"fecha":str(BASE),"motivo":"  "}):
            self.assertEqual(self.pedir("POST","dias-sin-atencion","GERENTE",json=datos).status_code,400)
        self.assertEqual(self.pedir("DELETE","dias-sin-atencion/no-fecha","ADMIN").status_code,400)
        self.assertEqual(self.pedir("DELETE","dias-sin-atencion/"+str(BASE),"ADMIN").status_code,404)

    def test_manual_despues_del_cierre_guarda_autor_y_hora(self):
        self.ahora=self.ahora.replace(hour=8,minute=11)
        r=self.manual()
        self.assertEqual(r.status_code,201)
        self.assertEqual(r.json["categoria"],"Tarde")
        self.assertEqual(r.json["marcado_por"],self.ids["GERENTE"])
        self.assertEqual(r.json["hora_marcacion"],self.ahora.isoformat())
        self.assertEqual(self.manual().status_code,409)
        c=conexion_prueba()
        try:
            with c.cursor() as q:
                q.execute("SELECT fecha,hora,metodo,motivo_manual,marcado_por FROM asistencias WHERE usuario_id=%s AND fecha=%s",(self.ids["VENDEDOR"],BASE))
                f=q.fetchone();self.assertEqual(f[0],BASE);self.assertEqual(f[1],time(8,11));self.assertEqual(f[2],"MANUAL")
                self.assertTrue(f[3]);self.assertEqual(f[4],self.ids["GERENTE"])
        finally:
            c.close()

    def test_manual_admin(self):
        self.ahora=self.ahora.replace(hour=9)
        self.assertEqual(self.manual("ADMIN").status_code,201)

    def test_manual_antes_del_cierre_y_sin_motivo(self):
        for hora in (time(7,29,59),time(7,30),time(8,10),time(8,10,59)):
            self.ahora=datetime.combine(BASE,hora,tzinfo=LIMA)
            self.assertEqual(self.manual().status_code,409)
        self.ahora=self.ahora.replace(hour=9)
        for motivo in ("", "  ", None):
            self.assertEqual(self.manual(motivo=motivo).status_code,400)
        self.assertEqual(self.manual(usuario_id=-1).status_code,404)
        self.assertEqual(self.manual(usuario_id=self.ids["GERENTE"]).status_code,404)
        self.assertEqual(self.manual(usuario_id="invalido").status_code,400)

    def test_marca_duplicada_no_duplica_y_se_audita(self):
        self.assertEqual(self.facial().status_code,201)
        r=self.facial();self.assertEqual(r.status_code,200);self.assertTrue(r.json["ya_marco"])
        c=conexion_prueba()
        try:
            with c.cursor() as q:
                q.execute("SELECT count(*) FROM asistencias WHERE usuario_id=%s AND fecha=%s",(self.ids["VENDEDOR"],BASE))
                self.assertEqual(q.fetchone()[0],1)
                q.execute("SELECT resultado FROM asistencia_verificaciones WHERE usuario_id=%s ORDER BY id",(self.ids["VENDEDOR"],))
                self.assertEqual([f[0] for f in q.fetchall()],["COINCIDE","REPETIR"])
        finally:
            c.close()

    def test_creacion_concurrente(self):
        def consultar(_):
            with self.app.test_client() as client:
                return client.get("/api/asistencia/mi-estado",headers=self.tokens["VENDEDOR"])
        with ThreadPoolExecutor(max_workers=8) as pool:
            respuestas=list(pool.map(consultar,range(8)))
        self.assertTrue(all(r.status_code==200 for r in respuestas))
        self.assertEqual(len({r.json["ventana_id"] for r in respuestas}),1)

    def test_marcas_manuales_concurrentes(self):
        self.ahora=self.ahora.replace(hour=9)
        def marcar(_):
            with self.app.test_client() as client:
                return client.post("/api/asistencia/marcar-manual",headers=self.tokens["GERENTE"],json={"usuario_id":self.ids["VENDEDOR"],"motivo":"Prueba simultánea"}).status_code
        with ThreadPoolExecutor(max_workers=4) as pool:
            estados=list(pool.map(marcar,range(4)))
        self.assertEqual(sorted(estados),[201,409,409,409])

    def test_marcar_y_declarar_cierre_son_excluyentes(self):
        self.ahora=self.ahora.replace(hour=9)
        def ejecutar(tipo):
            with self.app.test_client() as client:
                if tipo=="marca":
                    return client.post("/api/asistencia/marcar-manual",headers=self.tokens["GERENTE"],json={"usuario_id":self.ids["VENDEDOR"],"motivo":"Prueba"}).status_code
                return client.post("/api/asistencia/dias-sin-atencion",headers=self.tokens["ADMIN"],json={"fecha":str(BASE),"motivo":"Cierre"}).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            resultados=list(pool.map(ejecutar,["marca","cierre"]))
        self.assertEqual(sorted(resultados),[201,409])

    def test_endpoints_manuales_retirados(self):
        for operacion in ("abrir","cerrar","reabrir"):
            for rol in ("GERENTE","ADMIN","SECRETARIA"):
                r=self.pedir("POST","ventana/"+operacion,rol)
                self.assertEqual(r.status_code,409);self.assertIn("automática",r.json["mensaje"])

    def test_permisos_401_y_403(self):
        endpoints=[("GET","mi-estado"),("POST","marcar"),("POST","marcar-manual"),
                   ("GET","ventana/hoy"),("POST","ventana/abrir"),("POST","ventana/cerrar"),
                   ("POST","ventana/reabrir"),("GET","dias-sin-atencion"),("POST","dias-sin-atencion"),
                   ("DELETE","dias-sin-atencion/"+str(BASE))]
        trabajadores={"VENDEDOR","REPARTIDOR"}
        for metodo,ruta in endpoints:
            self.assertEqual(self.client.open("/api/asistencia/"+ruta,method=metodo).status_code,401)
            permitidos = trabajadores if ruta in ("mi-estado","marcar") else ({"GERENTE","ADMIN","SECRETARIA"} if ruta.startswith("ventana/") else {"GERENTE","ADMIN"})
            for rol in self.ids:
                if rol not in permitidos:
                    self.assertEqual(self.pedir(metodo,ruta,rol,json={}).status_code,403,(ruta,rol))

    def test_no_reescribe_historia(self):
        c=conexion_prueba()
        try:
            with c.cursor() as q:
                q.execute("SELECT fecha FROM asistencia_ventanas WHERE NOT automatica ORDER BY fecha LIMIT 1")
                fecha=q.fetchone()[0]
                q.execute("SELECT row_to_json(v) FROM asistencia_ventanas v WHERE fecha=%s",(fecha,))
                antes=q.fetchone()[0]
                estado,_=horario_asistencia(q,datetime.combine(fecha,time(8),tzinfo=LIMA))
                self.assertEqual(estado["estado"],"SIN_ATENCION")
                q.execute("SELECT row_to_json(v) FROM asistencia_ventanas v WHERE fecha=%s",(fecha,))
                self.assertEqual(q.fetchone()[0],antes)
            c.rollback()
        finally:
            c.close()

    def test_lee_parametros_y_sabado(self):
        c=conexion_prueba()
        try:
            with c.cursor() as q:
                q.execute("UPDATE parametros_asistencia SET hora_entrada_oficial='07:35',tolerancia_minutos=40 WHERE id=1")
                estado,_=horario_asistencia(q,datetime.combine(BASE+timedelta(days=5),time(8),tzinfo=LIMA))
                self.assertEqual(estado["estado"],"ABIERTA")
                self.assertTrue(estado["apertura"].endswith("07:35:00-05:00"))
                self.assertTrue(estado["cierre"].endswith("08:15:00-05:00"))
            c.rollback()
        finally:
            c.close()


def caso_limite(hora,estado,categoria,codigo):
    def probar(self):
        self.ahora=datetime.combine(BASE,hora,tzinfo=LIMA)
        r=self.pedir("GET","mi-estado")
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json["estado_ventana"],estado)
        if categoria:
            self.assertEqual(r.json["categoria"],categoria)
        self.mock_reloj.reset_mock()
        r=self.facial()
        self.assertEqual(r.status_code,codigo,r.json)
        self.assertEqual(self.mock_reloj.call_count,1)
        if codigo==201:
            self.assertEqual(r.json["hora_marcacion"],self.ahora.isoformat())
            self.assertEqual(r.json["categoria"],categoria)
    return probar

for hora,estado,categoria,codigo in [
    (time(7,29,59),"SIN_ABRIR",None,409),
    (time(7,30),"ABIERTA","Temprano",201),
    (time(7,45),"ABIERTA","Temprano",201),
    (time(7,50),"ABIERTA","Temprano",201),
    (time(7,51),"ABIERTA","Puntual",201),
    (time(8,10),"ABIERTA","Puntual",201),
    (time(8,10,59),"ABIERTA","Puntual",201),
    (time(8,10,59,999999),"ABIERTA","Puntual",201),
    (time(8,11),"VENCIDA","Tarde",409),
]:
    setattr(AsistenciaAutomaticaTest,"test_limite_"+hora.strftime("%H%M%S%f"),caso_limite(hora,estado,categoria,codigo))


def load_tests(loader, tests, pattern):
    # Mantiene las cuatro comprobaciones previas sin cambiar el archivo original.
    import test_asistencia_dashboard as anteriores
    for nombre in sorted(dir(anteriores)):
        if nombre.startswith("test_"):
            tests.addTest(unittest.FunctionTestCase(getattr(anteriores,nombre)))
    return tests
