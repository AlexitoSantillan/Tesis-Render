-- Migración 009: historial y cambio controlado de condición de pago.
--
-- Esta migración no abre ni cierra transacciones. Debe ejecutarse con
-- psql -v ON_ERROR_STOP=1 --single-transaction.
-- En las pruebas la fila de schema_migraciones también queda revertida por
-- el ROLLBACK externo.

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM schema_migraciones WHERE version = '009') THEN
        RAISE EXCEPTION 'La migración 009 ya fue aplicada.';
    END IF;
END $$;

CREATE TABLE pedido_condicion_historial (
    id SERIAL PRIMARY KEY,
    pedido_id INTEGER NOT NULL REFERENCES pedidos(id),
    condicion_anterior VARCHAR(10) NOT NULL
        CHECK (condicion_anterior IN ('CONTADO', 'CREDITO')),
    condicion_nueva VARCHAR(10) NOT NULL
        CHECK (condicion_nueva IN ('CONTADO', 'CREDITO')),
    cambiado_por INTEGER NOT NULL REFERENCES usuarios(id),
    cambiado_en TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    motivo TEXT
);

CREATE INDEX idx_pedido_condicion_historial_pedido
    ON pedido_condicion_historial (pedido_id, cambiado_en DESC);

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
            AND credito_autorizado_por IS NOT NULL
            AND credito_autorizado_en IS NOT NULL)
    );

CREATE OR REPLACE FUNCTION fn_cambiar_condicion_pago(
    p_pedido_id INTEGER,
    p_usuario_id INTEGER,
    p_condicion VARCHAR,
    p_motivo TEXT
)
RETURNS TABLE (id INTEGER, condicion_pago VARCHAR, estado VARCHAR)
LANGUAGE plpgsql
AS $function$
DECLARE
    v_pedido pedidos%ROWTYPE;
    v_rol VARCHAR(20);
    v_condicion VARCHAR(10);
    v_motivo TEXT;
BEGIN
    SELECT u.rol INTO v_rol
      FROM usuarios u
     WHERE u.id = p_usuario_id AND u.activo = TRUE;

    IF v_rol IS NULL THEN
        RAISE EXCEPTION 'El usuario que cambia la condición de pago no está activo.';
    END IF;

    SELECT * INTO v_pedido
      FROM pedidos
     WHERE pedidos.id = p_pedido_id
     FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'El pedido % no existe.', p_pedido_id;
    END IF;

    v_condicion := UPPER(BTRIM(COALESCE(p_condicion, '')));
    v_motivo := NULLIF(BTRIM(COALESCE(p_motivo, '')), '');

    IF v_condicion NOT IN ('CONTADO', 'CREDITO') THEN
        RAISE EXCEPTION 'La condición de pago debe ser CONTADO o CREDITO.';
    END IF;

    IF v_condicion = v_pedido.condicion_pago THEN
        RAISE EXCEPTION 'El pedido ya tiene esa condición de pago.';
    END IF;

    IF EXISTS (SELECT 1 FROM cuentas_por_cobrar WHERE pedido_id = v_pedido.id)
       OR EXISTS (SELECT 1 FROM pagos WHERE pedido_id = v_pedido.id) THEN
        RAISE EXCEPTION 'No se puede cambiar la condición de pago porque el pedido ya tiene pagos o cuenta por cobrar.';
    END IF;

    IF v_rol = 'VENDEDOR' THEN
        IF v_pedido.vendedor_id <> p_usuario_id THEN
            RAISE EXCEPTION 'Solo el vendedor dueño del pedido puede cambiar su condición de pago.';
        END IF;
        IF v_pedido.estado NOT IN ('PENDIENTE', 'CONFIRMADO') THEN
            RAISE EXCEPTION 'El vendedor solo puede cambiar la condición de pedidos PENDIENTE o CONFIRMADO.';
        END IF;
        IF NOT EXISTS (
            SELECT 1
              FROM asignaciones_clientes
             WHERE cliente_id = v_pedido.cliente_id
               AND vendedor_id = p_usuario_id
               AND activo = TRUE
        ) THEN
            RAISE EXCEPTION 'El cliente ya no está asignado activamente al vendedor del pedido.';
        END IF;
    ELSIF v_rol IN ('GERENTE', 'ADMIN') THEN
        IF v_pedido.estado NOT IN ('PENDIENTE', 'CONFIRMADO', 'EN_REPARTO') THEN
            RAISE EXCEPTION 'GERENTE o ADMIN solo puede cambiar la condición de pedidos PENDIENTE, CONFIRMADO o EN_REPARTO.';
        END IF;
        IF v_motivo IS NULL OR char_length(v_motivo) < 5 THEN
            RAISE EXCEPTION 'GERENTE o ADMIN debe indicar un motivo de al menos 5 caracteres para cambiar la condición de pago.';
        END IF;
        IF v_pedido.estado = 'EN_REPARTO' THEN
            IF NOT EXISTS (
                SELECT 1
                  FROM entregas AS e
                 WHERE e.pedido_id = v_pedido.id AND e.estado = 'PENDIENTE'
            ) THEN
                RAISE EXCEPTION 'El pedido EN_REPARTO debe tener una entrega PENDIENTE sin resultados.';
            END IF;
        END IF;
    ELSE
        RAISE EXCEPTION 'Solo el vendedor dueño del pedido, GERENTE o ADMIN puede cambiar la condición de pago.';
    END IF;

    UPDATE pedidos
       SET condicion_pago = v_condicion,
           credito_autorizado_por = CASE WHEN v_condicion = 'CREDITO' THEN p_usuario_id ELSE NULL END,
           credito_autorizado_en = CASE WHEN v_condicion = 'CREDITO' THEN CURRENT_TIMESTAMP ELSE NULL END
     WHERE pedidos.id = v_pedido.id;

    INSERT INTO pedido_condicion_historial (
        pedido_id, condicion_anterior, condicion_nueva, cambiado_por, motivo
    ) VALUES (
        v_pedido.id, v_pedido.condicion_pago, v_condicion, p_usuario_id, v_motivo
    );

    id := v_pedido.id;
    condicion_pago := v_condicion;
    estado := v_pedido.estado;
    RETURN NEXT;
