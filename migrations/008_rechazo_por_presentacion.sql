BEGIN;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM schema_migraciones WHERE version = '008'
    ) THEN
        RAISE EXCEPTION 'La migración 008 ya fue aplicada.';
    END IF;
END $$;

-- fn_recibir_devolucion recibe una devolución completa por su id y no admite
-- cantidades parciales; por eso la validación comercial se aplica al crearla.
CREATE OR REPLACE FUNCTION public.fn_registrar_entrega(
    p_entrega_id integer,
    p_repartidor_id integer,
    p_datos jsonb
)
RETURNS jsonb
LANGUAGE plpgsql
AS $function$
DECLARE
    v_entrega RECORD;
    v_rol VARCHAR(20);
    v_activo BOOLEAN;
    v_resultado VARCHAR(20);
    v_motivo_codigo VARCHAR(20);
    v_saldo_deuda NUMERIC(10, 2);
    v_cuentas_vencidas INTEGER;
    v_lineas_esperadas INTEGER;
    v_lineas_recibidas INTEGER;
    v_linea JSONB;
    v_pago JSONB;
    v_detalle RECORD;
    v_asignacion RECORD;
    v_entrega_detalle_id INTEGER;
    v_entregada INTEGER;
    v_rechazada INTEGER;
    v_falta INTEGER;
    v_toma INTEGER;
    v_motivo_rechazo VARCHAR(25);
    v_total_entregado NUMERIC(10, 2) := 0;
    v_total_pagado NUMERIC(10, 2) := 0;
    v_saldo NUMERIC(10, 2) := 0;
    v_subtotal NUMERIC(10, 2);
    v_cuenta_id INTEGER;
    v_fecha_lima DATE;
    v_monto NUMERIC(10, 2);
    v_metodo VARCHAR(15);
    v_comprobante VARCHAR(255);
    v_receptor_es_cliente BOOLEAN;
    v_receptor_relacion VARCHAR(15);
    v_min_equivalencia INTEGER;
    v_min_presentacion VARCHAR(80);
    v_equivalencia_linea INTEGER;
    v_presentacion_linea VARCHAR(80);
    v_producto_nombre VARCHAR(255);
