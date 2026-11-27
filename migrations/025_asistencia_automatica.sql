-- Ventana automática. Conserva las ventanas y marcas anteriores.
BEGIN;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM schema_migraciones WHERE version = '025') THEN
        ALTER TABLE parametros_asistencia
            ADD COLUMN horario_automatico_desde DATE;
        INSERT INTO parametros_asistencia_historial
            (parametros_id, hora_entrada_oficial, tolerancia_minutos,
             temprano_hasta, dias_laborales, cambiado_por, cambiado_en)
        SELECT id, hora_entrada_oficial, tolerancia_minutos, temprano_hasta,
               dias_laborales, actualizado_por, actualizado_en
        FROM parametros_asistencia WHERE id = 1;
        UPDATE parametros_asistencia
        SET temprano_hasta = TIME '07:50',
            horario_automatico_desde = (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date,
            actualizado_por = NULL, actualizado_en = CURRENT_TIMESTAMP
        WHERE id = 1;
        ALTER TABLE parametros_asistencia
            ALTER COLUMN temprano_hasta SET DEFAULT TIME '07:50',
            ALTER COLUMN horario_automatico_desde SET NOT NULL;
        INSERT INTO parametros_asistencia_historial
            (parametros_id, hora_entrada_oficial, tolerancia_minutos,
             temprano_hasta, dias_laborales, cambiado_por, cambiado_en)
        SELECT id, hora_entrada_oficial, tolerancia_minutos, temprano_hasta,
               dias_laborales, actualizado_por, actualizado_en
        FROM parametros_asistencia WHERE id = 1;
        ALTER TABLE asistencia_ventanas
            DROP CONSTRAINT asistencia_ventanas_cierra_check,
            ADD CONSTRAINT asistencia_ventanas_cierra_check CHECK (cierra_en > abierta_en),
            ALTER COLUMN abierta_por DROP NOT NULL,
            ADD COLUMN automatica BOOLEAN NOT NULL DEFAULT FALSE;
        CREATE TABLE asistencia_dias_sin_atencion (
            fecha DATE PRIMARY KEY,
            motivo TEXT NOT NULL CHECK (length(trim(motivo)) > 0),
            creado_por INTEGER NOT NULL REFERENCES usuarios(id),
            creado_en TIMESTAMPTZ NOT NULL,
            activo BOOLEAN NOT NULL DEFAULT TRUE,
            quitado_por INTEGER REFERENCES usuarios(id),
            quitado_en TIMESTAMPTZ
        );
        ALTER TABLE asistencias
            ADD COLUMN marcado_por INTEGER REFERENCES usuarios(id);
        INSERT INTO schema_migraciones (version, descripcion)
        VALUES ('025', 'Ventana automática, días sin atención y responsable manual');
    END IF;
END $$;
COMMIT;
