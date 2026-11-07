-- Reversión preparada para la migración 009.
-- Ejecutar externamente dentro de BEGIN/ROLLBACK o con revisión previa.

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pedido_condicion_historial) THEN
        RAISE EXCEPTION 'No se puede revertir 009: pedido_condicion_historial tiene filas.';
    END IF;

    IF EXISTS (
        SELECT 1
          FROM pedidos
         WHERE condicion_pago = 'CREDITO'
           AND (
               credito_autorizado_por IS NULL
               OR credito_autorizado_por <> vendedor_id
           )
    ) THEN
        RAISE EXCEPTION 'No se puede revertir 009: hay pedidos CREDITO cuya autorización no coincide con vendedor_id.';
    END IF;
END $$;

DROP FUNCTION fn_cambiar_condicion_pago(integer, integer, character varying, text);

DROP FUNCTION fn_verificar_pago(integer, integer, character varying, text);

CREATE OR REPLACE FUNCTION public.fn_verificar_pago(
    p_pago_id integer,
    p_usuario_id integer,
    p_estado varchar(15),
    p_observacion text
)
RETURNS void
LANGUAGE plpgsql
AS $function$
DECLARE
    v_rol VARCHAR(20);
    v_pago pagos%ROWTYPE;
    v_estado VARCHAR(15);
BEGIN
    SELECT rol INTO v_rol FROM usuarios WHERE id = p_usuario_id AND activo = TRUE;
    IF v_rol NOT IN ('GERENTE','ADMIN') THEN
        RAISE EXCEPTION 'Solo GERENTE o ADMIN puede verificar pagos.';
    END IF;
    SELECT * INTO v_pago FROM pagos WHERE id = p_pago_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'El pago % no existe.', p_pago_id;
    END IF;
    IF v_pago.metodo = 'EFECTIVO' THEN
        RAISE EXCEPTION 'Los pagos en efectivo no requieren verificación.';
    END IF;
    IF v_pago.estado_verificacion <> 'PENDIENTE' THEN
        RAISE EXCEPTION 'El pago no está pendiente de verificación.';
    END IF;
    v_estado := UPPER(BTRIM(COALESCE(p_estado, '')));
    IF v_estado NOT IN ('VERIFICADO','OBSERVADO') THEN
        RAISE EXCEPTION 'El estado de verificación debe ser VERIFICADO u OBSERVADO.';
    END IF;
    IF v_estado = 'OBSERVADO' AND NULLIF(BTRIM(COALESCE(p_observacion, '')), '') IS NULL THEN
        RAISE EXCEPTION 'La observación es obligatoria cuando el pago queda observado.';
    END IF;
    UPDATE pagos SET
        estado_verificacion = v_estado,
        verificado_por = p_usuario_id,
        verificado_en = CURRENT_TIMESTAMP,
        observacion_verificacion = NULLIF(BTRIM(p_observacion), '')
     WHERE id = p_pago_id;
END;
$function$;

ALTER TABLE pedidos
    DROP CONSTRAINT pedidos_credito_autorizado_check;

ALTER TABLE pedidos
    ADD CONSTRAINT pedidos_credito_autorizado_check
    CHECK (
        (condicion_pago = 'CONTADO'
            AND credito_autorizado_por IS NULL
            AND credito_autorizado_en IS NULL)
        OR
        (condicion_pago = 'CREDITO'
            AND credito_autorizado_por = vendedor_id
            AND credito_autorizado_en IS NOT NULL)
    );

DROP TABLE pedido_condicion_historial;

DELETE FROM schema_migraciones
 WHERE version = '009';
