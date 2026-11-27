"""Pruebas de la etapa B: PostgreSQL real, reloj simulado y consultas sin escrituras."""
import json
import os
import tempfile
import unittest
from datetime import date,datetime,time,timedelta
from pathlib import Path
from unittest.mock import patch
from flask import Flask
from config import Config
from scripts import datos_asistencia_test as datos
from routes import asistencia_dashboard_routes as reportes
from routes import dashboard_resumen_routes as resumen
from services.asistencia_horario import LIMA,contexto_horario,consultar_horario
from utils.auth_utils import generar_token

DIA=date(2093,1,1)
while DIA.weekday()!=0:DIA+=timedelta(days=1)


def conexion_lectura():
    c=datos.conexion_test()
    c.rollback()
    c.set_session(readonly=True)
    return c


class TableroAsistenciaEtapaBTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.getenv('DB_NAME')!='albeyro_test' or Config.DB_NAME!='albeyro_test':
            raise unittest.SkipTest('Solo albeyro_test; no se abrió una conexión')
        cls.app=Flask(__name__);cls.app.config['TESTING']=True
        cls.app.register_blueprint(reportes.asistencia_dashboard_bp)
        cls.app.register_blueprint(resumen.dashboard_resumen_bp)

    def setUp(self):
        self.ahora=datetime.combine(DIA,time(10),tzinfo=LIMA)
        self.tmp=tempfile.TemporaryDirectory(prefix='albeyro_etapa_b_')
        self.addCleanup(self.tmp.cleanup)
        p=patch.object(datos,'BASE',Path(self.tmp.name)/'datos.json');p.start();self.addCleanup(p.stop)
        self.estado=datos.crear(self.ahora)
        self.extras=[]
        self.addCleanup(self.limpiar)
        self.client=self.app.test_client()
        self.v=self.estado['vendedores']
        self.tokens={r:{'Authorization':'Bearer '+generar_token(i,r)} for r,i in self.estado['roles'].items()}
        self.tokens['VENDEDOR']={'Authorization':'Bearer '+generar_token(self.v[0],'VENDEDOR')}
        for destino in ('routes.asistencia_dashboard_routes.get_connection','routes.dashboard_resumen_routes.get_connection','utils.decorators.get_connection'):
            p=patch(destino,side_effect=conexion_lectura);p.start();self.addCleanup(p.stop)
        self.reloj=patch.object(reportes,'ahora_lima',side_effect=lambda:self.ahora)
        self.mock_reloj=self.reloj.start();self.addCleanup(self.reloj.stop)
        p=patch.object(resumen,'ahora_lima',side_effect=lambda:self.ahora);p.start();self.addCleanup(p.stop)

    def limpiar(self):
        c=datos.conexion_test()
        try:
            with c.cursor() as q:
                for tabla,id_ in reversed(self.extras):
                    q.execute('DELETE FROM '+tabla+' WHERE id=%s',(id_,))
                q.execute('DELETE FROM asistencia_dias_sin_atencion WHERE creado_por=%s',(self.estado['roles']['GERENTE'],))
            c.commit()
        finally:c.close()
        resultado=datos.borrar()
        self.assertTrue(resultado['conteos_restaurados'])

    def pedir(self,ruta,rol='GERENTE',**kw):
        return self.client.get('/api/asistencia/dashboard/'+ruta,headers=self.tokens[rol],**kw)

    def fila(self,respuesta,indice=0,clave='trabajadores'):
        self.assertEqual(respuesta.status_code,200,respuesta.json)
        return next(f for f in respuesta.json[clave] if f['usuario_id']==self.v[indice])

    def puntualidad(self,desde=DIA,hasta=DIA):
        return self.pedir('puntualidad',query_string={'desde':str(desde),'hasta':str(hasta)})

    def insertar_marca(self,fecha,hora,metodo='FACIAL',autor=None):
        c=datos.conexion_test()
        try:
            with c.cursor() as q:
                q.execute("""INSERT INTO asistencias(usuario_id,tipo,fecha,hora,registrado_en,metodo,marcado_por,motivo_manual)
                             VALUES (%s,'ENTRADA',%s,%s,%s,%s,%s,%s) RETURNING id""",
                          (self.v[0],fecha,hora,datetime.combine(fecha,hora,tzinfo=LIMA),metodo,autor,'Motivo de prueba' if metodo=='MANUAL' else None))
                self.extras.append(('asistencias',q.fetchone()[0]))
            c.commit()
        finally:c.close()

    def sin_atencion(self,fecha):
        c=datos.conexion_test()
        try:
            with c.cursor() as q:
                q.execute("INSERT INTO asistencia_dias_sin_atencion(fecha,motivo,creado_por,creado_en) VALUES (%s,'Cierre de prueba',%s,%s)",
                          (fecha,self.estado['roles']['GERENTE'],self.ahora))
            c.commit()
        finally:c.close()

    def test_dias_esperados_sin_ventanas_y_limites(self):
        r=self.puntualidad()
        self.assertEqual(self.fila(r,0)['porcentaje_temprano'],100)
        self.assertEqual(self.fila(r,1)['porcentaje_puntual'],100)
        self.assertEqual(self.fila(r,2)['porcentaje_tarde'],100)
        self.assertEqual(self.fila(r,3)['dias_sin_marcar'],1)
        c=datos.conexion_test()
        try:
            with c.cursor() as q:
                q.execute('SELECT count(*) FROM asistencia_ventanas');self.assertEqual(q.fetchone()[0],self.estado['conteos']['asistencia_ventanas'])
        finally:c.close()

    def test_hoy_abierto_no_genera_falta(self):
        self.ahora=self.ahora.replace(hour=8,minute=10,second=59)
        r=self.pedir('hoy','SECRETARIA');self.assertIsNone(r.json['faltas'])
        self.assertEqual(r.json['ventana']['estado'],'ABIERTA')
        self.assertEqual(self.fila(r,3,'llegadas_hoy')['categoria'],'Pendiente')
        self.assertEqual(self.fila(self.puntualidad(),3)['dias_observados'],0)
        r=self.pedir('riesgo-manana');self.assertEqual(r.status_code,200)
        self.ahora=self.ahora.replace(hour=8,minute=11,second=0)
        r=self.pedir('hoy');self.assertEqual(self.fila(r,3,'llegadas_hoy')['categoria'],'Sin marcar')
        self.assertEqual(self.fila(self.puntualidad(),3)['dias_sin_marcar'],1)

    def test_hoy_antes_apertura(self):
        self.ahora=self.ahora.replace(hour=7,minute=29,second=59)
        r=self.pedir('hoy');self.assertEqual(r.json['ventana']['estado'],'SIN_ABRIR');self.assertIsNone(r.json['faltas'])
        self.assertEqual(r.json['presentes'],0)

    def test_dia_sin_atencion_y_domingo(self):
        fecha=DIA+timedelta(days=1);self.sin_atencion(fecha)
        self.ahora=datetime.combine(fecha,time(10),tzinfo=LIMA)
        r=self.pedir('hoy');self.assertEqual(r.json['esperados'],0);self.assertEqual(r.json['faltas'],0)
        self.assertEqual(self.fila(self.puntualidad(fecha,fecha))['dias_observados'],0)
        self.assertTrue(all(f['estado']=='Hoy no hay atención' for f in self.pedir('actividad').json['vendedores']))
        self.ahora=datetime.combine(DIA+timedelta(days=6),time(10),tzinfo=LIMA)
        self.assertEqual(self.pedir('hoy').json['esperados'],0)
        self.assertTrue(all(f['estado']=='Hoy no hay atención' for f in self.pedir('actividad').json['vendedores']))

    def test_pasado_antes_vigencia_no_se_reclasifica(self):
        c=datos.conexion_test()
        try:
            with c.cursor() as q:
                q.execute('SELECT horario_automatico_desde FROM parametros_asistencia WHERE id=1');fecha=q.fetchone()[0]-timedelta(days=1)
        finally:c.close()
        while fecha.weekday()==6:fecha-=timedelta(days=1)
        self.insertar_marca(fecha,time(7,50))
        self.assertEqual(self.fila(self.puntualidad(fecha,fecha))['porcentaje_puntual'],100)

    def test_historial_distinto_por_fecha(self):
        c=datos.conexion_test()
        try:
            with c.cursor() as q:
                for fecha,hora in [(date(2026,10,1),time(7,40)),(date(2026,10,10),time(7,45))]:
                    q.execute("""INSERT INTO parametros_asistencia_historial(parametros_id,hora_entrada_oficial,tolerancia_minutos,
                                 temprano_hasta,dias_laborales,cambiado_en) VALUES (1,'07:30',40,%s,%s,%s) RETURNING id""",
                              (hora,['LUNES','MARTES','MIERCOLES','JUEVES','VIERNES','SABADO'],datetime.combine(fecha,time(),tzinfo=LIMA)))
                    self.extras.append(('parametros_asistencia_historial',q.fetchone()[0]))
            c.commit()
        finally:c.close()
        for fecha,esperada in [(date(2026,10,5),'porcentaje_puntual'),(date(2026,10,12),'porcentaje_temprano')]:
            self.insertar_marca(fecha,time(7,45))
            self.assertEqual(self.fila(self.puntualidad(fecha,fecha))[esperada],100)

    def test_tarde_solo_manual_con_autor_autorizado(self):
        fecha=DIA+timedelta(days=1);self.ahora=datetime.combine(fecha,time(10),tzinfo=LIMA)
        self.insertar_marca(fecha,time(8,12),'FACIAL')
        r=self.fila(self.puntualidad(fecha,fecha));self.assertEqual(r['porcentaje_tarde'],0);self.assertEqual(r['dias_sin_marcar'],1)
        c=datos.conexion_test()
        try:
            with c.cursor() as q:
                q.execute("UPDATE asistencias SET metodo='MANUAL',marcado_por=%s,motivo_manual='Prueba' WHERE id=%s",(self.estado['roles']['SECRETARIA'],self.extras[-1][1]))
            c.commit()
        finally:c.close()
        self.assertEqual(self.fila(self.puntualidad(fecha,fecha))['porcentaje_tarde'],0)
        c=datos.conexion_test()
        try:
            with c.cursor() as q:q.execute('UPDATE asistencias SET marcado_por=%s WHERE id=%s',(self.estado['roles']['ADMIN'],self.extras[-1][1]))
            c.commit()
        finally:c.close()
        self.assertEqual(self.fila(self.puntualidad(fecha,fecha))['porcentaje_tarde'],100)

    def test_fuera_sin_marca_no_es_tarde(self):
        r=self.fila(self.puntualidad(),3)
        self.assertEqual(r['porcentaje_tarde'],0);self.assertEqual(r['dias_sin_evidencia_suficiente'],1)
        r=self.fila(self.pedir('riesgo-manana'),3)
        self.assertEqual(r['factores']['tardias_confirmadas_ultimos_10_dias'],0)
        self.assertTrue(r['factores']['sin_evidencia_suficiente'])

    def test_riesgo_excluye_hoy_abierto_y_conserva_formula(self):
        r=self.fila(self.pedir('riesgo-manana'),0)
        self.assertEqual(r['dias_con_ventana'],20)
        self.assertEqual(r['puntaje'],0)
        self.assertEqual(r['nivel'],'verde')
        self.ahora=self.ahora.replace(hour=8,minute=0)
        r=self.fila(self.pedir('riesgo-manana'),0)
        self.assertEqual(r['dias_con_ventana'],20)
        self.assertEqual(r['dias_observados'],19)

    def test_cada_estado_de_actividad(self):
        r=self.pedir('actividad')
        for i,esperado in enumerate(['Actividad reciente','Con actividad hoy','Ingresó hoy, sin actividad registrada','Sin actividad registrada hoy','Actividad reciente','Sin actividad registrada hoy']):
            fila=self.fila(r,i,'vendedores');self.assertEqual(fila['estado'],esperado)
        self.assertEqual(self.fila(r,0,'vendedores')['totales'],{'pedidos':1,'visitas':0,'total_pedidos':'125.50'})
        self.assertEqual(self.fila(r,2,'vendedores')['asistencia']['categoria'],'Tarde')
        self.assertEqual(self.fila(r,5,'vendedores')['totales']['pedidos'],0)

    def test_umbral_30_minutos(self):
        self.ahora=self.ahora.replace(hour=10,minute=15)
        self.assertEqual(self.fila(self.pedir('actividad'),0,'vendedores')['estado'],'Actividad reciente')
        self.ahora=self.ahora.replace(second=1)
        self.assertEqual(self.fila(self.pedir('actividad'),0,'vendedores')['estado'],'Con actividad hoy')

    def test_fin_jornada_leido_de_parametros(self):
        self.ahora=self.ahora.replace(hour=17,minute=30)
        self.assertNotEqual(self.fila(self.pedir('actividad'),0,'vendedores')['estado'],'Jornada finalizada')
        self.ahora=self.ahora.replace(second=1)
        r=self.pedir('actividad');self.assertEqual(self.fila(r,0,'vendedores')['estado'],'Jornada finalizada')
        self.assertEqual(self.fila(r,0,'vendedores')['totales']['pedidos'],1)

    def test_detalle_ordenado_con_eventos_y_origen_ocr(self):
        r=self.pedir(f'vendedores/{self.v[1]}/actividad')
        self.assertEqual(r.status_code,200,r.json)
        eventos=r.json['eventos'];self.assertEqual([e['hora'] for e in eventos],sorted(e['hora'] for e in eventos))
        self.assertEqual([e['tipo'] for e in eventos],['Ingreso al sistema','Asistencia','Pedido','Visita'])
        self.assertEqual(eventos[1]['categoria'],'Puntual');self.assertEqual(eventos[2]['origen'],'OCR')
        self.assertEqual(eventos[3]['permanencia_segundos'],300)
        self.assertEqual(r.json['totales'],{'pedidos':1,'visitas':1,'total_pedidos':'240.00'})

    def test_detalle_manual_muestra_autor_y_motivo(self):
        r=self.pedir(f'vendedores/{self.v[2]}/actividad');self.assertEqual(r.status_code,200)
        marca=r.json['asistencia'];self.assertEqual(marca['categoria'],'Tarde');self.assertEqual(marca['metodo'],'MANUAL')
        self.assertEqual(marca['marcado_por']['id'],self.estado['roles']['GERENTE']);self.assertTrue(marca['motivo'])

    def test_detalle_vacio(self):
        fecha=DIA-timedelta(days=35)
        r=self.pedir(f'vendedores/{self.v[3]}/actividad',query_string={'fecha':str(fecha)})
        self.assertEqual(r.status_code,200);self.assertEqual(r.json['eventos'],[])
        self.assertEqual(r.json['totales']['pedidos'],0)

    def test_detalle_fecha_invalida_futura_y_vendedor_inexistente(self):
        for valor in ('','no-fecha',str(DIA+timedelta(days=1))):
            self.assertEqual(self.pedir(f'vendedores/{self.v[0]}/actividad',query_string={'fecha':valor}).status_code,400)
        self.assertEqual(self.pedir('vendedores/2147483647/actividad').status_code,404)

    def test_no_hay_coordenadas_ni_etiquetas_prohibidas(self):
        for ruta in ('actividad',f'vendedores/{self.v[1]}/actividad'):
            texto=json.dumps(self.pedir(ruta).json,ensure_ascii=False).lower()
            for palabra in ('latitud','longitud','coordenada','ubicacion','desconectado','en vivo'):
                self.assertNotIn(palabra,texto)

    def test_resumen_de_asistencia_y_resto_del_inicio(self):
        r=self.client.get('/api/dashboard/resumen',headers=self.tokens['GERENTE'])
        self.assertEqual(r.status_code,200,r.json)
        self.assertIn('operacion_hoy',r.json)
        bloque=r.json['operacion_hoy']['asistencia'];self.assertEqual(bloque['ventana'],'cerrada');self.assertEqual(bloque['cierra_en'],'08:10')
        self.assertIn('ventas',r.json['kpis']);self.assertEqual(r.json['errores'],[])
        self.ahora=self.ahora.replace(hour=8,minute=10,second=59)
        c=conexion_lectura()
        try:
            with c.cursor() as q:self.assertIsNone(resumen._operacion_asistencia(q,DIA,self.ahora)['faltas'])
        finally:c.close()

    def test_resumen_dia_sin_atencion(self):
        fecha=DIA+timedelta(days=1);self.sin_atencion(fecha);self.ahora=datetime.combine(fecha,time(10),tzinfo=LIMA)
        c=conexion_lectura()
        try:
            with c.cursor() as q:
                bloque=resumen._operacion_asistencia(q,fecha,self.ahora)
                self.assertEqual(bloque['ventana'],'sin_atencion');self.assertEqual(bloque['faltas'],0)
        finally:c.close()

    def test_permisos_401_y_403(self):
        for ruta in ('hoy','puntualidad','riesgo-manana','actividad',f'vendedores/{self.v[0]}/actividad'):
            self.assertEqual(self.client.get('/api/asistencia/dashboard/'+ruta).status_code,401)
            for rol in ('SECRETARIA','VENDEDOR','REPARTIDOR'):
                r=self.pedir(ruta,rol)
                self.assertEqual(r.status_code,200 if ruta=='hoy' and rol=='SECRETARIA' else 403,(ruta,rol))
            for rol in ('GERENTE','ADMIN'):
                self.assertEqual(self.pedir(ruta,rol).status_code,200,(ruta,rol))

    def test_un_reloj_y_todas_las_consultas_solo_lectura(self):
        for ruta in ('hoy','puntualidad','riesgo-manana','actividad',f'vendedores/{self.v[0]}/actividad'):
            self.mock_reloj.reset_mock()
            self.assertEqual(self.pedir(ruta).status_code,200)
            self.assertEqual(self.mock_reloj.call_count,1)

    def test_script_rechaza_base_real_sin_conectar(self):
        with patch.dict(os.environ,{'DB_NAME':'albeyro'}),patch.object(datos.psycopg2,'connect') as conectar:
            with self.assertRaises(RuntimeError):datos.conexion_test()
            conectar.assert_not_called()
