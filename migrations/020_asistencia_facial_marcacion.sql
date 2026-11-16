-- Migracion 020: motivo para marcaciones MANUAL hechas por el gerente.
-- Las similitudes de marcacion FACIAL se auditan en asistencia_verificaciones.

BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM schema_migraciones WHERE version = '020') THEN
        RAISE EXCEPTION 'La migracion 020 ya fue aplicada.';
    END IF;
END $$;

ALTER TABLE asistencias
    ADD COLUMN motivo_manual TEXT;

INSERT INTO schema_migraciones (version, descripcion)
VALUES ('020', 'Motivo de marcaciones manuales de asistencia');

COMMIT;