END;
$function$;

CREATE OR REPLACE FUNCTION fn_verificar_pago(
    p_pago_id INTEGER,
    p_usuario_id INTEGER,
    p_estado VARCHAR,
    p_observacion TEXT
)
RETURNS void
LANGUAGE plpgsql
AS $function$
DECLARE
    v_rol VARCHAR(20);
    v_pago pagos%ROWTYPE;
    v_estado VARCHAR(15);
    v_cuenta cuentas_por_cobrar%ROWTYPE;
    v_pedido pedidos%ROWTYPE;
BEGIN
    SELECT rol INTO v_rol FROM usuarios WHERE id = p_usuario_id AND activo = TRUE;
    IF v_rol IS NULL OR v_rol NOT IN ('GERENTE','ADMIN') THEN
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

    IF v_estado = 'OBSERVADO' THEN
        IF v_pago.cuenta_id IS NOT NULL THEN
            SELECT * INTO v_cuenta
              FROM cuentas_por_cobrar
             WHERE id = v_pago.cuenta_id
             FOR UPDATE;
        ELSE
            SELECT * INTO v_cuenta
              FROM cuentas_por_cobrar
             WHERE pedido_id = v_pago.pedido_id
             FOR UPDATE;
        END IF;

        IF FOUND THEN
            IF v_cuenta.estado <> 'ANULADA' THEN
                IF v_pago.contexto = 'COBRANZA' THEN
                    UPDATE cuentas_por_cobrar
                       SET saldo = LEAST(monto_original, saldo + v_pago.monto),
                           estado = CASE WHEN estado = 'PAGADA' THEN 'PENDIENTE' ELSE estado END
                     WHERE id = v_cuenta.id;
                ELSE
                    UPDATE cuentas_por_cobrar
                       SET saldo = saldo + v_pago.monto,
                           monto_original = monto_original + v_pago.monto,
                           estado = CASE WHEN estado = 'PAGADA' THEN 'PENDIENTE' ELSE estado END
                     WHERE id = v_cuenta.id;
                END IF;
            END IF;
        ELSIF v_pago.contexto = 'ENTREGA' THEN
            SELECT * INTO v_pedido FROM pedidos WHERE id = v_pago.pedido_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'El pedido asociado al pago no existe.';
            END IF;
            INSERT INTO cuentas_por_cobrar (
                cliente_id, vendedor_id, pedido_id, entrega_id,
                monto_original, saldo, fecha_emision, fecha_vencimiento, estado
            )
            VALUES (
                v_pedido.cliente_id,
                v_pedido.vendedor_id,
                v_pago.pedido_id,
                v_pago.entrega_id,
                v_pago.monto,
                v_pago.monto,
                (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date,
                (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date + 7,
                'PENDIENTE'
            )
            ON CONFLICT (pedido_id) DO UPDATE
               SET saldo = CASE
                               WHEN cuentas_por_cobrar.estado = 'ANULADA'
                               THEN cuentas_por_cobrar.saldo
                               ELSE cuentas_por_cobrar.saldo + EXCLUDED.saldo
                           END,
                   monto_original = CASE
                                       WHEN cuentas_por_cobrar.estado = 'ANULADA'
                                       THEN cuentas_por_cobrar.monto_original
                                       ELSE cuentas_por_cobrar.monto_original + EXCLUDED.monto_original
                                   END,
                   estado = CASE
                               WHEN cuentas_por_cobrar.estado = 'ANULADA'
                               THEN cuentas_por_cobrar.estado
                               WHEN cuentas_por_cobrar.estado = 'PAGADA'
                               THEN 'PENDIENTE'
                               ELSE cuentas_por_cobrar.estado
                           END;
        END IF;
    END IF;

    UPDATE pagos SET
        estado_verificacion = v_estado,
        verificado_por = p_usuario_id,
        verificado_en = CURRENT_TIMESTAMP,
        observacion_verificacion = NULLIF(BTRIM(p_observacion), '')
     WHERE id = p_pago_id;
END;
$function$;

INSERT INTO schema_migraciones (version, descripcion)
VALUES ('009', 'Cambio controlado de condición de pago y verificación de cobros');
