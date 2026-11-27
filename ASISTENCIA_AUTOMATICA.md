# Asistencia automática — migración 025

## Alcance

El servidor usa America/Lima y toma su hora una vez por solicitud.
La apertura y el cierre se leen de parametros_asistencia: actualmente 07:30 y
08:10, de lunes a sábado. Todo el minuto 08:10 está admitido; desde 08:11
solo GERENTE y ADMIN pueden hacer una marca MANUAL con motivo. Temprano
incluye el minuto 07:50. Ninguna marca acepta la fecha o la hora del teléfono.

La ventana se crea al primer acceso con su fecha única y un bloqueo por día.
Su apertura no depende de la hora de acceso ni del scheduler. No se modifican
ventanas históricas. La 025 registra horario_automatico_desde y guarda los
parámetros anteriores y nuevos en parametros_asistencia_historial.

## Endpoints

- GET /api/asistencia/mi-estado: VENDEDOR y REPARTIDOR.
- POST /api/asistencia/marcar: los mismos roles; conserva la validación facial.
- GET /api/asistencia/ventana/hoy: GERENTE, ADMIN y SECRETARIA.
- POST /api/asistencia/ventana/abrir, /cerrar y /reabrir: ya no cambian datos;
  responden 409 explicando que la asistencia es automática.
- POST /api/asistencia/marcar-manual: GERENTE y ADMIN; JSON con usuario_id y
  motivo. Guarda marcado_por, motivo_manual y la hora del servidor. Solo
  después del cierre, en día de atención, trabajador activo y sin marca previa.
- GET /api/asistencia/dias-sin-atencion: GERENTE y ADMIN; devuelve también el
  historial de días quitados, con activo=false.
- POST /api/asistencia/dias-sin-atencion: los mismos roles; JSON con fecha
  (AAAA-MM-DD) y motivo. No admite días que ya tengan marcas ni fechas repetidas.
- DELETE /api/asistencia/dias-sin-atencion/AAAA-MM-DD: los mismos roles;
  desactiva la excepción y conserva quién y cuándo la quitó.

La fecha que se envía para declarar un día sin atención es la fecha que el
responsable está administrando; no sustituye el reloj de las marcaciones.

## Pruebas únicamente en albeyro_test

Desde PowerShell, en la carpeta del backend:

```powershell
$env:DB_NAME = 'albeyro_test'
$env:ENABLE_SCHEDULER = '0'
$env:PYTHONDONTWRITEBYTECODE = '1'
.\venv\Scripts\python.exe -B -m unittest discover -s tests -p test_asistencia_automatica.py -v
```

Requieren la 025 aplicada en albeyro_test. La prueba verifica dos veces el
nombre de la base antes de conectar; no importa app.py ni inicia el scheduler.
Usa usuarios sintéticos y fechas reservadas desde enero de 2092, comprueba
que no existan datos allí y elimina sus propios datos. Comprueba al terminar
que los conteos de todas las tablas coincidan con los anteriores. Las secuencias
pueden avanzar, como es normal en PostgreSQL. Fotos e inferencia facial se
simulan; autenticación, restricciones, consultas y concurrencia usan PostgreSQL.
Incluye las cuatro comprobaciones anteriores del tablero sin modificar ese archivo.

## Despliegue y etapa siguiente

No se cambió .env: iniciar el servidor sin seleccionar explícitamente la base
puede seguir apuntando a la base real. En este trabajo la 025 solo se aplicó a
albeyro_test, después de pg_dump; no arrancar estos endpoints contra albeyro
antes de su despliegue autorizado con la migración correspondiente.

Flutter, las plantillas, el JavaScript y el scheduler siguen sin cambios.
Los reportes y el resumen ya fueron adaptados en la etapa B; consulta
ASISTENCIA_ETAPA_B.md para las reglas, los endpoints y las pruebas actualizadas.
Las cinco ventanas anteriores conservan sus valores.
