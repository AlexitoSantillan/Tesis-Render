# Tablero de asistencia — etapa B

## Alcance y permisos

Los reportes y el bloque de asistencia del resumen usan el cálculo central de
services/asistencia_horario.py en modo de consulta: no crean ventanas ni toman
bloqueos de escritura. No se añadieron ni ejecutaron migraciones.

- GET /api/asistencia/dashboard/hoy: GERENTE, ADMIN y SECRETARIA.
- GET /api/asistencia/dashboard/puntualidad?desde=AAAA-MM-DD&hasta=AAAA-MM-DD:
  GERENTE y ADMIN.
- GET /api/asistencia/dashboard/riesgo-manana: GERENTE y ADMIN.
- GET /api/asistencia/dashboard/actividad: GERENTE y ADMIN; vendedores activos.
- GET /api/asistencia/dashboard/vendedores/ID/actividad?fecha=AAAA-MM-DD:
  GERENTE y ADMIN; también permite consultar un vendedor inactivo existente.
  Sin fecha se consulta hoy; fecha inválida o futura devuelve 400.

## Días y categorías

Se cuentan fechas del horario, no filas de asistencia_ventanas. Se excluyen los
 domingos, los días no laborables y los días sin atención activos. Solo los días
esperados ya terminados entran en los denominadores de puntualidad y riesgo;
hoy, antes del cierre, una persona sin marca aparece como Pendiente, sin falta.
En un día sin atención aparece No corresponde.

Desde horario_automatico_desde se incluyen los minutos completos de 07:50
(Temprano) y 08:10 (Puntual). La marca posterior solo es Tarde si es MANUAL,
con motivo y responsable GERENTE o ADMIN. Las marcas irregulares se muestran
como Marca por revisar en el detalle y no se aceptan como evidencia en los
reportes. Un intento FUERA_DE_VENTANA nunca se convierte en una llegada tarde.

Antes de la vigencia se seleccionan los parámetros del historial según la fecha
local del cambio. Para fechas anteriores al primer historial se usa su primera
instantánea: la configuración anterior que preservó la 025. No se inventa un
historial anterior al disponible. La fórmula, pesos y niveles de riesgo se
conservan; se corrigen las fechas esperadas y el aviso de evidencia insuficiente.
El campo dias_con_ventana se conserva por compatibilidad y ahora cuenta días
esperados terminados, aunque no tengan una ventana guardada.

## Actividad y detalle

ACTIVIDAD_RECIENTE_MINUTOS = 30 es una constante de presentación documentada
 en services/asistencia_actividad.py. Incluye el instante de los 30 minutos.
La actividad comercial procede únicamente de pedidos.fecha_creacion y
visitas.registrado_en. El login procede de usuarios.ultimo_login_en. No se
consultan ni se devuelven coordenadas. Se descartan eventos posteriores al reloj
del servidor y los eventos de otros días. Las cantidades monetarias son cadenas
con dos decimales, sin convertir el dinero a float.

Después de hora_fin de parametros_monitoreo aparece Jornada finalizada y se
mantienen los totales del día. A la hora exacta de cierre todavía se muestra el
estado actual. Domingo o día sin atención prevalecen sobre el cierre de jornada.

La línea de tiempo ordena asistencia, pedidos, visitas y último ingreso. Las
visitas incluyen inicio, fin, resultado y permanencia en segundos. La hora del
evento es la hora de registro del servidor. Las marcas manuales muestran quién
y por qué. Solo existe un campo de último login: si un ingreso posterior lo
reemplaza, no es posible reconstruir ingresos antiguos. La respuesta lo aclara.

## Pruebas y datos sintéticos

En PowerShell, dentro del backend:

```powershell
$env:DB_NAME = 'albeyro_test'
$env:ENABLE_SCHEDULER = '0'
$env:PYTHONDONTWRITEBYTECODE = '1'
.\venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_asistencia*.py' -v
```

Las conexiones de los reportes se fuerzan a solo lectura durante las pruebas.
La suite usa el generador ampliado, reloj simulado, usuarios propios y un
manifiesto temporal. Al terminar borra las filas sintéticas y comprueba los
conteos de todas las tablas. Las secuencias pueden avanzar, como es normal.

También puede probarse el comando directamente:

```powershell
.\venv\Scripts\python.exe -B scripts\datos_asistencia_test.py --crear --fecha-referencia 2026-11-26
.\venv\Scripts\python.exe -B scripts\datos_asistencia_test.py --borrar
```

Sin --fecha-referencia usa la fecha del servidor. Se crean seis vendedores y
cuentas de prueba para GERENTE, ADMIN, SECRETARIA y REPARTIDOR, un cliente,
marcas de veinte días laborables, intentos fuera de ventana, tres pedidos,
tres visitas y logins a distintas horas. No modifica cuentas existentes y no
crea ventanas. A las 10:00 simuladas hay actividad reciente, actividad anterior,
solo login y ausencia de eventos; también hay eventos posteriores para comprobar
que no se anticipen. Las cuentas sintéticas no tienen contraseña utilizable.
--borrar verifica que los conteos vuelvan a los anteriores; si no coinciden,
revierte la limpieza y conserva el manifiesto para revisión.

No iniciar el backend con la configuración de la base real para estas pruebas.
Flutter, plantillas y JavaScript quedan para la etapa C. No se hizo commit.