BEGIN
    IF p_datos IS NULL OR jsonb_typeof(p_datos) <> 'object' THEN
        RAISE EXCEPTION 'Los datos de la entrega deben ser un objeto JSON.';
    END IF;

    SELECT e.*, p.cliente_id, p.vendedor_id, p.condicion_pago, p.estado AS pedido_estado
      INTO v_entrega
      FROM entregas e
      JOIN pedidos p ON p.id = e.pedido_id
     WHERE e.id = p_entrega_id
     FOR UPDATE OF e, p;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'La entrega % no existe.', p_entrega_id;
    END IF;
    IF v_entrega.repartidor_id <> p_repartidor_id THEN
        RAISE EXCEPTION 'La entrega no pertenece al repartidor indicado.';
    END IF;
    IF v_entrega.estado <> 'PENDIENTE' THEN
        RAISE EXCEPTION 'La entrega ya fue registrada o no está pendiente.';
    END IF;
    IF v_entrega.pedido_estado <> 'EN_REPARTO' THEN
        RAISE EXCEPTION 'El pedido de la entrega debe estar EN_REPARTO. Estado actual: %.', v_entrega.pedido_estado;
    END IF;

    SELECT rol, activo INTO v_rol, v_activo FROM usuarios WHERE id = p_repartidor_id;
    IF v_rol IS DISTINCT FROM 'REPARTIDOR' OR v_activo IS NOT TRUE THEN
        RAISE EXCEPTION 'El repartidor no está activo.';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM repartidor_vendedores rv
         WHERE rv.repartidor_id = p_repartidor_id
           AND rv.vendedor_id = v_entrega.vendedor_id
           AND rv.activo = TRUE
    ) THEN
        RAISE EXCEPTION 'El repartidor ya no está asignado al vendedor de este pedido.';
    END IF;

    v_resultado := UPPER(BTRIM(COALESCE(p_datos->>'resultado', '')));
    IF v_resultado NOT IN ('ENTREGADO', 'NO_ENTREGADO') THEN
        RAISE EXCEPTION 'El resultado de la entrega debe ser ENTREGADO o NO_ENTREGADO.';
    END IF;

    -- Los eventos no entregados deben poder reportarse aunque el cliente tenga deuda.
    IF v_resultado = 'NO_ENTREGADO' THEN
        v_motivo_codigo := UPPER(BTRIM(COALESCE(p_datos->>'motivo_codigo', '')));
        IF v_motivo_codigo NOT IN ('RECHAZO_TOTAL','TIENDA_CERRADA','CLIENTE_AUSENTE','OTRO') THEN
            RAISE EXCEPTION 'El motivo de no entrega no es válido.';
        END IF;
        IF v_motivo_codigo IN ('TIENDA_CERRADA','CLIENTE_AUSENTE')
           AND NULLIF(BTRIM(COALESCE(p_datos->>'foto_url', '')), '') IS NULL THEN
            RAISE EXCEPTION 'La foto de evidencia es obligatoria para tienda cerrada o cliente ausente.';
        END IF;
        IF jsonb_array_length(COALESCE(p_datos->'pagos', '[]'::jsonb)) > 0 THEN
            RAISE EXCEPTION 'Una entrega no entregada no puede registrar pagos.';
        END IF;

        IF v_motivo_codigo = 'RECHAZO_TOTAL' THEN
            v_motivo_rechazo := UPPER(BTRIM(COALESCE(p_datos->>'motivo_rechazo', 'RECHAZO_CLIENTE')));
            IF COALESCE(v_motivo_rechazo, '') NOT IN ('RECHAZO_CLIENTE','PRODUCTO_EQUIVOCADO','DANADO','OTRO') THEN
                RAISE EXCEPTION 'El motivo de rechazo total no es válido.';
            END IF;
            FOR v_detalle IN
                SELECT id, producto_id, cantidad_base
                  FROM detalle_pedidos
                 WHERE pedido_id = v_entrega.pedido_id
                 ORDER BY id
            LOOP
                INSERT INTO entrega_detalles (
                    entrega_id, detalle_pedido_id, cantidad_pedida_base,
                    cantidad_entregada_base, cantidad_rechazada_base,
                    motivo_rechazo, observacion, subtotal_entregado
                ) VALUES (
                    p_entrega_id, v_detalle.id, v_detalle.cantidad_base, 0,
                    v_detalle.cantidad_base, v_motivo_rechazo,
                    NULLIF(BTRIM(COALESCE(p_datos->>'observacion_rechazo', '')), ''), 0
                ) RETURNING id INTO v_entrega_detalle_id;

                v_falta := v_detalle.cantidad_base;
                FOR v_asignacion IN
                    SELECT lote_id, cantidad_base
                      FROM detalle_pedido_lotes
                     WHERE detalle_pedido_id = v_detalle.id
                     ORDER BY id
                LOOP
                    EXIT WHEN v_falta = 0;
                    v_toma := LEAST(v_falta, v_asignacion.cantidad_base);
                    INSERT INTO devoluciones_almacen (
                        entrega_detalle_id, producto_id, lote_id, cantidad_base, estado
                    ) VALUES (
                        v_entrega_detalle_id, v_detalle.producto_id,
                        v_asignacion.lote_id, v_toma, 'POR_RECIBIR'
                    );
                    v_falta := v_falta - v_toma;
                END LOOP;
                IF v_falta > 0 THEN
                    RAISE EXCEPTION 'No se pudo relacionar la devolución total con los lotes originales del detalle %.', v_detalle.id;
                END IF;
            END LOOP;

            UPDATE entregas SET
                estado = 'NO_ENTREGADO',
                motivo_codigo = 'RECHAZO_TOTAL',
                motivo_no_entrega = NULLIF(BTRIM(COALESCE(p_datos->>'motivo_no_entrega', '')), ''),
                foto_url = NULLIF(BTRIM(COALESCE(p_datos->>'foto_url', '')), ''),
                latitud = NULLIF(p_datos->>'latitud', '')::DOUBLE PRECISION,
                longitud = NULLIF(p_datos->>'longitud', '')::DOUBLE PRECISION,
                saldo_al_firmar = 0
            WHERE id = p_entrega_id;
            UPDATE pedidos SET estado = 'RECHAZADO' WHERE id = v_entrega.pedido_id;
            RETURN jsonb_build_object(
                'resultado','RECHAZADO','entrega_id',p_entrega_id,
                'pedido_id',v_entrega.pedido_id,'total_entregado',0,
                'pagado',0,'saldo',0,'cuenta_id',NULL
            );
        END IF;

        IF jsonb_array_length(COALESCE(p_datos->'lineas', '[]'::jsonb)) > 0 THEN
            RAISE EXCEPTION 'Tienda cerrada, cliente ausente u otro no deben registrar líneas entregadas o rechazadas.';
        END IF;

        UPDATE entregas SET
            estado = 'NO_ENTREGADO',
            motivo_codigo = v_motivo_codigo,
            motivo_no_entrega = NULLIF(BTRIM(COALESCE(p_datos->>'motivo_no_entrega', '')), ''),
            foto_url = NULLIF(BTRIM(COALESCE(p_datos->>'foto_url', '')), ''),
            latitud = NULLIF(p_datos->>'latitud', '')::DOUBLE PRECISION,
            longitud = NULLIF(p_datos->>'longitud', '')::DOUBLE PRECISION,
            saldo_al_firmar = 0
        WHERE id = p_entrega_id;
        UPDATE pedidos SET estado = 'CONFIRMADO' WHERE id = v_entrega.pedido_id;
        RETURN jsonb_build_object(
            'resultado','NO_ENTREGADO','entrega_id',p_entrega_id,
            'pedido_id',v_entrega.pedido_id,'total_entregado',0,
            'pagado',0,'saldo',0,'cuenta_id',NULL
        );
    END IF;

    -- Solo se bloquea por deuda cuando efectivamente se intenta entregar.
    SELECT COALESCE(SUM(saldo), 0),
           COUNT(*) FILTER (
               WHERE fecha_vencimiento < (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date
           )
      INTO v_saldo_deuda, v_cuentas_vencidas
      FROM cuentas_por_cobrar
     WHERE cliente_id = v_entrega.cliente_id
       AND pedido_id <> v_entrega.pedido_id
       AND estado = 'PENDIENTE'
       AND saldo > 0;
    IF v_saldo_deuda > 0 THEN
        RAISE EXCEPTION 'Cliente bloqueado por deuda: saldo pendiente S/ %; cuentas vencidas: %.',
            TO_CHAR(v_saldo_deuda, 'FM999999990.00'), v_cuentas_vencidas;
    END IF;

    IF COALESCE(p_datos->>'receptor_es_cliente', '') NOT IN ('true','false') THEN
        RAISE EXCEPTION 'Debe indicar si quien recibe es el cliente.';
    END IF;
    v_receptor_es_cliente := (p_datos->>'receptor_es_cliente')::BOOLEAN;
    v_receptor_relacion := NULLIF(UPPER(BTRIM(COALESCE(p_datos->>'receptor_relacion', ''))), '');
    IF v_receptor_es_cliente = FALSE THEN
        IF NULLIF(BTRIM(COALESCE(p_datos->>'receptor_nombre', '')), '') IS NULL
           OR NULLIF(BTRIM(COALESCE(p_datos->>'receptor_dni', '')), '') IS NULL
           OR COALESCE(v_receptor_relacion, '') NOT IN ('ESPOSO/A','HIJO/A','FAMILIAR','VECINO/A','EMPLEADO','OTRO') THEN
            RAISE EXCEPTION 'Para un receptor distinto del cliente son obligatorios nombre, DNI y relación válida.';
        END IF;
    ELSIF NULLIF(BTRIM(COALESCE(p_datos->>'receptor_nombre', '')), '') IS NOT NULL
       OR NULLIF(BTRIM(COALESCE(p_datos->>'receptor_dni', '')), '') IS NOT NULL
       OR v_receptor_relacion IS NOT NULL THEN
        RAISE EXCEPTION 'No registre datos de tercero cuando quien recibe es el cliente.';
    END IF;

    SELECT COUNT(*) INTO v_lineas_esperadas
      FROM detalle_pedidos WHERE pedido_id = v_entrega.pedido_id;
    SELECT COUNT(*) INTO v_lineas_recibidas
      FROM jsonb_to_recordset(COALESCE(p_datos->'lineas', '[]'::jsonb)) AS x(
          detalle_pedido_id INTEGER, cantidad_entregada_base INTEGER,
          cantidad_rechazada_base INTEGER, motivo_rechazo VARCHAR(25), observacion TEXT
      );
    IF v_lineas_recibidas <> v_lineas_esperadas THEN
        RAISE EXCEPTION 'La entrega debe incluir exactamente las % líneas del pedido.', v_lineas_esperadas;
    END IF;
    IF EXISTS (
        SELECT 1
          FROM jsonb_to_recordset(COALESCE(p_datos->'lineas', '[]'::jsonb)) AS x(
              detalle_pedido_id INTEGER, cantidad_entregada_base INTEGER,
              cantidad_rechazada_base INTEGER, motivo_rechazo VARCHAR(25), observacion TEXT
          )
         GROUP BY detalle_pedido_id HAVING COUNT(*) > 1
    ) THEN
        RAISE EXCEPTION 'Una línea del pedido no puede registrarse más de una vez.';
    END IF;

    FOR v_linea IN SELECT value FROM jsonb_array_elements(COALESCE(p_datos->'lineas', '[]'::jsonb))
    LOOP
        SELECT * INTO v_detalle
          FROM detalle_pedidos
         WHERE id = (v_linea->>'detalle_pedido_id')::INTEGER
           AND pedido_id = v_entrega.pedido_id
         FOR UPDATE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Una línea indicada no pertenece al pedido de esta entrega.';
        END IF;
        v_entregada := COALESCE((v_linea->>'cantidad_entregada_base')::INTEGER, 0);
        v_rechazada := COALESCE((v_linea->>'cantidad_rechazada_base')::INTEGER, 0);
        IF v_entregada < 0 OR v_rechazada < 0 THEN
            RAISE EXCEPTION 'Las cantidades entregada y rechazada no pueden ser negativas.';
        END IF;
        IF v_entregada + v_rechazada <> v_detalle.cantidad_base THEN
            RAISE EXCEPTION 'Las cantidades entregada y rechazada no cuadran para el detalle %.', v_detalle.id;
        END IF;

        IF v_rechazada > 0 THEN
            -- El mínimo comercial combina presentaciones vendibles activas y
            -- la presentación propia de la línea para cubrir bonificaciones.
            SELECT pp.equivalencia, pr.nombre
              INTO v_min_equivalencia, v_min_presentacion
              FROM producto_presentaciones pp
              JOIN presentaciones pr ON pr.id = pp.presentacion_id
             WHERE pp.producto_id = v_detalle.producto_id
               AND pp.activo = TRUE
               AND pp.vendible = TRUE
               AND pr.activo = TRUE
             ORDER BY pp.equivalencia, pp.id
             LIMIT 1;

            SELECT p.nombre, pr.nombre,
                   v_detalle.cantidad_base / NULLIF(v_detalle.cantidad, 0)
              INTO v_producto_nombre, v_presentacion_linea, v_equivalencia_linea
              FROM productos p
              JOIN presentaciones pr ON pr.id = v_detalle.presentacion_id
             WHERE p.id = v_detalle.producto_id;

            IF v_equivalencia_linea IS NULL OR v_equivalencia_linea <= 0 THEN
                RAISE EXCEPTION 'No se pudo determinar la presentación de la línea para %.',
                    COALESCE(v_producto_nombre, v_detalle.producto_id::TEXT);
            END IF;

            IF v_min_equivalencia IS NULL
               OR v_equivalencia_linea < v_min_equivalencia THEN
                v_min_equivalencia := v_equivalencia_linea;
                v_min_presentacion := v_presentacion_linea;
            END IF;

            IF MOD(v_rechazada, v_min_equivalencia) <> 0 THEN
                RAISE EXCEPTION 'Solo se puede rechazar en múltiplos de % unidades (%) para %.',
                    v_min_equivalencia, v_min_presentacion, v_producto_nombre;
            END IF;
        END IF;

        v_motivo_rechazo := NULLIF(UPPER(BTRIM(COALESCE(v_linea->>'motivo_rechazo', ''))), '');
        IF v_rechazada > 0 AND COALESCE(v_motivo_rechazo, '') NOT IN ('RECHAZO_CLIENTE','PRODUCTO_EQUIVOCADO','DANADO','OTRO') THEN
            RAISE EXCEPTION 'La línea % tiene rechazo y requiere un motivo válido.', v_detalle.id;
        END IF;
        IF v_rechazada = 0 AND v_motivo_rechazo IS NOT NULL THEN
            RAISE EXCEPTION 'La línea % no tiene cantidad rechazada y no debe indicar motivo.', v_detalle.id;
        END IF;
        v_subtotal := ROUND(v_detalle.subtotal * v_entregada / v_detalle.cantidad_base, 2);
        INSERT INTO entrega_detalles (
            entrega_id, detalle_pedido_id, cantidad_pedida_base,
            cantidad_entregada_base, cantidad_rechazada_base,
            motivo_rechazo, observacion, subtotal_entregado
        ) VALUES (
            p_entrega_id, v_detalle.id, v_detalle.cantidad_base,
            v_entregada, v_rechazada, v_motivo_rechazo,
            NULLIF(BTRIM(COALESCE(v_linea->>'observacion', '')), ''), v_subtotal
        ) RETURNING id INTO v_entrega_detalle_id;
        v_total_entregado := v_total_entregado + v_subtotal;

        IF v_rechazada > 0 THEN
            v_falta := v_rechazada;
            FOR v_asignacion IN
                SELECT lote_id, cantidad_base FROM detalle_pedido_lotes
                 WHERE detalle_pedido_id = v_detalle.id ORDER BY id
            LOOP
                EXIT WHEN v_falta = 0;
                v_toma := LEAST(v_falta, v_asignacion.cantidad_base);
                INSERT INTO devoluciones_almacen (
                    entrega_detalle_id, producto_id, lote_id, cantidad_base, estado
                ) VALUES (
                    v_entrega_detalle_id, v_detalle.producto_id,
                    v_asignacion.lote_id, v_toma, 'POR_RECIBIR'
                );
                v_falta := v_falta - v_toma;
            END LOOP;
            IF v_falta > 0 THEN
                RAISE EXCEPTION 'No se pudo relacionar la devolución con los lotes originales del detalle %.', v_detalle.id;
            END IF;
        END IF;
    END LOOP;

    IF v_total_entregado <= 0 THEN
        RAISE EXCEPTION 'Una entrega ENTREGADA debe tener cantidades entregadas. Si el cliente rechaza todo el pedido registre RECHAZO_TOTAL.';
    END IF;

    FOR v_pago IN SELECT value FROM jsonb_array_elements(COALESCE(p_datos->'pagos', '[]'::jsonb))
    LOOP
        v_monto := (v_pago->>'monto')::NUMERIC(10, 2);
        v_metodo := UPPER(BTRIM(COALESCE(v_pago->>'metodo', '')));
        v_comprobante := NULLIF(BTRIM(COALESCE(v_pago->>'comprobante_url', '')), '');
        IF v_monto IS NULL OR v_monto <= 0 THEN
            RAISE EXCEPTION 'Cada pago debe tener un monto mayor que cero.';
        END IF;
        IF v_metodo NOT IN ('EFECTIVO','YAPE','PLIN','TRANSFERENCIA','OTRO') THEN
            RAISE EXCEPTION 'El método de pago no es válido.';
        END IF;
        IF v_metodo <> 'EFECTIVO' AND v_comprobante IS NULL THEN
            RAISE EXCEPTION 'El comprobante es obligatorio para pagos que no son en efectivo.';
        END IF;
        v_total_pagado := v_total_pagado + v_monto;
        IF v_total_pagado > v_total_entregado THEN
            RAISE EXCEPTION 'La suma de pagos no puede superar el total entregado.';
        END IF;
        INSERT INTO pagos (
            cliente_id, pedido_id, entrega_id, monto, metodo, comprobante_url,
            contexto, registrado_por, estado_verificacion
        ) VALUES (
            v_entrega.cliente_id, v_entrega.pedido_id, p_entrega_id,
            v_monto, v_metodo, v_comprobante, 'ENTREGA', p_repartidor_id,
            CASE WHEN v_metodo = 'EFECTIVO' THEN 'NO_REQUIERE' ELSE 'PENDIENTE' END
        );
    END LOOP;

    v_saldo := v_total_entregado - v_total_pagado;
    IF v_entrega.condicion_pago = 'CONTADO' AND v_saldo <> 0 THEN
        RAISE EXCEPTION 'Un pedido CONTADO debe pagarse por completo al entregar. Falta cobrar S/ %.', TO_CHAR(v_saldo, 'FM999999990.00');
    END IF;
    IF v_saldo > 0 THEN
        IF v_entrega.condicion_pago <> 'CREDITO' THEN
            RAISE EXCEPTION 'Solo un pedido a crédito puede quedar con saldo pendiente.';
        END IF;
        IF NULLIF(BTRIM(COALESCE(p_datos->>'firma_url', '')), '') IS NULL
           OR NULLIF(BTRIM(COALESCE(p_datos->>'firma_hash', '')), '') IS NULL THEN
            RAISE EXCEPTION 'La firma del receptor es obligatoria cuando queda saldo pendiente.';
        END IF;
        v_fecha_lima := (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date;
        INSERT INTO cuentas_por_cobrar (
            cliente_id, vendedor_id, pedido_id, entrega_id,
            monto_original, saldo, fecha_emision, fecha_vencimiento, estado
        ) VALUES (
            v_entrega.cliente_id, v_entrega.vendedor_id, v_entrega.pedido_id,
            p_entrega_id, v_saldo, v_saldo, v_fecha_lima, v_fecha_lima + 7, 'PENDIENTE'
        ) RETURNING id INTO v_cuenta_id;
    END IF;

    UPDATE entregas SET
        estado = 'ENTREGADO', fecha_hora_entrega = CURRENT_TIMESTAMP,
        latitud = NULLIF(p_datos->>'latitud', '')::DOUBLE PRECISION,
        longitud = NULLIF(p_datos->>'longitud', '')::DOUBLE PRECISION,
        foto_url = NULLIF(BTRIM(COALESCE(p_datos->>'foto_url', '')), ''),
        receptor_es_cliente = v_receptor_es_cliente,
        receptor_nombre = NULLIF(BTRIM(COALESCE(p_datos->>'receptor_nombre', '')), ''),
        receptor_dni = NULLIF(BTRIM(COALESCE(p_datos->>'receptor_dni', '')), ''),
        receptor_relacion = v_receptor_relacion,
        firma_url = NULLIF(BTRIM(COALESCE(p_datos->>'firma_url', '')), ''),
        firma_hash = NULLIF(BTRIM(COALESCE(p_datos->>'firma_hash', '')), ''),
        firma_en = CASE WHEN v_saldo > 0 THEN CURRENT_TIMESTAMP ELSE NULL END,
        saldo_al_firmar = v_saldo
    WHERE id = p_entrega_id;
    UPDATE pedidos SET estado = 'ENTREGADO' WHERE id = v_entrega.pedido_id;

    RETURN jsonb_build_object(
        'resultado','ENTREGADO','entrega_id',p_entrega_id,
        'pedido_id',v_entrega.pedido_id,'total_entregado',v_total_entregado,
        'pagado',v_total_pagado,'saldo',v_saldo,'cuenta_id',v_cuenta_id
    );
END;
$function$;

INSERT INTO schema_migraciones (version, descripcion)
VALUES ('008', 'Rechazos y devoluciones en múltiplos de presentaciones vendibles');

COMMIT;

