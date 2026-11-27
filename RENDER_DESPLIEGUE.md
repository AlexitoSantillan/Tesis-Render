# Despliegue de Albeyro en Render

## 1. Crear PostgreSQL

1. Crea un PostgreSQL 17 vacío y un servicio web Python en la misma región de Render. Con un Blueprint, `render.yaml` declara los dos recursos. Si prefieres preparar la base antes del primer despliegue web, crea primero PostgreSQL desde el panel y después configura el servicio web manualmente con los comandos del Blueprint.
2. El Blueprint usa el plan gratuito en Oregon para ambos recursos. **La base gratuita de Render caduca a los 30 días.** El Blueprint carga los datos de conexión interna en el servicio web. Para aplicar el esquema desde un equipo externo, habilita temporalmente el acceso para tu IP y usa el host externo en la sección de conexión de Render.
3. Usa un cliente `psql` actualizado de PostgreSQL 17 o posterior. Abre la sesión desde la raíz del repositorio. En el siguiente ejemplo, sustituye los marcadores por los datos de Render. `psql` pedirá la contraseña sin mostrarla.

```text
psql -X -W -v ON_ERROR_STOP=1 "host=HOST_EXTERNO port=PUERTO dbname=BASE user=USUARIO sslmode=require"
```

## 2. Aplicar el esquema y las migraciones

En la base vacía, ejecuta estos archivos en orden. Cada invocación de `\i` usa el directorio desde el que abriste `psql`. Si un archivo falla, corrige la causa antes de continuar.

```text
\i diagramas/esquema_albeyro.sql
\i migrations/024_asistencia_horario.sql
\i migrations/025_asistencia_automatica.sql
\q
```

El esquema base es un volcado de estructura de PostgreSQL 17.11 que llega a la migración **023**. Incluye `zonas`, `rutas`, `ruta_vendedores` y `asignaciones_clientes.ruta_id`. La 024 agrega los parámetros de asistencia y la 025 incorpora el horario automático, los días sin atención y el responsable de la marcación. Las migraciones 003–023 ya están representadas en la estructura.

Después del esquema base, aplica únicamente las migraciones pendientes de `migrations/` con formato `NNN_nombre.sql`, en orden numérico ascendente. Excluye de la instalación los archivos `*_rollback.sql`, todo el contenido de `respaldo_r4c2b/` y los archivos `scripts/limpiar_test_*.sql`.

El volcado de estructura deja vacías las tablas de usuarios, catálogos y el historial previo de `schema_migraciones`. Para una instalación nueva, aprovisiona un usuario administrador por el procedimiento autorizado de tu equipo y carga los datos iniciales que el negocio necesita. Para una instalación sin datos previos, usa como referencia las sentencias de datos de las migraciones 003 y 004 para `presentaciones` y la inserción de la fila `id = 1` de `parametros_monitoreo` en la migración 011. Ejecuta solo las sentencias de datos aprobadas. La migración 024 inicializa `parametros_asistencia`.

## 3. Configurar el servicio web

Usa `pip install -r requirements.txt` para construir y `gunicorn app:app --workers 1 --threads 4 --timeout 120 --bind 0.0.0.0:$PORT` para iniciar. Render asigna `PORT`. Mantén **un solo worker** en Render para que el proceso tenga una sola instancia del scheduler.

Configura estas variables en **Environment** del servicio.

| Variables | Configuración |
| --- | --- |
| `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` | El Blueprint las obtiene de `albeyro-db`. Si creas el servicio manualmente, usa los datos de conexión interna de PostgreSQL de Render. |
| `PGSSLMODE`, `PYTHON_VERSION` | El Blueprint las fija en `require` y `3.13.13`. Repite esos ajustes si creas el servicio manualmente. |
| `SECRET_KEY` | Clave privada de firma de la aplicación. |
| `CORS_ORIGINS` | Orígenes permitidos separados por comas, con esquema y puerto si aplica. Usa solo el origen, sin ruta ni barra final. Omite la variable si todo se sirve desde el mismo origen. |
| `UPLOADS_DIR` | Ruta absoluta dentro del disco persistente, por ejemplo `/var/data/uploads`. |
| `ENABLE_SCHEDULER` | Usa `1` para activar las tareas programadas después de inicializar la base. Si se omite, el scheduler queda apagado. |
| `FACE_MODELS_DIR`, `FACE_ENCRYPTION_KEY` | Directorio de los modelos y clave Fernet para cifrar los datos faciales. Conserva la misma clave si restauras datos faciales ya cifrados. |
| `LLM_PROVIDER`, `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`, `ANTHROPIC_MODEL_FALLBACK` | Configura el proveedor, la credencial y los modelos si habilitas la integración con Anthropic. |
| `FACE_UMBRAL_ACEPTAR`, `FACE_UMBRAL_REPETIR`, `FACE_FRAMES_MIN`, `FACE_FRAMES_TOTAL`, `FACE_REGISTRO_SIMILITUD_MIN` | Ajustes opcionales de la verificación y el registro facial. |
| `FACE_NITIDEZ_MIN`, `FACE_NITIDEZ_MIN_FRENTE`, `FACE_NITIDEZ_MIN_LATERAL`, `FACE_DETECTOR_SCORE_MIN` | Ajustes opcionales de calidad y detección. |
| `FACE_POSE_FRENTE_MAX`, `FACE_POSE_LADO_MIN`, `FACE_POSE_IZQUIERDA_SIGNO` | Ajustes opcionales de pose facial. |
| `FACE_DEBUG_GUARDAR` | Solo `1` habilita capturas de depuración en el directorio temporal del sistema. Para producción, omite la variable o usa `0`. |

Si el Blueprint solicita un valor opcional que quieres dejar por defecto, omite ese ajuste en Environment. Las opciones numéricas requieren un valor válido cuando están presentes. Introduce las credenciales únicamente en el panel y mantén `FLASK_DEBUG` desactivado en Render.

## 4. Montar el disco y cargar los modelos faciales

1. En el servicio web, adjunta un disco persistente en un plan que lo admita y configura el punto de montaje, por ejemplo `/var/data`. Usa `/var/data/uploads` para `UPLOADS_DIR` y `/var/data/models/faciales` para `FACE_MODELS_DIR`.
2. Desde una copia de confianza de `models/faciales`, transfiere `face_detection_yunet_2023mar.onnx`, `face_recognition_sface_2021dec.onnx` y `VERSIONES.txt` a `FACE_MODELS_DIR`. Puedes usar la Shell de Render para descargarlos desde un almacenamiento privado con acceso temporal. Crea primero el directorio con `mkdir -p "$FACE_MODELS_DIR"` y guarda los tres archivos directamente en él.
3. Conserva los nombres exactos y el `VERSIONES.txt` correspondiente a esos binarios. El servicio lee los SHA-256 del manifiesto y comprueba los dos archivos al cargar los modelos.
4. Si migras archivos privados existentes, copia el contenido de `uploads` al nuevo `UPLOADS_DIR` preservando sus subcarpetas, como `perfiles`, `firmas`, `evidencias`, `comprobantes` y `rostros`. Las referencias guardadas conservan el prefijo `uploads/`.
5. Despliega desde el panel y verifica el inicio de Gunicorn en los logs. Con la base y los datos iniciales listos, prueba el inicio de sesión y los módulos que habilitaste.
