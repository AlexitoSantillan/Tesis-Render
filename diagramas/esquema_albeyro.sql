--
-- PostgreSQL database dump
--

\restrict L4XFrQN9dyNXwp7YHBcooma1FazHhEzqrZCPmyIcACp2YTsiJxxZy823v2KQb0B

-- Dumped from database version 17.11
-- Dumped by pg_dump version 17.11

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: fn_anular_pago_proveedor(integer, text, integer); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fn_anular_pago_proveedor(p_pago_id integer, p_motivo text, p_usuario_id integer) RETURNS integer
    LANGUAGE plpgsql
    AS $$
DECLARE
    v_pago RECORD;
    v_cuenta RECORD;
    v_ahora TIMESTAMPTZ := clock_timestamp();
BEGIN
    IF p_motivo IS NULL OR btrim(p_motivo) = '' THEN
        RAISE EXCEPTION 'El motivo de anulación es obligatorio';
    END IF;

    SELECT cuenta_id INTO v_pago
      FROM pagos_proveedores
     WHERE id = p_pago_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'El pago del proveedor no existe';
    END IF;

    SELECT * INTO v_cuenta
      FROM cuentas_por_pagar
     WHERE id = v_pago.cuenta_id
     FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'La cuenta por pagar no existe';
    END IF;
    IF v_cuenta.estado = 'ANULADA' THEN
        RAISE EXCEPTION 'La cuenta por pagar está anulada';
    END IF;

    SELECT * INTO v_pago
      FROM pagos_proveedores
     WHERE id = p_pago_id
     FOR UPDATE;
    IF v_pago.estado <> 'REGISTRADO' THEN
        RAISE EXCEPTION 'El pago ya está anulado';
    END IF;

    UPDATE pagos_proveedores
       SET estado = 'ANULADO',
           anulado_por = p_usuario_id,
           anulado_en = v_ahora,
           motivo_anulacion = btrim(p_motivo)
     WHERE id = p_pago_id;

    UPDATE cuentas_por_pagar
       SET saldo = round(saldo + v_pago.monto, 2),
           estado = 'PENDIENTE',
           actualizado_en = v_ahora
     WHERE id = v_pago.cuenta_id;

    RETURN p_pago_id;
END;
$$;


--
-- Name: fn_cambiar_condicion_pago(integer, integer, character varying, text); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fn_cambiar_condicion_pago(p_pedido_id integer, p_usuario_id integer, p_condicion character varying, p_motivo text) RETURNS TABLE(id integer, condicion_pago character varying, estado character varying)
    LANGUAGE plpgsql
    AS $$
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
$$;


--
-- Name: fn_cancelar_pedido(integer, integer); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fn_cancelar_pedido(p_pedido_id integer, p_usuario_id integer) RETURNS void
    LANGUAGE plpgsql
    AS $$
DECLARE
    v_estado VARCHAR(20);
    x        RECORD;
    v_total  INTEGER;
BEGIN
    SELECT estado INTO v_estado FROM pedidos WHERE id = p_pedido_id FOR UPDATE;
    IF v_estado IS NULL THEN
        RAISE EXCEPTION 'Pedido % no existe.', p_pedido_id;
    END IF;
    IF v_estado IN ('EN_REPARTO','ENTREGADO','RECHAZADO') THEN
        RAISE EXCEPTION 'No se puede cancelar un pedido % (falta definir la regla de devolucion).', v_estado;
    END IF;
    IF v_estado = 'CANCELADO' THEN
        RAISE EXCEPTION 'El pedido ya esta cancelado.';
    END IF;

    IF v_estado = 'CONFIRMADO' THEN
        PERFORM 1 FROM productos
         WHERE id IN (SELECT producto_id FROM detalle_pedidos WHERE pedido_id = p_pedido_id)
         ORDER BY id FOR UPDATE;

        FOR x IN
            SELECT dpl.lote_id, dpl.cantidad_base, dp.producto_id
              FROM detalle_pedido_lotes dpl
              JOIN detalle_pedidos dp ON dp.id = dpl.detalle_pedido_id
             WHERE dp.pedido_id = p_pedido_id
             ORDER BY dp.producto_id, dpl.id
        LOOP
            UPDATE lotes SET cantidad_actual = cantidad_actual + x.cantidad_base
             WHERE id = x.lote_id;
            SELECT COALESCE(SUM(cantidad_actual), 0) INTO v_total
              FROM lotes WHERE producto_id = x.producto_id;
            INSERT INTO movimientos_stock (producto_id, lote_id, pedido_id, tipo,
                                           cantidad_base, stock_base_resultante, usuario_id)
            VALUES (x.producto_id, x.lote_id, p_pedido_id, 'DEVOLUCION', x.cantidad_base, v_total, p_usuario_id);
        END LOOP;
        DELETE FROM detalle_pedido_lotes
         WHERE detalle_pedido_id IN (SELECT id FROM detalle_pedidos WHERE pedido_id = p_pedido_id);
    END IF;

    UPDATE pedidos SET estado = 'CANCELADO' WHERE id = p_pedido_id;
END $$;


--
-- Name: fn_confirmar_pedido(integer, integer); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fn_confirmar_pedido(p_pedido_id integer, p_usuario_id integer) RETURNS void
    LANGUAGE plpgsql
    AS $$
DECLARE
    v_estado   VARCHAR(20);
    d          RECORD;
    l          RECORD;
    v_falta    INTEGER;
    v_toma     INTEGER;
    v_total    INTEGER;
BEGIN
    SELECT estado INTO v_estado FROM pedidos WHERE id = p_pedido_id FOR UPDATE;
    IF v_estado IS NULL THEN
        RAISE EXCEPTION 'Pedido % no existe.', p_pedido_id;
    END IF;
    IF v_estado <> 'PENDIENTE' THEN
        RAISE EXCEPTION 'Solo se confirman pedidos PENDIENTE (estado actual: %).', v_estado;
    END IF;

    -- Bloqueo de productos en orden fijo (evita deadlocks entre pedidos)
    PERFORM 1 FROM productos
     WHERE id IN (SELECT producto_id FROM detalle_pedidos WHERE pedido_id = p_pedido_id)
     ORDER BY id FOR UPDATE;

    FOR d IN
        SELECT id, producto_id, cantidad_base
          FROM detalle_pedidos
         WHERE pedido_id = p_pedido_id
         ORDER BY producto_id, id
    LOOP
        v_falta := d.cantidad_base;
        FOR l IN
            SELECT id, cantidad_actual
              FROM lotes
             WHERE producto_id = d.producto_id
               AND cantidad_actual > 0
               AND fecha_vencimiento >= CURRENT_DATE
             ORDER BY fecha_vencimiento, id
             FOR UPDATE
        LOOP
            EXIT WHEN v_falta = 0;
            v_toma := LEAST(l.cantidad_actual, v_falta);
            UPDATE lotes SET cantidad_actual = cantidad_actual - v_toma WHERE id = l.id;
            INSERT INTO detalle_pedido_lotes (detalle_pedido_id, lote_id, cantidad_base)
            VALUES (d.id, l.id, v_toma);

            SELECT COALESCE(SUM(cantidad_actual), 0) INTO v_total
              FROM lotes WHERE producto_id = d.producto_id;
            INSERT INTO movimientos_stock (producto_id, lote_id, pedido_id, tipo,
                                           cantidad_base, stock_base_resultante, usuario_id)
            VALUES (d.producto_id, l.id, p_pedido_id, 'SALIDA', -v_toma, v_total, p_usuario_id);

            v_falta := v_falta - v_toma;
        END LOOP;

        IF v_falta > 0 THEN
            RAISE EXCEPTION 'Stock insuficiente del producto % (faltan % unidades base).', d.producto_id, v_falta;
        END IF;
    END LOOP;

    UPDATE pedidos SET estado = 'CONFIRMADO', fecha_confirmacion = NOW() WHERE id = p_pedido_id;
END $$;


--
-- Name: fn_detalle_pedido_antes(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fn_detalle_pedido_antes() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    r producto_presentaciones%ROWTYPE;
BEGIN
    SELECT * INTO r
      FROM producto_presentaciones
     WHERE producto_id = NEW.producto_id
       AND presentacion_id = NEW.presentacion_id
       AND activo;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'El producto % no tiene activa la presentacion %.', NEW.producto_id, NEW.presentacion_id;
    END IF;
    IF NEW.es_bonificacion THEN
        IF NOT (r.solo_bonificacion OR r.vendible) THEN
            RAISE EXCEPTION 'Esa presentacion no se puede bonificar.';
        END IF;
    ELSIF NOT r.vendible THEN
        RAISE EXCEPTION 'Esa presentacion no esta disponible para venta.';
    END IF;
    NEW.equivalencia := r.equivalencia;
    RETURN NEW;
END $$;


--
-- Name: fn_ingreso_detalle_antes(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fn_ingreso_detalle_antes() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    SELECT equivalencia INTO NEW.equivalencia
      FROM producto_presentaciones
     WHERE producto_id = NEW.producto_id
       AND presentacion_id = NEW.presentacion_id
       AND activo;
    IF NEW.equivalencia IS NULL THEN
        RAISE EXCEPTION 'El producto % no tiene activa la presentacion %.', NEW.producto_id, NEW.presentacion_id;
    END IF;
    RETURN NEW;
END $$;


--
-- Name: fn_ingreso_detalle_despues(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fn_ingreso_detalle_despues() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    v_lote   INTEGER;
    v_total  INTEGER;
    v_user   INTEGER;
BEGIN
    PERFORM 1 FROM productos WHERE id = NEW.producto_id FOR UPDATE;

    INSERT INTO lotes (producto_id, ingreso_detalle_id, codigo_lote, fecha_vencimiento,
                       cantidad_inicial, cantidad_actual)
    VALUES (NEW.producto_id, NEW.id, NEW.codigo_lote, NEW.fecha_vencimiento,
            NEW.cantidad_base, NEW.cantidad_base)
    RETURNING id INTO v_lote;

    SELECT COALESCE(SUM(cantidad_actual), 0) INTO v_total
      FROM lotes WHERE producto_id = NEW.producto_id;
    SELECT usuario_id INTO v_user FROM ingresos_mercaderia WHERE id = NEW.ingreso_id;

    INSERT INTO movimientos_stock (producto_id, lote_id, tipo, cantidad_base,
                                   stock_base_resultante, usuario_id)
    VALUES (NEW.producto_id, v_lote, 'INGRESO', NEW.cantidad_base, v_total, v_user);
    RETURN NULL;
END $$;


--
-- Name: fn_iniciar_reparto(integer, integer); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fn_iniciar_reparto(p_pedido_id integer, p_repartidor_id integer) RETURNS integer
    LANGUAGE plpgsql
    AS $$
DECLARE
    v_pedido pedidos%ROWTYPE;
    v_rol VARCHAR(20);
    v_activo BOOLEAN;
    v_saldo NUMERIC(10, 2);
    v_vencidas INTEGER;
    v_entrega_id INTEGER;
BEGIN
    SELECT * INTO v_pedido
      FROM pedidos
     WHERE id = p_pedido_id
     FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'El pedido % no existe.', p_pedido_id;
    END IF;
    IF v_pedido.estado <> 'CONFIRMADO' THEN
        RAISE EXCEPTION 'Solo se puede iniciar reparto para pedidos CONFIRMADOS. Estado actual: %.', v_pedido.estado;
    END IF;

    SELECT rol, activo INTO v_rol, v_activo
      FROM usuarios WHERE id = p_repartidor_id;
    IF v_rol IS DISTINCT FROM 'REPARTIDOR' THEN
        RAISE EXCEPTION 'El usuario indicado no es un repartidor.';
    END IF;
    IF v_activo IS NOT TRUE THEN
        RAISE EXCEPTION 'El repartidor está inactivo.';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM repartidor_vendedores rv
         WHERE rv.repartidor_id = p_repartidor_id
           AND rv.vendedor_id = v_pedido.vendedor_id
           AND rv.activo = TRUE
    ) THEN
        RAISE EXCEPTION 'El repartidor no está asignado al vendedor de este pedido.';
    END IF;

    IF EXISTS (
        SELECT 1 FROM entregas
         WHERE pedido_id = p_pedido_id AND estado = 'PENDIENTE'
    ) THEN
        RAISE EXCEPTION 'El pedido ya tiene una entrega pendiente.';
    END IF;

    SELECT COALESCE(SUM(saldo), 0),
           COUNT(*) FILTER (
               WHERE fecha_vencimiento < (CURRENT_TIMESTAMP AT TIME ZONE 'America/Lima')::date
           )
      INTO v_saldo, v_vencidas
      FROM cuentas_por_cobrar
     WHERE cliente_id = v_pedido.cliente_id
       AND pedido_id <> p_pedido_id
       AND estado = 'PENDIENTE'
       AND saldo > 0;

    IF v_saldo > 0 THEN
        RAISE EXCEPTION 'Cliente bloqueado por deuda: saldo pendiente S/ %; cuentas vencidas: %.',
            TO_CHAR(v_saldo, 'FM999999990.00'), v_vencidas;
    END IF;

    INSERT INTO entregas (pedido_id, repartidor_id, estado, inicio_reparto_en)
    VALUES (p_pedido_id, p_repartidor_id, 'PENDIENTE', CURRENT_TIMESTAMP)
    RETURNING id INTO v_entrega_id;

    UPDATE pedidos SET estado = 'EN_REPARTO' WHERE id = p_pedido_id;
    RETURN v_entrega_id;
END;
$$;


--
-- Name: fn_recibir_compra(integer, integer, jsonb); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fn_recibir_compra(p_compra_id integer, p_usuario_id integer, p_lineas jsonb) RETURNS integer
    LANGUAGE plpgsql
    AS $$
DECLARE
    v_compra RECORD;
    v_detalle RECORD;
    v_item JSONB;
    v_fecha_recepcion DATE := (clock_timestamp() AT TIME ZONE 'America/Lima')::date;
    v_ingreso_id INTEGER;
    v_fecha_vencimiento DATE;
    v_codigo_lote VARCHAR(40);
    v_fecha_pago DATE;
    v_cantidad_detalles INTEGER;
    v_cantidad_items INTEGER;
    v_cantidad_ids INTEGER;
    v_producto_activo BOOLEAN;
    v_presentacion_activa BOOLEAN;
    v_ahora TIMESTAMPTZ := clock_timestamp();
BEGIN
    IF p_lineas IS NULL OR jsonb_typeof(p_lineas) <> 'array' THEN
        RAISE EXCEPTION 'Las líneas de recepción deben ser una lista JSON';
    END IF;

    SELECT c.*, p.razon_social AS proveedor_razon_social
      INTO v_compra
      FROM compras AS c
      INNER JOIN proveedores AS p ON p.id = c.proveedor_id
     WHERE c.id = p_compra_id
     FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'La compra no existe';
    END IF;
    IF v_compra.estado <> 'PENDIENTE_RECEPCION' THEN
        RAISE EXCEPTION 'La compra no está pendiente de recepción';
    END IF;

    SELECT COUNT(*) INTO v_cantidad_detalles
      FROM compra_detalles WHERE compra_id = p_compra_id;
    v_cantidad_items := jsonb_array_length(p_lineas);

    IF v_cantidad_items > 0 THEN
        SELECT COUNT(*), COUNT(DISTINCT (item->>'compra_detalle_id')::INTEGER)
          INTO v_cantidad_items, v_cantidad_ids
          FROM jsonb_array_elements(p_lineas) AS item;
        IF v_cantidad_items <> v_cantidad_ids THEN
            RAISE EXCEPTION 'La recepción contiene líneas repetidas';
        END IF;

        FOR v_item IN SELECT value FROM jsonb_array_elements(p_lineas)
        LOOP
            IF jsonb_typeof(v_item) <> 'object'
               OR NULLIF(v_item->>'compra_detalle_id', '') IS NULL THEN
                RAISE EXCEPTION 'Cada línea debe indicar compra_detalle_id';
            END IF;

            SELECT * INTO v_detalle
              FROM compra_detalles
             WHERE id = (v_item->>'compra_detalle_id')::INTEGER
               AND compra_id = p_compra_id
             FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'La línea de recepción no pertenece a la compra';
            END IF;

            v_fecha_vencimiento := COALESCE(
                NULLIF(v_item->>'fecha_vencimiento', '')::DATE,
                v_detalle.fecha_vencimiento
            );
            v_codigo_lote := COALESCE(
                NULLIF(btrim(v_item->>'codigo_lote'), ''),
                v_detalle.codigo_lote
            );
            IF v_fecha_vencimiento IS NULL THEN
                RAISE EXCEPTION 'La fecha de vencimiento es obligatoria para la línea %', v_detalle.id;
            END IF;
            IF v_fecha_vencimiento <= v_fecha_recepcion THEN
                RAISE EXCEPTION 'La fecha de vencimiento debe ser posterior a la fecha de recepción';
            END IF;
            IF v_codigo_lote IS NOT NULL AND char_length(v_codigo_lote) > 40 THEN
                RAISE EXCEPTION 'El código de lote no puede superar 40 caracteres';
            END IF;

            UPDATE compra_detalles
               SET fecha_vencimiento = v_fecha_vencimiento,
                   codigo_lote = v_codigo_lote
             WHERE id = v_detalle.id;
        END LOOP;
    END IF;

    FOR v_detalle IN
        SELECT * FROM compra_detalles
         WHERE compra_id = p_compra_id
         ORDER BY id
         FOR UPDATE
    LOOP
        SELECT p.activo, pp.activo
          INTO v_producto_activo, v_presentacion_activa
          FROM productos AS p
          INNER JOIN producto_presentaciones AS pp
                  ON pp.producto_id = p.id
                 AND pp.presentacion_id = v_detalle.presentacion_id
         WHERE p.id = v_detalle.producto_id;
        IF NOT FOUND OR NOT v_producto_activo THEN
            RAISE EXCEPTION 'El producto % no existe o está inactivo', v_detalle.producto_id;
        END IF;
        IF NOT v_presentacion_activa THEN
            RAISE EXCEPTION 'La presentación % está inactiva', v_detalle.presentacion_id;
        END IF;
        IF v_detalle.fecha_vencimiento IS NULL THEN
            RAISE EXCEPTION 'La fecha de vencimiento es obligatoria para la línea %', v_detalle.id;
        END IF;
        IF v_detalle.fecha_vencimiento <= v_fecha_recepcion THEN
            RAISE EXCEPTION 'La fecha de vencimiento debe ser posterior a la fecha de recepción';
        END IF;
    END LOOP;

    INSERT INTO ingresos_mercaderia (
        proveedor, documento_ref, fecha_ingreso, usuario_id, observaciones
    ) VALUES (
        v_compra.proveedor_razon_social,
        v_compra.serie || '-' || v_compra.numero,
        v_fecha_recepcion,
        p_usuario_id,
        v_compra.observaciones
    ) RETURNING id INTO v_ingreso_id;

    FOR v_detalle IN
        SELECT * FROM compra_detalles
         WHERE compra_id = p_compra_id
         ORDER BY id
    LOOP
        INSERT INTO ingreso_detalles (
            ingreso_id, producto_id, presentacion_id, cantidad,
            fecha_vencimiento, codigo_lote
        ) VALUES (
            v_ingreso_id, v_detalle.producto_id, v_detalle.presentacion_id,
            v_detalle.cantidad, v_detalle.fecha_vencimiento,
            v_detalle.codigo_lote
        );
    END LOOP;

    v_fecha_pago := CASE
        WHEN v_compra.condicion_pago = 'CREDITO'
        THEN v_fecha_recepcion + v_compra.plazo_credito_dias
        ELSE NULL
    END;

    UPDATE compras
       SET estado = 'RECIBIDA',
           fecha_vencimiento_pago = v_fecha_pago,
           ingreso_id = v_ingreso_id,
           actualizado_en = clock_timestamp(),
           recibida_por = p_usuario_id,
           recibida_en = clock_timestamp()
     WHERE id = p_compra_id;

    IF v_compra.condicion_pago = 'CREDITO' AND v_compra.total > 0 THEN
        INSERT INTO cuentas_por_pagar (
            compra_id, proveedor_id, monto_original, saldo,
            fecha_emision, fecha_vencimiento
        ) VALUES (
            p_compra_id, v_compra.proveedor_id, v_compra.total, v_compra.total,
            v_fecha_recepcion, v_fecha_pago
        ) ON CONFLICT (compra_id) DO NOTHING;
    END IF;

    RETURN v_ingreso_id;
END;
$$;


--
-- Name: fn_recibir_devolucion(integer, integer); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fn_recibir_devolucion(p_devolucion_id integer, p_usuario_id integer) RETURNS void
    LANGUAGE plpgsql
    AS $$
DECLARE
    v_devolucion devoluciones_almacen%ROWTYPE;
    v_rol VARCHAR(20);
    v_stock_resultante INTEGER;
    v_pedido_id INTEGER;
BEGIN
    SELECT rol INTO v_rol FROM usuarios WHERE id = p_usuario_id AND activo = TRUE;
    IF v_rol NOT IN ('GERENTE','ADMIN','SECRETARIA') THEN
        RAISE EXCEPTION 'Solo GERENTE, ADMIN o SECRETARIA puede recibir devoluciones en almacén.';
    END IF;
    SELECT * INTO v_devolucion FROM devoluciones_almacen
     WHERE id = p_devolucion_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'La devolución % no existe.', p_devolucion_id;
    END IF;
    IF v_devolucion.estado <> 'POR_RECIBIR' THEN
        RAISE EXCEPTION 'La devolución ya fue recibida.';
    END IF;
    PERFORM 1 FROM lotes
     WHERE id = v_devolucion.lote_id AND producto_id = v_devolucion.producto_id
     FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'El lote original de la devolución no corresponde al producto.';
    END IF;
    SELECT e.pedido_id INTO v_pedido_id
      FROM entrega_detalles ed JOIN entregas e ON e.id = ed.entrega_id
     WHERE ed.id = v_devolucion.entrega_detalle_id;
    UPDATE lotes SET cantidad_actual = cantidad_actual + v_devolucion.cantidad_base
     WHERE id = v_devolucion.lote_id;
    SELECT COALESCE(SUM(cantidad_actual), 0) INTO v_stock_resultante
      FROM lotes WHERE producto_id = v_devolucion.producto_id;
    INSERT INTO movimientos_stock (
        producto_id,lote_id,pedido_id,tipo,cantidad_base,
        stock_base_resultante,usuario_id,observaciones
    ) VALUES (
        v_devolucion.producto_id,v_devolucion.lote_id,v_pedido_id,'DEVOLUCION',
        v_devolucion.cantidad_base,v_stock_resultante,p_usuario_id,
        'Devolución recibida en almacén'
    );
    UPDATE devoluciones_almacen SET
        estado = 'RECIBIDA', recibido_por = p_usuario_id, recibido_en = CURRENT_TIMESTAMP
     WHERE id = p_devolucion_id;
END;
$$;


--
-- Name: fn_registrar_cobro(integer, integer, numeric, character varying, character varying); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fn_registrar_cobro(p_cuenta_id integer, p_usuario_id integer, p_monto numeric, p_metodo character varying, p_comprobante_url character varying) RETURNS integer
    LANGUAGE plpgsql
    AS $$
DECLARE
    v_cuenta cuentas_por_cobrar%ROWTYPE;
    v_rol VARCHAR(20);
    v_metodo VARCHAR(15);
    v_comprobante VARCHAR(255);
    v_pago_id INTEGER;
    v_nuevo_saldo NUMERIC(10,2);
BEGIN
    SELECT rol INTO v_rol FROM usuarios WHERE id = p_usuario_id AND activo = TRUE;
    IF v_rol IS NULL THEN
        RAISE EXCEPTION 'El usuario que registra el cobro no está activo.';
    END IF;
    SELECT * INTO v_cuenta FROM cuentas_por_cobrar WHERE id = p_cuenta_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'La cuenta por cobrar % no existe.', p_cuenta_id;
    END IF;
    IF v_cuenta.estado <> 'PENDIENTE' THEN
        RAISE EXCEPTION 'La cuenta por cobrar no está pendiente.';
    END IF;
    IF NOT ((v_rol = 'VENDEDOR' AND v_cuenta.vendedor_id = p_usuario_id) OR v_rol IN ('GERENTE','ADMIN')) THEN
        RAISE EXCEPTION 'Solo el vendedor dueño de la cuenta, GERENTE o ADMIN puede registrar este cobro.';
    END IF;
    IF p_monto IS NULL OR p_monto <= 0 THEN
        RAISE EXCEPTION 'El monto del cobro debe ser mayor que cero.';
    END IF;
    IF p_monto > v_cuenta.saldo THEN
        RAISE EXCEPTION 'El cobro de S/ % supera el saldo pendiente de S/ %.',
            TO_CHAR(p_monto, 'FM999999990.00'), TO_CHAR(v_cuenta.saldo, 'FM999999990.00');
    END IF;
    v_metodo := UPPER(BTRIM(COALESCE(p_metodo, '')));
    v_comprobante := NULLIF(BTRIM(COALESCE(p_comprobante_url, '')), '');
    IF v_metodo NOT IN ('EFECTIVO','YAPE','PLIN','TRANSFERENCIA','OTRO') THEN
        RAISE EXCEPTION 'El método de cobro no es válido.';
    END IF;
    IF v_metodo <> 'EFECTIVO' AND v_comprobante IS NULL THEN
        RAISE EXCEPTION 'El comprobante es obligatorio para cobros que no son en efectivo.';
    END IF;
    INSERT INTO pagos (
        cliente_id,pedido_id,entrega_id,cuenta_id,monto,metodo,comprobante_url,
        contexto,registrado_por,estado_verificacion
    ) VALUES (
        v_cuenta.cliente_id,v_cuenta.pedido_id,v_cuenta.entrega_id,v_cuenta.id,
        p_monto,v_metodo,v_comprobante,'COBRANZA',p_usuario_id,
        CASE WHEN v_metodo = 'EFECTIVO' THEN 'NO_REQUIERE' ELSE 'PENDIENTE' END
    ) RETURNING id INTO v_pago_id;
    v_nuevo_saldo := v_cuenta.saldo - p_monto;
    UPDATE cuentas_por_cobrar SET
        saldo = v_nuevo_saldo,
        estado = CASE WHEN v_nuevo_saldo = 0 THEN 'PAGADA' ELSE 'PENDIENTE' END
     WHERE id = p_cuenta_id;
    RETURN v_pago_id;
END;
$$;


--
-- Name: fn_registrar_entrega(integer, integer, jsonb); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fn_registrar_entrega(p_entrega_id integer, p_repartidor_id integer, p_datos jsonb) RETURNS jsonb
    LANGUAGE plpgsql
    AS $$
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
$$;


--
-- Name: fn_registrar_pago_proveedor(integer, numeric, character varying, character varying, text, integer); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fn_registrar_pago_proveedor(p_cuenta_id integer, p_monto numeric, p_metodo_pago character varying, p_referencia_comprobante character varying, p_observaciones text, p_usuario_id integer) RETURNS integer
    LANGUAGE plpgsql
    AS $$
DECLARE
    v_cuenta RECORD;
    v_monto NUMERIC(12,2);
    v_metodo VARCHAR(20);
    v_pago_id INTEGER;
    v_nuevo_saldo NUMERIC(12,2);
    v_ahora TIMESTAMPTZ := clock_timestamp();
    v_hoy DATE := (clock_timestamp() AT TIME ZONE 'America/Lima')::date;
BEGIN
    IF p_monto IS NULL OR p_monto <= 0 OR p_monto <> round(p_monto, 2) THEN
        RAISE EXCEPTION 'El monto debe ser mayor que cero y tener máximo dos decimales';
    END IF;
    v_monto := round(p_monto, 2);
    v_metodo := upper(btrim(COALESCE(p_metodo_pago, '')));
    IF v_metodo NOT IN ('EFECTIVO','YAPE','PLIN','TRANSFERENCIA','OTRO') THEN
        RAISE EXCEPTION 'El método de pago no es válido';
    END IF;
    IF v_metodo <> 'EFECTIVO'
       AND (p_referencia_comprobante IS NULL OR btrim(p_referencia_comprobante) = '') THEN
        RAISE EXCEPTION 'La referencia o comprobante es obligatoria para este método';
    END IF;

    SELECT * INTO v_cuenta
      FROM cuentas_por_pagar
     WHERE id = p_cuenta_id
     FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'La cuenta por pagar no existe';
    END IF;
    IF v_cuenta.estado <> 'PENDIENTE' THEN
        RAISE EXCEPTION 'La cuenta por pagar no está pendiente';
    END IF;
    IF v_monto > v_cuenta.saldo THEN
        RAISE EXCEPTION 'El pago supera el saldo de la cuenta';
    END IF;

    INSERT INTO pagos_proveedores (
        cuenta_id, proveedor_id, monto, metodo_pago, referencia_comprobante,
        observaciones, fecha_pago, estado, registrado_por, creado_en
    ) VALUES (
        p_cuenta_id, v_cuenta.proveedor_id, v_monto, v_metodo,
        NULLIF(btrim(p_referencia_comprobante), ''), p_observaciones,
        v_hoy, 'REGISTRADO', p_usuario_id, v_ahora
    ) RETURNING id INTO v_pago_id;

    v_nuevo_saldo := round(v_cuenta.saldo - v_monto, 2);
    UPDATE cuentas_por_pagar
       SET saldo = v_nuevo_saldo,
           estado = CASE WHEN v_nuevo_saldo = 0 THEN 'PAGADA' ELSE 'PENDIENTE' END,
           actualizado_en = v_ahora
     WHERE id = p_cuenta_id;

    RETURN v_pago_id;
END;
$$;


--
-- Name: fn_validar_base_producto(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fn_validar_base_producto() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    v_producto INTEGER;
BEGIN
    IF TG_TABLE_NAME = 'productos' THEN
        v_producto := COALESCE(NEW.id, OLD.id);
    ELSE
        v_producto := COALESCE(OLD.producto_id, NEW.producto_id);
    END IF;

    IF EXISTS (SELECT 1 FROM productos WHERE id = v_producto)
       AND NOT EXISTS (
            SELECT 1
              FROM productos p
              JOIN producto_presentaciones pp
                ON pp.producto_id = p.id
               AND pp.presentacion_id = p.presentacion_base_id
               AND pp.equivalencia = 1
               AND pp.activo
             WHERE p.id = v_producto) THEN
        RAISE EXCEPTION 'El producto % debe tener su presentacion base activa con equivalencia 1.', v_producto;
    END IF;
    RETURN NULL;
END $$;


--
-- Name: fn_validar_roles_repartidor_vendedor(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fn_validar_roles_repartidor_vendedor() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    rol_repartidor VARCHAR(20);
    rol_vendedor VARCHAR(20);
    rol_asignador VARCHAR(20);
BEGIN
    SELECT rol
    INTO rol_repartidor
    FROM usuarios
    WHERE id = NEW.repartidor_id;

    IF rol_repartidor IS DISTINCT FROM 'REPARTIDOR' THEN
        RAISE EXCEPTION
            'El usuario % debe tener rol REPARTIDOR',
            NEW.repartidor_id;
    END IF;

    SELECT rol
    INTO rol_vendedor
    FROM usuarios
    WHERE id = NEW.vendedor_id;

    IF rol_vendedor IS DISTINCT FROM 'VENDEDOR' THEN
        RAISE EXCEPTION
            'El usuario % debe tener rol VENDEDOR',
            NEW.vendedor_id;
    END IF;

    SELECT rol
    INTO rol_asignador
    FROM usuarios
    WHERE id = NEW.asignado_por;

    IF rol_asignador NOT IN ('GERENTE', 'ADMIN') THEN
        RAISE EXCEPTION
            'El usuario que asigna debe tener rol GERENTE o ADMIN';
    END IF;

    RETURN NEW;
END;
$$;


--
-- Name: fn_verificar_pago(integer, integer, character varying, text); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fn_verificar_pago(p_pago_id integer, p_usuario_id integer, p_estado character varying, p_observacion text) RETURNS void
    LANGUAGE plpgsql
    AS $$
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
$$;


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: accesos_monitoreo; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.accesos_monitoreo (
    id integer NOT NULL,
    usuario_id integer NOT NULL,
    accion character varying(24) NOT NULL,
    ip character varying(64),
    creado_en timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT accesos_monitoreo_accion_check CHECK (((accion)::text = ANY ((ARRAY['DESBLOQUEO'::character varying, 'DESBLOQUEO_FALLIDO'::character varying, 'BLOQUEADO'::character varying, 'CLAVE_CREADA'::character varying, 'CLAVE_CAMBIADA'::character varying, 'VER_EN_VIVO'::character varying, 'VER_RECORRIDO'::character varying])::text[])))
);


--
-- Name: accesos_monitoreo_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.accesos_monitoreo_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: accesos_monitoreo_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.accesos_monitoreo_id_seq OWNED BY public.accesos_monitoreo.id;


--
-- Name: asignaciones_clientes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.asignaciones_clientes (
    id integer NOT NULL,
    cliente_id integer NOT NULL,
    vendedor_id integer NOT NULL,
    dia_visita character varying(10) NOT NULL,
    fecha_inicio date DEFAULT CURRENT_DATE NOT NULL,
    fecha_fin date,
    activo boolean DEFAULT true NOT NULL,
    ruta_id integer,
    CONSTRAINT asignaciones_clientes_dia_visita_check CHECK (((dia_visita)::text = ANY ((ARRAY['LUNES'::character varying, 'MARTES'::character varying, 'MIERCOLES'::character varying, 'JUEVES'::character varying, 'VIERNES'::character varying, 'SABADO'::character varying, 'DOMINGO'::character varying])::text[])))
);


--
-- Name: asignaciones_clientes_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.asignaciones_clientes_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: asignaciones_clientes_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.asignaciones_clientes_id_seq OWNED BY public.asignaciones_clientes.id;


--
-- Name: asistencia_ventanas; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.asistencia_ventanas (
    id integer NOT NULL,
    fecha date NOT NULL,
    abierta_en timestamp with time zone NOT NULL,
    cierra_en timestamp with time zone NOT NULL,
    cerrada_en timestamp with time zone,
    abierta_por integer NOT NULL,
    cerrada_por integer,
    CONSTRAINT asistencia_ventanas_cierra_check CHECK ((cierra_en = (abierta_en + '00:30:00'::interval))),
    CONSTRAINT asistencia_ventanas_cierre_check CHECK (((cerrada_en IS NULL) OR (cerrada_en >= abierta_en)))
);


--
-- Name: asistencia_ventanas_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.asistencia_ventanas_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: asistencia_ventanas_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.asistencia_ventanas_id_seq OWNED BY public.asistencia_ventanas.id;


--
-- Name: asistencia_verificaciones; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.asistencia_verificaciones (
    id integer NOT NULL,
    usuario_id integer NOT NULL,
    ventana_id integer,
    similitud numeric(8,6),
    resultado character varying(20) NOT NULL,
    creado_en timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT asistencia_verificaciones_resultado_check CHECK (((resultado)::text = ANY ((ARRAY['COINCIDE'::character varying, 'REPETIR'::character varying, 'RECHAZADO'::character varying, 'SIN_ROSTRO'::character varying, 'VARIOS_ROSTROS'::character varying, 'FUERA_DE_VENTANA'::character varying, 'ERROR'::character varying])::text[]))),
    CONSTRAINT asistencia_verificaciones_similitud_check CHECK (((similitud IS NULL) OR ((similitud >= ('-1'::integer)::numeric) AND (similitud <= (1)::numeric))))
);


--
-- Name: asistencia_verificaciones_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.asistencia_verificaciones_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: asistencia_verificaciones_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.asistencia_verificaciones_id_seq OWNED BY public.asistencia_verificaciones.id;


--
-- Name: asistencias; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.asistencias (
    id integer NOT NULL,
    usuario_id integer NOT NULL,
    tipo character varying(10) NOT NULL,
    fecha date DEFAULT CURRENT_DATE NOT NULL,
    hora time without time zone DEFAULT CURRENT_TIME NOT NULL,
    metodo character varying(10),
    ventana_id integer,
    registrado_en timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    motivo_manual text,
    CONSTRAINT asistencias_metodo_check CHECK (((metodo)::text = ANY ((ARRAY['FACIAL'::character varying, 'HUELLA'::character varying, 'MANUAL'::character varying])::text[]))),
    CONSTRAINT asistencias_tipo_check CHECK (((tipo)::text = ANY ((ARRAY['ENTRADA'::character varying, 'SALIDA'::character varying])::text[])))
);


--
-- Name: asistencias_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.asistencias_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: asistencias_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.asistencias_id_seq OWNED BY public.asistencias.id;


--
-- Name: clave_monitoreo; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.clave_monitoreo (
    id smallint NOT NULL,
    hash text NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    actualizada_en timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    actualizada_por integer,
    CONSTRAINT clave_monitoreo_id_check CHECK ((id = 1)),
    CONSTRAINT clave_monitoreo_version_check CHECK ((version > 0))
);


--
-- Name: clientes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.clientes (
    id integer NOT NULL,
    nombre_negocio character varying(150) NOT NULL,
    representante character varying(100),
    telefono character varying(20),
    direccion character varying(255),
    latitud double precision,
    longitud double precision,
    foto_url character varying(255),
    activo boolean DEFAULT true NOT NULL,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    ruta character varying(50),
    tipo_documento character varying DEFAULT 'SIN_DOCUMENTO'::character varying NOT NULL,
    numero_documento character varying,
    razon_social character varying,
    direccion_fiscal character varying,
    estado_sunat character varying,
    condicion_sunat character varying,
    documento_verificado boolean DEFAULT false NOT NULL,
    documento_verificado_en timestamp with time zone,
    CONSTRAINT clientes_documento_coherencia_check CHECK (((((tipo_documento)::text = 'SIN_DOCUMENTO'::text) AND (numero_documento IS NULL) AND (razon_social IS NULL) AND (direccion_fiscal IS NULL)) OR (((tipo_documento)::text = 'DNI'::text) AND (numero_documento IS NOT NULL) AND ((numero_documento)::text ~ '^[0-9]{8}$'::text)) OR (((tipo_documento)::text = 'RUC'::text) AND (numero_documento IS NOT NULL) AND ((numero_documento)::text ~ '^[0-9]{11}$'::text)))),
    CONSTRAINT clientes_tipo_documento_check CHECK (((tipo_documento)::text = ANY ((ARRAY['SIN_DOCUMENTO'::character varying, 'DNI'::character varying, 'RUC'::character varying])::text[])))
);


--
-- Name: clientes_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.clientes_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: clientes_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.clientes_id_seq OWNED BY public.clientes.id;


--
-- Name: compra_detalles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.compra_detalles (
    id integer NOT NULL,
    compra_id integer NOT NULL,
    producto_id integer NOT NULL,
    presentacion_id integer NOT NULL,
    cantidad integer NOT NULL,
    costo_unitario numeric(12,4) NOT NULL,
    subtotal_linea numeric(12,2) NOT NULL,
    fecha_vencimiento date,
    codigo_lote character varying(40),
    CONSTRAINT compra_detalles_cantidad_check CHECK ((cantidad > 0)),
    CONSTRAINT compra_detalles_costo_check CHECK ((costo_unitario >= (0)::numeric)),
    CONSTRAINT compra_detalles_lote_check CHECK (((codigo_lote IS NULL) OR (char_length(btrim((codigo_lote)::text)) <= 40))),
    CONSTRAINT compra_detalles_subtotal_check CHECK (((subtotal_linea >= (0)::numeric) AND (subtotal_linea = round(((cantidad)::numeric * costo_unitario), 2))))
);


--
-- Name: compra_detalles_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.compra_detalles_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: compra_detalles_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.compra_detalles_id_seq OWNED BY public.compra_detalles.id;


--
-- Name: compras; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.compras (
    id integer NOT NULL,
    proveedor_id integer NOT NULL,
    tipo_documento character varying(10) NOT NULL,
    serie character varying(20) NOT NULL,
    numero character varying(30) NOT NULL,
    fecha_documento date NOT NULL,
    condicion_pago character varying(10) DEFAULT 'CONTADO'::character varying NOT NULL,
    plazo_credito_dias integer DEFAULT 0 NOT NULL,
    subtotal numeric(12,2) DEFAULT 0 NOT NULL,
    igv_monto numeric(12,2) DEFAULT 0 NOT NULL,
    total numeric(12,2) DEFAULT 0 NOT NULL,
    estado character varying(24) DEFAULT 'PENDIENTE_RECEPCION'::character varying NOT NULL,
    fecha_vencimiento_pago date,
    ingreso_id integer,
    observaciones text,
    motivo_cancelacion text,
    creado_por integer,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    actualizado_en timestamp with time zone DEFAULT now() NOT NULL,
    recibida_por integer,
    recibida_en timestamp with time zone,
    cancelada_por integer,
    cancelada_en timestamp with time zone,
    CONSTRAINT compras_cancelacion_check CHECK ((((estado)::text = 'CANCELADA'::text) = ((motivo_cancelacion IS NOT NULL) AND (btrim(motivo_cancelacion) <> ''::text) AND (cancelada_por IS NOT NULL) AND (cancelada_en IS NOT NULL)))),
    CONSTRAINT compras_condicion_pago_check CHECK (((condicion_pago)::text = ANY ((ARRAY['CONTADO'::character varying, 'CREDITO'::character varying])::text[]))),
    CONSTRAINT compras_estado_check CHECK (((estado)::text = ANY ((ARRAY['PENDIENTE_RECEPCION'::character varying, 'RECIBIDA'::character varying, 'CANCELADA'::character varying])::text[]))),
    CONSTRAINT compras_importes_check CHECK (((subtotal >= (0)::numeric) AND (igv_monto >= (0)::numeric) AND (total >= (0)::numeric) AND (total = (subtotal + igv_monto)))),
    CONSTRAINT compras_numero_check CHECK (((char_length(btrim((numero)::text)) >= 1) AND (char_length(btrim((numero)::text)) <= 30))),
    CONSTRAINT compras_plazo_check CHECK (((plazo_credito_dias >= 0) AND (plazo_credito_dias <= 365))),
    CONSTRAINT compras_plazo_condicion_check CHECK (((((condicion_pago)::text = 'CONTADO'::text) AND (plazo_credito_dias = 0)) OR (((condicion_pago)::text = 'CREDITO'::text) AND (plazo_credito_dias > 0)))),
    CONSTRAINT compras_recepcion_check CHECK ((((estado)::text = 'RECIBIDA'::text) = ((ingreso_id IS NOT NULL) AND (recibida_por IS NOT NULL) AND (recibida_en IS NOT NULL)))),
    CONSTRAINT compras_serie_check CHECK (((char_length(btrim((serie)::text)) >= 1) AND (char_length(btrim((serie)::text)) <= 20))),
    CONSTRAINT compras_tipo_documento_check CHECK (((tipo_documento)::text = ANY ((ARRAY['FACTURA'::character varying, 'BOLETA'::character varying, 'GUIA'::character varying, 'OTRO'::character varying])::text[]))),
    CONSTRAINT compras_vencimiento_check CHECK (((((estado)::text = 'RECIBIDA'::text) AND ((condicion_pago)::text = 'CREDITO'::text)) = (fecha_vencimiento_pago IS NOT NULL)))
);


--
-- Name: compras_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.compras_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: compras_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.compras_id_seq OWNED BY public.compras.id;


--
-- Name: cuentas_por_cobrar; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.cuentas_por_cobrar (
    id integer NOT NULL,
    cliente_id integer NOT NULL,
    vendedor_id integer NOT NULL,
    pedido_id integer NOT NULL,
    entrega_id integer,
    monto_original numeric(10,2) NOT NULL,
    saldo numeric(10,2) NOT NULL,
    fecha_emision date DEFAULT CURRENT_DATE NOT NULL,
    fecha_vencimiento date NOT NULL,
    estado character varying(10) DEFAULT 'PENDIENTE'::character varying NOT NULL,
    CONSTRAINT cuentas_por_cobrar_estado_check CHECK (((estado)::text = ANY ((ARRAY['PENDIENTE'::character varying, 'PAGADA'::character varying, 'ANULADA'::character varying])::text[]))),
    CONSTRAINT cuentas_por_cobrar_estado_saldo_check CHECK (((((estado)::text = 'PENDIENTE'::text) AND (saldo > (0)::numeric)) OR (((estado)::text = 'PAGADA'::text) AND (saldo = (0)::numeric)) OR ((estado)::text = 'ANULADA'::text))),
    CONSTRAINT cuentas_por_cobrar_fechas_check CHECK ((fecha_vencimiento >= fecha_emision)),
    CONSTRAINT cuentas_por_cobrar_monto_original_check CHECK ((monto_original > (0)::numeric)),
    CONSTRAINT cuentas_por_cobrar_saldo_check CHECK (((saldo >= (0)::numeric) AND (saldo <= monto_original)))
);


--
-- Name: cuentas_por_cobrar_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.cuentas_por_cobrar_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: cuentas_por_cobrar_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.cuentas_por_cobrar_id_seq OWNED BY public.cuentas_por_cobrar.id;


--
-- Name: cuentas_por_pagar; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.cuentas_por_pagar (
    id integer NOT NULL,
    compra_id integer NOT NULL,
    proveedor_id integer NOT NULL,
    monto_original numeric(12,2) NOT NULL,
    saldo numeric(12,2) NOT NULL,
    fecha_emision date NOT NULL,
    fecha_vencimiento date NOT NULL,
    estado character varying(10) DEFAULT 'PENDIENTE'::character varying NOT NULL,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    actualizado_en timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT cuentas_por_pagar_estado_check CHECK (((estado)::text = ANY ((ARRAY['PENDIENTE'::character varying, 'PAGADA'::character varying, 'ANULADA'::character varying])::text[]))),
    CONSTRAINT cuentas_por_pagar_estado_saldo_check CHECK (((((estado)::text = 'PENDIENTE'::text) AND (saldo > (0)::numeric)) OR (((estado)::text = 'PAGADA'::text) AND (saldo = (0)::numeric)) OR ((estado)::text = 'ANULADA'::text))),
    CONSTRAINT cuentas_por_pagar_fechas_check CHECK ((fecha_vencimiento >= fecha_emision)),
    CONSTRAINT cuentas_por_pagar_monto_check CHECK ((monto_original > (0)::numeric)),
    CONSTRAINT cuentas_por_pagar_saldo_check CHECK (((saldo >= (0)::numeric) AND (saldo <= monto_original)))
);


--
-- Name: cuentas_por_pagar_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.cuentas_por_pagar_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: cuentas_por_pagar_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.cuentas_por_pagar_id_seq OWNED BY public.cuentas_por_pagar.id;


--
-- Name: detalle_pedido_lotes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.detalle_pedido_lotes (
    id integer NOT NULL,
    detalle_pedido_id integer NOT NULL,
    lote_id integer NOT NULL,
    cantidad_base integer NOT NULL,
    CONSTRAINT detalle_pedido_lotes_cantidad_base_check CHECK ((cantidad_base > 0))
);


--
-- Name: detalle_pedido_lotes_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.detalle_pedido_lotes_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: detalle_pedido_lotes_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.detalle_pedido_lotes_id_seq OWNED BY public.detalle_pedido_lotes.id;


--
-- Name: detalle_pedidos; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.detalle_pedidos (
    id integer NOT NULL,
    pedido_id integer NOT NULL,
    producto_id integer NOT NULL,
    cantidad integer NOT NULL,
    precio_unitario numeric(10,2) NOT NULL,
    subtotal numeric(10,2) NOT NULL,
    unidad character varying(10) DEFAULT 'UND'::character varying,
    presentacion_id integer NOT NULL,
    equivalencia integer NOT NULL,
    es_bonificacion boolean DEFAULT false NOT NULL,
    cantidad_base integer GENERATED ALWAYS AS ((cantidad * equivalencia)) STORED,
    CONSTRAINT ck_bonificacion_sin_precio CHECK (((NOT es_bonificacion) OR ((precio_unitario = (0)::numeric) AND (subtotal = (0)::numeric)))),
    CONSTRAINT detalle_pedidos_cantidad_check CHECK ((cantidad > 0)),
    CONSTRAINT detalle_pedidos_equivalencia_check CHECK ((equivalencia > 0)),
    CONSTRAINT detalle_pedidos_precio_unitario_check CHECK ((precio_unitario >= (0)::numeric)),
    CONSTRAINT detalle_pedidos_subtotal_check CHECK ((subtotal >= (0)::numeric))
);


--
-- Name: detalle_pedidos_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.detalle_pedidos_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: detalle_pedidos_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.detalle_pedidos_id_seq OWNED BY public.detalle_pedidos.id;


--
-- Name: devoluciones_almacen; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.devoluciones_almacen (
    id integer NOT NULL,
    entrega_detalle_id integer NOT NULL,
    producto_id integer NOT NULL,
    lote_id integer NOT NULL,
    cantidad_base integer NOT NULL,
    estado character varying(15) DEFAULT 'POR_RECIBIR'::character varying NOT NULL,
    recibido_por integer,
    recibido_en timestamp with time zone,
    CONSTRAINT devoluciones_almacen_cantidad_check CHECK ((cantidad_base > 0)),
    CONSTRAINT devoluciones_almacen_estado_check CHECK (((estado)::text = ANY ((ARRAY['POR_RECIBIR'::character varying, 'RECIBIDA'::character varying])::text[]))),
    CONSTRAINT devoluciones_almacen_recepcion_check CHECK (((((estado)::text = 'POR_RECIBIR'::text) AND (recibido_por IS NULL) AND (recibido_en IS NULL)) OR (((estado)::text = 'RECIBIDA'::text) AND (recibido_por IS NOT NULL) AND (recibido_en IS NOT NULL))))
);


--
-- Name: devoluciones_almacen_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.devoluciones_almacen_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: devoluciones_almacen_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.devoluciones_almacen_id_seq OWNED BY public.devoluciones_almacen.id;


--
-- Name: entrega_detalles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.entrega_detalles (
    id integer NOT NULL,
    entrega_id integer NOT NULL,
    detalle_pedido_id integer NOT NULL,
    cantidad_pedida_base integer NOT NULL,
    cantidad_entregada_base integer NOT NULL,
    cantidad_rechazada_base integer DEFAULT 0 NOT NULL,
    motivo_rechazo character varying(25),
    observacion text,
    subtotal_entregado numeric(10,2) NOT NULL,
    CONSTRAINT entrega_detalles_cantidad_pedida_check CHECK ((cantidad_pedida_base > 0)),
    CONSTRAINT entrega_detalles_cantidades_cuadran_check CHECK (((cantidad_entregada_base + cantidad_rechazada_base) = cantidad_pedida_base)),
    CONSTRAINT entrega_detalles_cantidades_no_negativas_check CHECK (((cantidad_entregada_base >= 0) AND (cantidad_rechazada_base >= 0))),
    CONSTRAINT entrega_detalles_motivo_rechazo_check CHECK ((((cantidad_rechazada_base = 0) AND (motivo_rechazo IS NULL)) OR ((cantidad_rechazada_base > 0) AND ((motivo_rechazo)::text = ANY ((ARRAY['RECHAZO_CLIENTE'::character varying, 'PRODUCTO_EQUIVOCADO'::character varying, 'DANADO'::character varying, 'OTRO'::character varying])::text[]))))),
    CONSTRAINT entrega_detalles_subtotal_entregado_check CHECK ((subtotal_entregado >= (0)::numeric))
);


--
-- Name: entrega_detalles_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.entrega_detalles_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: entrega_detalles_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.entrega_detalles_id_seq OWNED BY public.entrega_detalles.id;


--
-- Name: entregas; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.entregas (
    id integer NOT NULL,
    pedido_id integer NOT NULL,
    repartidor_id integer NOT NULL,
    estado character varying(15) DEFAULT 'PENDIENTE'::character varying NOT NULL,
    motivo_no_entrega character varying(255),
    fecha_hora_entrega timestamp with time zone,
    latitud double precision,
    longitud double precision,
    foto_url character varying(255),
    inicio_reparto_en timestamp with time zone,
    motivo_codigo character varying(20),
    receptor_es_cliente boolean,
    receptor_nombre character varying(100),
    receptor_dni character varying(20),
    receptor_relacion character varying(15),
    firma_url character varying(255),
    firma_hash character varying(128),
    firma_en timestamp with time zone,
    saldo_al_firmar numeric(10,2) DEFAULT 0 NOT NULL,
    CONSTRAINT entregas_entregado_check CHECK ((((estado)::text <> 'ENTREGADO'::text) OR ((fecha_hora_entrega IS NOT NULL) AND (receptor_es_cliente IS NOT NULL)))),
    CONSTRAINT entregas_estado_check CHECK (((estado)::text = ANY ((ARRAY['PENDIENTE'::character varying, 'ENTREGADO'::character varying, 'NO_ENTREGADO'::character varying, 'REPROGRAMADO'::character varying])::text[]))),
    CONSTRAINT entregas_firma_para_saldo_check CHECK (((saldo_al_firmar = (0)::numeric) OR ((firma_url IS NOT NULL) AND (btrim((firma_url)::text) <> ''::text) AND (firma_hash IS NOT NULL) AND (btrim((firma_hash)::text) <> ''::text) AND (firma_en IS NOT NULL)))),
    CONSTRAINT entregas_motivo_codigo_check CHECK (((motivo_codigo IS NULL) OR ((motivo_codigo)::text = ANY ((ARRAY['TIENDA_CERRADA'::character varying, 'CLIENTE_AUSENTE'::character varying, 'RECHAZO_TOTAL'::character varying, 'OTRO'::character varying])::text[])))),
    CONSTRAINT entregas_no_entregado_evidencia_check CHECK ((((estado)::text <> 'NO_ENTREGADO'::text) OR (motivo_codigo IS NOT NULL))),
    CONSTRAINT entregas_no_entregado_foto_check CHECK ((((estado)::text <> 'NO_ENTREGADO'::text) OR ((motivo_codigo)::text <> ALL ((ARRAY['TIENDA_CERRADA'::character varying, 'CLIENTE_AUSENTE'::character varying])::text[])) OR ((foto_url IS NOT NULL) AND (btrim((foto_url)::text) <> ''::text)))),
    CONSTRAINT entregas_receptor_check CHECK (((receptor_es_cliente IS NULL) OR ((receptor_es_cliente = true) AND (receptor_nombre IS NULL) AND (receptor_dni IS NULL) AND (receptor_relacion IS NULL)) OR ((receptor_es_cliente = false) AND (receptor_nombre IS NOT NULL) AND (btrim((receptor_nombre)::text) <> ''::text) AND (receptor_dni IS NOT NULL) AND (btrim((receptor_dni)::text) <> ''::text) AND ((receptor_relacion)::text = ANY ((ARRAY['ESPOSO/A'::character varying, 'HIJO/A'::character varying, 'FAMILIAR'::character varying, 'VECINO/A'::character varying, 'EMPLEADO'::character varying, 'OTRO'::character varying])::text[]))))),
    CONSTRAINT entregas_saldo_al_firmar_check CHECK ((saldo_al_firmar >= (0)::numeric))
);


--
-- Name: entregas_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.entregas_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: entregas_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.entregas_id_seq OWNED BY public.entregas.id;


--
-- Name: ingreso_detalles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ingreso_detalles (
    id integer NOT NULL,
    ingreso_id integer NOT NULL,
    producto_id integer NOT NULL,
    presentacion_id integer NOT NULL,
    cantidad integer NOT NULL,
    equivalencia integer NOT NULL,
    cantidad_base integer GENERATED ALWAYS AS ((cantidad * equivalencia)) STORED,
    fecha_vencimiento date NOT NULL,
    codigo_lote character varying(40),
    CONSTRAINT ingreso_detalles_cantidad_check CHECK ((cantidad > 0)),
    CONSTRAINT ingreso_detalles_equivalencia_check CHECK ((equivalencia > 0))
);


--
-- Name: ingreso_detalles_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.ingreso_detalles_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: ingreso_detalles_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.ingreso_detalles_id_seq OWNED BY public.ingreso_detalles.id;


--
-- Name: ingresos_mercaderia; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ingresos_mercaderia (
    id integer NOT NULL,
    proveedor character varying(150),
    documento_ref character varying(40),
    fecha_ingreso date DEFAULT CURRENT_DATE NOT NULL,
    usuario_id integer NOT NULL,
    observaciones text,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    proveedor_id integer
);


--
-- Name: ingresos_mercaderia_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.ingresos_mercaderia_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: ingresos_mercaderia_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.ingresos_mercaderia_id_seq OWNED BY public.ingresos_mercaderia.id;


--
-- Name: lotes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.lotes (
    id integer NOT NULL,
    producto_id integer NOT NULL,
    ingreso_detalle_id integer,
    codigo_lote character varying(40),
    fecha_vencimiento date NOT NULL,
    cantidad_inicial integer NOT NULL,
    cantidad_actual integer NOT NULL,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT lotes_cantidad_actual_check CHECK ((cantidad_actual >= 0)),
    CONSTRAINT lotes_cantidad_inicial_check CHECK ((cantidad_inicial > 0)),
    CONSTRAINT lotes_check CHECK ((cantidad_actual <= cantidad_inicial))
);


--
-- Name: lotes_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.lotes_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: lotes_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.lotes_id_seq OWNED BY public.lotes.id;


--
-- Name: monitoreo_intentos; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.monitoreo_intentos (
    usuario_id integer NOT NULL,
    fallos_consecutivos integer DEFAULT 0 NOT NULL,
    bloqueada_hasta timestamp with time zone,
    CONSTRAINT monitoreo_intentos_fallos_consecutivos_check CHECK ((fallos_consecutivos >= 0))
);


--
-- Name: movimientos_stock; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.movimientos_stock (
    id integer NOT NULL,
    producto_id integer NOT NULL,
    lote_id integer,
    pedido_id integer,
    tipo character varying(12) NOT NULL,
    cantidad_base integer NOT NULL,
    stock_base_resultante integer NOT NULL,
    usuario_id integer,
    observaciones text,
    registrado_en timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT movimientos_stock_cantidad_base_check CHECK ((cantidad_base <> 0)),
    CONSTRAINT movimientos_stock_stock_base_resultante_check CHECK ((stock_base_resultante >= 0)),
    CONSTRAINT movimientos_stock_tipo_check CHECK (((tipo)::text = ANY ((ARRAY['INGRESO'::character varying, 'SALIDA'::character varying, 'DEVOLUCION'::character varying, 'AJUSTE'::character varying])::text[])))
);


--
-- Name: movimientos_stock_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.movimientos_stock_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: movimientos_stock_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.movimientos_stock_id_seq OWNED BY public.movimientos_stock.id;


--
-- Name: pagos; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.pagos (
    id integer NOT NULL,
    cliente_id integer NOT NULL,
    pedido_id integer,
    entrega_id integer,
    cuenta_id integer,
    monto numeric(10,2) NOT NULL,
    metodo character varying(15) NOT NULL,
    comprobante_url character varying(255),
    contexto character varying(10) NOT NULL,
    registrado_por integer NOT NULL,
    registrado_en timestamp with time zone DEFAULT now() NOT NULL,
    estado_verificacion character varying(15) NOT NULL,
    verificado_por integer,
    verificado_en timestamp with time zone,
    observacion_verificacion text,
    CONSTRAINT pagos_comprobante_no_efectivo_check CHECK ((((metodo)::text = 'EFECTIVO'::text) OR ((comprobante_url IS NOT NULL) AND (btrim((comprobante_url)::text) <> ''::text)))),
    CONSTRAINT pagos_contexto_check CHECK (((contexto)::text = ANY ((ARRAY['ENTREGA'::character varying, 'COBRANZA'::character varying])::text[]))),
    CONSTRAINT pagos_contexto_referencias_check CHECK (((((contexto)::text = 'ENTREGA'::text) AND (entrega_id IS NOT NULL) AND (pedido_id IS NOT NULL)) OR (((contexto)::text = 'COBRANZA'::text) AND (cuenta_id IS NOT NULL)))),
    CONSTRAINT pagos_datos_verificacion_check CHECK (((((estado_verificacion)::text = ANY ((ARRAY['NO_REQUIERE'::character varying, 'PENDIENTE'::character varying])::text[])) AND (verificado_por IS NULL) AND (verificado_en IS NULL)) OR (((estado_verificacion)::text = ANY ((ARRAY['VERIFICADO'::character varying, 'OBSERVADO'::character varying])::text[])) AND (verificado_por IS NOT NULL) AND (verificado_en IS NOT NULL)))),
    CONSTRAINT pagos_estado_verificacion_check CHECK (((estado_verificacion)::text = ANY ((ARRAY['NO_REQUIERE'::character varying, 'PENDIENTE'::character varying, 'VERIFICADO'::character varying, 'OBSERVADO'::character varying])::text[]))),
    CONSTRAINT pagos_metodo_check CHECK (((metodo)::text = ANY ((ARRAY['EFECTIVO'::character varying, 'YAPE'::character varying, 'PLIN'::character varying, 'TRANSFERENCIA'::character varying, 'OTRO'::character varying])::text[]))),
    CONSTRAINT pagos_monto_check CHECK ((monto > (0)::numeric)),
    CONSTRAINT pagos_observacion_observado_check CHECK ((((estado_verificacion)::text <> 'OBSERVADO'::text) OR ((observacion_verificacion IS NOT NULL) AND (btrim(observacion_verificacion) <> ''::text)))),
    CONSTRAINT pagos_verificacion_metodo_check CHECK (((((metodo)::text = 'EFECTIVO'::text) AND ((estado_verificacion)::text = 'NO_REQUIERE'::text)) OR (((metodo)::text <> 'EFECTIVO'::text) AND ((estado_verificacion)::text = ANY ((ARRAY['PENDIENTE'::character varying, 'VERIFICADO'::character varying, 'OBSERVADO'::character varying])::text[])))))
);


--
-- Name: pagos_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.pagos_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: pagos_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.pagos_id_seq OWNED BY public.pagos.id;


--
-- Name: pagos_proveedores; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.pagos_proveedores (
    id integer NOT NULL,
    cuenta_id integer NOT NULL,
    proveedor_id integer NOT NULL,
    monto numeric(12,2) NOT NULL,
    metodo_pago character varying(20) NOT NULL,
    referencia_comprobante character varying(255),
    observaciones text,
    fecha_pago date NOT NULL,
    estado character varying(10) DEFAULT 'REGISTRADO'::character varying NOT NULL,
    registrado_por integer NOT NULL,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    anulado_por integer,
    anulado_en timestamp with time zone,
    motivo_anulacion text,
    CONSTRAINT pagos_proveedores_anulacion_check CHECK ((((estado)::text = 'ANULADO'::text) = ((motivo_anulacion IS NOT NULL) AND (btrim(motivo_anulacion) <> ''::text) AND (anulado_por IS NOT NULL) AND (anulado_en IS NOT NULL)))),
    CONSTRAINT pagos_proveedores_comprobante_check CHECK ((((metodo_pago)::text = 'EFECTIVO'::text) OR ((referencia_comprobante IS NOT NULL) AND (btrim((referencia_comprobante)::text) <> ''::text)))),
    CONSTRAINT pagos_proveedores_estado_check CHECK (((estado)::text = ANY ((ARRAY['REGISTRADO'::character varying, 'ANULADO'::character varying])::text[]))),
    CONSTRAINT pagos_proveedores_metodo_check CHECK (((metodo_pago)::text = ANY ((ARRAY['EFECTIVO'::character varying, 'YAPE'::character varying, 'PLIN'::character varying, 'TRANSFERENCIA'::character varying, 'OTRO'::character varying])::text[]))),
    CONSTRAINT pagos_proveedores_monto_check CHECK ((monto > (0)::numeric))
);


--
-- Name: pagos_proveedores_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.pagos_proveedores_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: pagos_proveedores_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.pagos_proveedores_id_seq OWNED BY public.pagos_proveedores.id;


--
-- Name: parametros_monitoreo; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.parametros_monitoreo (
    id smallint NOT NULL,
    radio_pedido_m numeric(8,2) NOT NULL,
    radio_permanencia_m numeric(8,2) NOT NULL,
    minutos_permanencia integer NOT NULL,
    precision_max_m numeric(8,2) NOT NULL,
    hora_inicio time without time zone NOT NULL,
    hora_fin time without time zone NOT NULL,
    dias_activos character varying[] NOT NULL,
    retencion_dias integer NOT NULL,
    gap_max_segundos integer NOT NULL,
    actualizado_por integer,
    actualizado_en timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT parametros_monitoreo_dias_check CHECK (((dias_activos <@ ARRAY['LUNES'::character varying, 'MARTES'::character varying, 'MIERCOLES'::character varying, 'JUEVES'::character varying, 'VIERNES'::character varying, 'SABADO'::character varying, 'DOMINGO'::character varying]) AND (cardinality(dias_activos) > 0))),
    CONSTRAINT parametros_monitoreo_gap_max_segundos_check CHECK ((gap_max_segundos > 0)),
    CONSTRAINT parametros_monitoreo_horario_check CHECK ((hora_inicio < hora_fin)),
    CONSTRAINT parametros_monitoreo_id_check CHECK ((id = 1)),
    CONSTRAINT parametros_monitoreo_minutos_permanencia_check CHECK ((minutos_permanencia > 0)),
    CONSTRAINT parametros_monitoreo_precision_max_m_check CHECK ((precision_max_m > (0)::numeric)),
    CONSTRAINT parametros_monitoreo_radio_pedido_m_check CHECK ((radio_pedido_m > (0)::numeric)),
    CONSTRAINT parametros_monitoreo_radio_permanencia_m_check CHECK ((radio_permanencia_m > (0)::numeric)),
    CONSTRAINT parametros_monitoreo_retencion_dias_check CHECK ((retencion_dias > 0))
);


--
-- Name: parametros_monitoreo_historial; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.parametros_monitoreo_historial (
    id integer NOT NULL,
    parametros_id smallint NOT NULL,
    configuracion jsonb NOT NULL,
    cambiado_por integer NOT NULL,
    cambiado_en timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: parametros_monitoreo_historial_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.parametros_monitoreo_historial_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: parametros_monitoreo_historial_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.parametros_monitoreo_historial_id_seq OWNED BY public.parametros_monitoreo_historial.id;


--
-- Name: pedido_condicion_historial; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.pedido_condicion_historial (
    id integer NOT NULL,
    pedido_id integer NOT NULL,
    condicion_anterior character varying(10) NOT NULL,
    condicion_nueva character varying(10) NOT NULL,
    cambiado_por integer NOT NULL,
    cambiado_en timestamp with time zone DEFAULT now() NOT NULL,
    motivo text,
    CONSTRAINT pedido_condicion_historial_condicion_anterior_check CHECK (((condicion_anterior)::text = ANY ((ARRAY['CONTADO'::character varying, 'CREDITO'::character varying])::text[]))),
    CONSTRAINT pedido_condicion_historial_condicion_nueva_check CHECK (((condicion_nueva)::text = ANY ((ARRAY['CONTADO'::character varying, 'CREDITO'::character varying])::text[])))
);


--
-- Name: pedido_condicion_historial_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.pedido_condicion_historial_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: pedido_condicion_historial_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.pedido_condicion_historial_id_seq OWNED BY public.pedido_condicion_historial.id;


--
-- Name: pedido_foto_usos; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.pedido_foto_usos (
    id integer NOT NULL,
    vendedor_id integer NOT NULL,
    fecha date NOT NULL,
    tokens_entrada integer DEFAULT 0 NOT NULL,
    tokens_salida integer DEFAULT 0 NOT NULL,
    modelo character varying(120) NOT NULL,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT pedido_foto_usos_tokens_entrada_check CHECK ((tokens_entrada >= 0)),
    CONSTRAINT pedido_foto_usos_tokens_salida_check CHECK ((tokens_salida >= 0))
);


--
-- Name: pedido_foto_usos_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.pedido_foto_usos_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: pedido_foto_usos_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.pedido_foto_usos_id_seq OWNED BY public.pedido_foto_usos.id;


--
-- Name: pedidos; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.pedidos (
    id integer NOT NULL,
    cliente_id integer NOT NULL,
    vendedor_id integer NOT NULL,
    estado character varying(20) DEFAULT 'PENDIENTE'::character varying NOT NULL,
    origen character varying(10) DEFAULT 'MANUAL'::character varying NOT NULL,
    total numeric(10,2) DEFAULT 0 NOT NULL,
    observaciones text,
    fecha_creacion timestamp with time zone DEFAULT now() NOT NULL,
    fecha_confirmacion timestamp with time zone,
    tipo_precio character varying(5) DEFAULT 'MENOR'::character varying NOT NULL,
    condicion_pago character varying(10) DEFAULT 'CONTADO'::character varying NOT NULL,
    credito_autorizado_por integer,
    credito_autorizado_en timestamp with time zone,
    CONSTRAINT pedidos_condicion_pago_check CHECK (((condicion_pago)::text = ANY ((ARRAY['CONTADO'::character varying, 'CREDITO'::character varying])::text[]))),
    CONSTRAINT pedidos_credito_autorizado_check CHECK (((((condicion_pago)::text = 'CONTADO'::text) AND (credito_autorizado_por IS NULL) AND (credito_autorizado_en IS NULL)) OR (((condicion_pago)::text = 'CREDITO'::text) AND (credito_autorizado_por IS NOT NULL) AND (credito_autorizado_en IS NOT NULL)))),
    CONSTRAINT pedidos_estado_check CHECK (((estado)::text = ANY ((ARRAY['PENDIENTE'::character varying, 'CONFIRMADO'::character varying, 'EN_REPARTO'::character varying, 'ENTREGADO'::character varying, 'CANCELADO'::character varying, 'RECHAZADO'::character varying])::text[]))),
    CONSTRAINT pedidos_origen_check CHECK (((origen)::text = ANY ((ARRAY['MANUAL'::character varying, 'OCR'::character varying])::text[]))),
    CONSTRAINT pedidos_tipo_precio_check CHECK (((tipo_precio)::text = ANY ((ARRAY['MENOR'::character varying, 'MAYOR'::character varying])::text[]))),
    CONSTRAINT pedidos_total_check CHECK ((total >= (0)::numeric))
);


--
-- Name: pedidos_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.pedidos_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: pedidos_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.pedidos_id_seq OWNED BY public.pedidos.id;


--
-- Name: presentaciones; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.presentaciones (
    id integer NOT NULL,
    codigo character varying(10) NOT NULL,
    nombre character varying(40) NOT NULL,
    codigo_sunat character varying(3),
    orden smallint DEFAULT 100 NOT NULL,
    activo boolean DEFAULT true NOT NULL,
    es_armada boolean DEFAULT false NOT NULL
);


--
-- Name: presentaciones_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.presentaciones_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: presentaciones_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.presentaciones_id_seq OWNED BY public.presentaciones.id;


--
-- Name: producto_precios; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.producto_precios (
    id integer NOT NULL,
    producto_id integer NOT NULL,
    unidad character varying(10) NOT NULL,
    precio numeric(10,2) NOT NULL,
    CONSTRAINT producto_precios_precio_check CHECK ((precio >= (0)::numeric)),
    CONSTRAINT producto_precios_unidad_check CHECK (((unidad)::text = ANY ((ARRAY['CJA'::character varying, 'UND'::character varying, 'PQT'::character varying, 'BLS'::character varying, 'GRL'::character varying])::text[])))
);


--
-- Name: producto_precios_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.producto_precios_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: producto_precios_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.producto_precios_id_seq OWNED BY public.producto_precios.id;


--
-- Name: producto_presentaciones; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.producto_presentaciones (
    id integer NOT NULL,
    producto_id integer NOT NULL,
    presentacion_id integer NOT NULL,
    equivalencia integer NOT NULL,
    precio numeric(10,2),
    vendible boolean DEFAULT true NOT NULL,
    solo_bonificacion boolean DEFAULT false NOT NULL,
    codigo_sunat character varying(3),
    activo boolean DEFAULT true NOT NULL,
    precio_mayor numeric(10,2),
    CONSTRAINT producto_presentaciones_check CHECK ((NOT (vendible AND solo_bonificacion))),
    CONSTRAINT producto_presentaciones_check1 CHECK (((NOT vendible) OR (precio IS NOT NULL))),
    CONSTRAINT producto_presentaciones_equivalencia_check CHECK ((equivalencia > 0)),
    CONSTRAINT producto_presentaciones_precio_check CHECK ((precio >= (0)::numeric)),
    CONSTRAINT producto_presentaciones_precio_mayor_check CHECK (((precio_mayor IS NULL) OR (precio_mayor > (0)::numeric)))
);


--
-- Name: producto_presentaciones_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.producto_presentaciones_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: producto_presentaciones_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.producto_presentaciones_id_seq OWNED BY public.producto_presentaciones.id;


--
-- Name: productos; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.productos (
    id integer NOT NULL,
    codigo character varying(20) NOT NULL,
    nombre character varying(150) NOT NULL,
    unidad_venta character varying(10) DEFAULT 'UND'::character varying NOT NULL,
    cantidad_por_caja numeric(10,2) DEFAULT 1 NOT NULL,
    stock_en_cajas numeric(10,2) DEFAULT 0 NOT NULL,
    stock_en_unidades numeric(10,2) DEFAULT 0 NOT NULL,
    activo boolean DEFAULT true NOT NULL,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    categoria character varying(60),
    presentacion_base_id integer NOT NULL,
    stock_minimo integer DEFAULT 0 NOT NULL,
    afectacion_igv character varying(2) DEFAULT '10'::character varying NOT NULL,
    codigo_sunat character varying(8),
    proveedor_id integer,
    CONSTRAINT productos_afectacion_igv_check CHECK (((afectacion_igv)::text = ANY ((ARRAY['10'::character varying, '20'::character varying, '30'::character varying])::text[]))),
    CONSTRAINT productos_cantidad_por_caja_check CHECK ((cantidad_por_caja > (0)::numeric)),
    CONSTRAINT productos_stock_en_cajas_check CHECK ((stock_en_cajas >= (0)::numeric)),
    CONSTRAINT productos_stock_en_unidades_check CHECK ((stock_en_unidades >= (0)::numeric)),
    CONSTRAINT productos_stock_minimo_check CHECK ((stock_minimo >= 0)),
    CONSTRAINT productos_unidad_venta_check CHECK (((unidad_venta)::text = ANY ((ARRAY['CJA'::character varying, 'UND'::character varying, 'PQT'::character varying, 'BLS'::character varying, 'GRL'::character varying])::text[])))
);


--
-- Name: productos_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.productos_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: productos_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.productos_id_seq OWNED BY public.productos.id;


--
-- Name: proveedores; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.proveedores (
    id integer NOT NULL,
    ruc character varying(11) NOT NULL,
    razon_social character varying(150) NOT NULL,
    nombre_comercial character varying(150),
    contacto_nombre character varying(100),
    telefono character varying(20),
    correo character varying(120),
    direccion character varying(200),
    plazo_credito_dias integer DEFAULT 0 NOT NULL,
    dias_entrega integer DEFAULT 6 NOT NULL,
    observaciones text,
    activo boolean DEFAULT true NOT NULL,
    creado_por integer,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    actualizado_en timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT proveedores_dias_entrega_check CHECK (((dias_entrega >= 0) AND (dias_entrega <= 90))),
    CONSTRAINT proveedores_plazo_credito_check CHECK (((plazo_credito_dias >= 0) AND (plazo_credito_dias <= 365))),
    CONSTRAINT proveedores_ruc_check CHECK (((ruc)::text ~ '^[0-9]{11}$'::text))
);


--
-- Name: proveedores_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.proveedores_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: proveedores_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.proveedores_id_seq OWNED BY public.proveedores.id;


--
-- Name: repartidor_vendedores; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.repartidor_vendedores (
    id integer NOT NULL,
    repartidor_id integer NOT NULL,
    vendedor_id integer NOT NULL,
    activo boolean DEFAULT true NOT NULL,
    asignado_por integer NOT NULL,
    asignado_en timestamp with time zone DEFAULT now() NOT NULL,
    desactivado_en timestamp with time zone,
    CONSTRAINT repartidor_vendedores_estado_fechas_check CHECK ((((activo = true) AND (desactivado_en IS NULL)) OR ((activo = false) AND (desactivado_en IS NOT NULL)))),
    CONSTRAINT repartidor_vendedores_ids_distintos_check CHECK ((repartidor_id <> vendedor_id))
);


--
-- Name: repartidor_vendedores_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.repartidor_vendedores_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: repartidor_vendedores_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.repartidor_vendedores_id_seq OWNED BY public.repartidor_vendedores.id;


--
-- Name: ruta_vendedores; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ruta_vendedores (
    id integer NOT NULL,
    ruta_id integer NOT NULL,
    vendedor_id integer NOT NULL,
    dia_visita character varying(10) NOT NULL,
    activo boolean DEFAULT true NOT NULL,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ruta_vendedores_dia_visita_check CHECK (((dia_visita)::text = ANY ((ARRAY['LUNES'::character varying, 'MARTES'::character varying, 'MIERCOLES'::character varying, 'JUEVES'::character varying, 'VIERNES'::character varying, 'SABADO'::character varying, 'DOMINGO'::character varying])::text[])))
);


--
-- Name: ruta_vendedores_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.ruta_vendedores_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: ruta_vendedores_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.ruta_vendedores_id_seq OWNED BY public.ruta_vendedores.id;


--
-- Name: rutas; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.rutas (
    id integer NOT NULL,
    zona_id integer NOT NULL,
    nombre character varying(120) NOT NULL,
    punto_desde character varying(200) NOT NULL,
    punto_hasta character varying(200) NOT NULL,
    activo boolean DEFAULT true NOT NULL,
    creado_por integer,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    actualizado_en timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: rutas_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.rutas_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: rutas_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.rutas_id_seq OWNED BY public.rutas.id;


--
-- Name: schema_migraciones; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.schema_migraciones (
    version character varying(50) NOT NULL,
    descripcion text,
    aplicada_en timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: ubicaciones_vendedor; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ubicaciones_vendedor (
    id integer NOT NULL,
    vendedor_id integer NOT NULL,
    latitud double precision NOT NULL,
    longitud double precision NOT NULL,
    registrado_en timestamp with time zone DEFAULT now() NOT NULL,
    precision_metros numeric(8,2),
    simulada boolean DEFAULT false NOT NULL
);


--
-- Name: ubicaciones_vendedor_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.ubicaciones_vendedor_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: ubicaciones_vendedor_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.ubicaciones_vendedor_id_seq OWNED BY public.ubicaciones_vendedor.id;


--
-- Name: usuarios; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.usuarios (
    id integer NOT NULL,
    nombre character varying(100) NOT NULL,
    usuario character varying(50) NOT NULL,
    password_hash character varying(255) NOT NULL,
    rol character varying(20) NOT NULL,
    activo boolean DEFAULT true NOT NULL,
    creado_en timestamp with time zone DEFAULT now() NOT NULL,
    primer_login boolean DEFAULT true NOT NULL,
    tipo_vendedor character varying(10),
    telefono character varying(20),
    foto_perfil_ruta text,
    ultimo_login_en timestamp with time zone,
    password_cambiado_en timestamp with time zone,
    CONSTRAINT usuarios_rol_check CHECK (((rol)::text = ANY ((ARRAY['GERENTE'::character varying, 'ADMIN'::character varying, 'SECRETARIA'::character varying, 'VENDEDOR'::character varying, 'REPARTIDOR'::character varying])::text[]))),
    CONSTRAINT usuarios_telefono_formato_check CHECK (((telefono IS NULL) OR (((char_length((telefono)::text) >= 6) AND (char_length((telefono)::text) <= 20)) AND ((telefono)::text ~ '^[0-9+ ]{6,20}$'::text) AND ((telefono)::text ~ '[0-9]'::text)))),
    CONSTRAINT usuarios_tipo_vendedor_check CHECK (((tipo_vendedor IS NULL) OR ((tipo_vendedor)::text = ANY ((ARRAY['COBERTURA'::character varying, 'MAYORISTA'::character varying])::text[]))))
);


--
-- Name: usuarios_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.usuarios_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: usuarios_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.usuarios_id_seq OWNED BY public.usuarios.id;


--
-- Name: usuarios_rostro_muestras; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.usuarios_rostro_muestras (
    id integer NOT NULL,
    rostro_id integer NOT NULL,
    pose character varying(10) NOT NULL,
    embedding_cifrado bytea NOT NULL,
    calidad numeric(8,4) NOT NULL,
    creado_en timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT usuarios_rostro_muestras_calidad_check CHECK ((calidad >= (0)::numeric)),
    CONSTRAINT usuarios_rostro_muestras_pose_check CHECK (((pose)::text = ANY ((ARRAY['FRENTE'::character varying, 'IZQUIERDA'::character varying, 'DERECHA'::character varying])::text[])))
);


--
-- Name: usuarios_rostro_muestras_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.usuarios_rostro_muestras_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: usuarios_rostro_muestras_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.usuarios_rostro_muestras_id_seq OWNED BY public.usuarios_rostro_muestras.id;


--
-- Name: usuarios_rostros; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.usuarios_rostros (
    id integer NOT NULL,
    usuario_id integer NOT NULL,
    foto_perfil_ruta text NOT NULL,
    modelo_version character varying(100) NOT NULL,
    estado character varying(10) DEFAULT 'ACTIVO'::character varying NOT NULL,
    registrado_en timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    registrado_por integer NOT NULL,
    autorizado_por integer,
    revocado_en timestamp with time zone,
    revocado_por integer,
    motivo_revocacion text,
    consentimiento_en timestamp with time zone NOT NULL,
    CONSTRAINT usuarios_rostros_estado_check CHECK (((estado)::text = ANY ((ARRAY['ACTIVO'::character varying, 'REVOCADO'::character varying])::text[]))),
    CONSTRAINT usuarios_rostros_revocacion_check CHECK (((((estado)::text = 'ACTIVO'::text) AND (revocado_en IS NULL) AND (revocado_por IS NULL)) OR (((estado)::text = 'REVOCADO'::text) AND (revocado_en IS NOT NULL))))
);


--
-- Name: usuarios_rostros_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.usuarios_rostros_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: usuarios_rostros_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.usuarios_rostros_id_seq OWNED BY public.usuarios_rostros.id;


--
-- Name: v_productos_stock; Type: VIEW; Schema: public; Owner: -
--

CREATE VIEW public.v_productos_stock AS
 SELECT p.id AS producto_id,
    p.codigo,
    p.nombre,
    p.categoria,
    p.activo,
    p.presentacion_base_id,
    p.stock_minimo,
    COALESCE(l.total, (0)::bigint) AS stock_total_base,
    COALESCE(l.vendible, (0)::bigint) AS stock_vendible_base,
    (COALESCE(l.total, (0)::bigint) - COALESCE(l.vendible, (0)::bigint)) AS stock_vencido_base,
    l.prox_venc AS proximo_vencimiento,
        CASE
            WHEN (NOT p.activo) THEN 'INACTIVO'::text
            WHEN (COALESCE(l.vendible, (0)::bigint) = 0) THEN 'AGOTADO'::text
            WHEN (COALESCE(l.vendible, (0)::bigint) <= p.stock_minimo) THEN 'STOCK_BAJO'::text
            WHEN (l.prox_venc <= (CURRENT_DATE + 30)) THEN 'POR_VENCER'::text
            ELSE 'DISPONIBLE'::text
        END AS estado
   FROM (public.productos p
     LEFT JOIN LATERAL ( SELECT sum(lotes.cantidad_actual) AS total,
            sum(lotes.cantidad_actual) FILTER (WHERE (lotes.fecha_vencimiento >= CURRENT_DATE)) AS vendible,
            min(lotes.fecha_vencimiento) FILTER (WHERE (lotes.fecha_vencimiento >= CURRENT_DATE)) AS prox_venc
           FROM public.lotes
          WHERE ((lotes.producto_id = p.id) AND (lotes.cantidad_actual > 0))) l ON (true));


--
-- Name: visitas; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.visitas (
    id integer NOT NULL,
    cliente_id integer NOT NULL,
    vendedor_id integer NOT NULL,
    fecha date DEFAULT CURRENT_DATE NOT NULL,
    hora_inicio time without time zone,
    hora_fin time without time zone,
    latitud double precision,
    longitud double precision,
    distancia_metros numeric(10,2),
    estado character varying(15),
    observaciones text,
    foto_url character varying(255),
    origen character varying(12) DEFAULT 'DECLARADA'::character varying NOT NULL,
    pedido_id integer,
    resultado character varying(12) DEFAULT 'SIN_COMPRA'::character varying NOT NULL,
    motivo_sin_compra character varying(24),
    precision_metros numeric(8,2),
    ubicacion_simulada boolean DEFAULT false NOT NULL,
    fuera_de_ruta boolean DEFAULT false NOT NULL,
    pedido_a_distancia boolean DEFAULT false NOT NULL,
    sin_ubicacion boolean DEFAULT false NOT NULL,
    verificacion_gps character varying(16) DEFAULT 'PENDIENTE'::character varying NOT NULL,
    permanencia_segundos integer,
    verificada_en timestamp with time zone,
    registrado_en timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT visitas_estado_check CHECK (((estado)::text = ANY ((ARRAY['VALIDADA'::character varying, 'NO_VALIDADA'::character varying])::text[]))),
    CONSTRAINT visitas_motivo_check CHECK (((motivo_sin_compra IS NULL) OR ((motivo_sin_compra)::text = ANY ((ARRAY['CLIENTE_AUSENTE'::character varying, 'TIENDA_CERRADA'::character varying, 'SIN_DINERO'::character varying, 'TIENE_STOCK'::character varying, 'SIN_INTERES'::character varying, 'OTRO'::character varying])::text[])))),
    CONSTRAINT visitas_origen_check CHECK (((origen)::text = ANY ((ARRAY['PEDIDO'::character varying, 'DECLARADA'::character varying])::text[]))),
    CONSTRAINT visitas_permanencia_check CHECK (((permanencia_segundos IS NULL) OR (permanencia_segundos >= 0))),
    CONSTRAINT visitas_precision_check CHECK (((precision_metros IS NULL) OR (precision_metros >= (0)::numeric))),
    CONSTRAINT visitas_resultado_check CHECK (((resultado)::text = ANY ((ARRAY['CON_PEDIDO'::character varying, 'SIN_COMPRA'::character varying])::text[]))),
    CONSTRAINT visitas_resultado_motivo_check CHECK (((((resultado)::text = 'CON_PEDIDO'::text) AND (motivo_sin_compra IS NULL)) OR (((resultado)::text = 'SIN_COMPRA'::text) AND (motivo_sin_compra IS NOT NULL)))),
    CONSTRAINT visitas_verificacion_check CHECK (((verificacion_gps)::text = ANY ((ARRAY['PENDIENTE'::character varying, 'VERIFICADA'::character varying, 'SIN_EVIDENCIA'::character varying])::text[])))
);


--
-- Name: visitas_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.visitas_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: visitas_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.visitas_id_seq OWNED BY public.visitas.id;


--
-- Name: vw_saldo_cliente; Type: VIEW; Schema: public; Owner: -
--

CREATE VIEW public.vw_saldo_cliente AS
 SELECT cliente_id,
    vendedor_id,
    sum(saldo) AS saldo_pendiente,
    count(*) AS cuentas_pendientes,
    count(*) FILTER (WHERE (fecha_vencimiento < CURRENT_DATE)) AS cuentas_vencidas
   FROM public.cuentas_por_cobrar cxc
  WHERE (((estado)::text = 'PENDIENTE'::text) AND (saldo > (0)::numeric))
  GROUP BY cliente_id, vendedor_id;


--
-- Name: vw_saldo_proveedor; Type: VIEW; Schema: public; Owner: -
--

CREATE VIEW public.vw_saldo_proveedor AS
 SELECT p.id AS proveedor_id,
    p.ruc,
    p.razon_social,
    (COALESCE(sum(cxp.saldo) FILTER (WHERE (((cxp.estado)::text = 'PENDIENTE'::text) AND (cxp.saldo > (0)::numeric))), (0)::numeric))::numeric(12,2) AS saldo_pendiente,
    count(cxp.id) FILTER (WHERE (((cxp.estado)::text = 'PENDIENTE'::text) AND (cxp.saldo > (0)::numeric))) AS cuentas_pendientes,
    count(cxp.id) FILTER (WHERE (((cxp.estado)::text = 'PENDIENTE'::text) AND (cxp.saldo > (0)::numeric) AND (cxp.fecha_vencimiento < ((clock_timestamp() AT TIME ZONE 'America/Lima'::text))::date))) AS cuentas_vencidas,
    min(cxp.fecha_vencimiento) FILTER (WHERE (((cxp.estado)::text = 'PENDIENTE'::text) AND (cxp.saldo > (0)::numeric))) AS proximo_vencimiento
   FROM (public.proveedores p
     LEFT JOIN public.cuentas_por_pagar cxp ON ((cxp.proveedor_id = p.id)))
  GROUP BY p.id, p.ruc, p.razon_social;


--
-- Name: zonas; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.zonas (
    id integer NOT NULL,
    nombre character varying(120) NOT NULL,
    activo boolean DEFAULT true NOT NULL,
    creado_en timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: zonas_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.zonas_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: zonas_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.zonas_id_seq OWNED BY public.zonas.id;


--
-- Name: accesos_monitoreo id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.accesos_monitoreo ALTER COLUMN id SET DEFAULT nextval('public.accesos_monitoreo_id_seq'::regclass);


--
-- Name: asignaciones_clientes id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asignaciones_clientes ALTER COLUMN id SET DEFAULT nextval('public.asignaciones_clientes_id_seq'::regclass);


--
-- Name: asistencia_ventanas id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asistencia_ventanas ALTER COLUMN id SET DEFAULT nextval('public.asistencia_ventanas_id_seq'::regclass);


--
-- Name: asistencia_verificaciones id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asistencia_verificaciones ALTER COLUMN id SET DEFAULT nextval('public.asistencia_verificaciones_id_seq'::regclass);


--
-- Name: asistencias id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asistencias ALTER COLUMN id SET DEFAULT nextval('public.asistencias_id_seq'::regclass);


--
-- Name: clientes id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.clientes ALTER COLUMN id SET DEFAULT nextval('public.clientes_id_seq'::regclass);


--
-- Name: compra_detalles id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.compra_detalles ALTER COLUMN id SET DEFAULT nextval('public.compra_detalles_id_seq'::regclass);


--
-- Name: compras id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.compras ALTER COLUMN id SET DEFAULT nextval('public.compras_id_seq'::regclass);


--
-- Name: cuentas_por_cobrar id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cuentas_por_cobrar ALTER COLUMN id SET DEFAULT nextval('public.cuentas_por_cobrar_id_seq'::regclass);


--
-- Name: cuentas_por_pagar id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cuentas_por_pagar ALTER COLUMN id SET DEFAULT nextval('public.cuentas_por_pagar_id_seq'::regclass);


--
-- Name: detalle_pedido_lotes id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.detalle_pedido_lotes ALTER COLUMN id SET DEFAULT nextval('public.detalle_pedido_lotes_id_seq'::regclass);


--
-- Name: detalle_pedidos id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.detalle_pedidos ALTER COLUMN id SET DEFAULT nextval('public.detalle_pedidos_id_seq'::regclass);


--
-- Name: devoluciones_almacen id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.devoluciones_almacen ALTER COLUMN id SET DEFAULT nextval('public.devoluciones_almacen_id_seq'::regclass);


--
-- Name: entrega_detalles id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.entrega_detalles ALTER COLUMN id SET DEFAULT nextval('public.entrega_detalles_id_seq'::regclass);


--
-- Name: entregas id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.entregas ALTER COLUMN id SET DEFAULT nextval('public.entregas_id_seq'::regclass);


--
-- Name: ingreso_detalles id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ingreso_detalles ALTER COLUMN id SET DEFAULT nextval('public.ingreso_detalles_id_seq'::regclass);


--
-- Name: ingresos_mercaderia id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ingresos_mercaderia ALTER COLUMN id SET DEFAULT nextval('public.ingresos_mercaderia_id_seq'::regclass);


--
-- Name: lotes id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.lotes ALTER COLUMN id SET DEFAULT nextval('public.lotes_id_seq'::regclass);


--
-- Name: movimientos_stock id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.movimientos_stock ALTER COLUMN id SET DEFAULT nextval('public.movimientos_stock_id_seq'::regclass);


--
-- Name: pagos id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pagos ALTER COLUMN id SET DEFAULT nextval('public.pagos_id_seq'::regclass);


--
-- Name: pagos_proveedores id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pagos_proveedores ALTER COLUMN id SET DEFAULT nextval('public.pagos_proveedores_id_seq'::regclass);


--
-- Name: parametros_monitoreo_historial id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.parametros_monitoreo_historial ALTER COLUMN id SET DEFAULT nextval('public.parametros_monitoreo_historial_id_seq'::regclass);


--
-- Name: pedido_condicion_historial id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pedido_condicion_historial ALTER COLUMN id SET DEFAULT nextval('public.pedido_condicion_historial_id_seq'::regclass);


--
-- Name: pedido_foto_usos id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pedido_foto_usos ALTER COLUMN id SET DEFAULT nextval('public.pedido_foto_usos_id_seq'::regclass);


--
-- Name: pedidos id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pedidos ALTER COLUMN id SET DEFAULT nextval('public.pedidos_id_seq'::regclass);


--
-- Name: presentaciones id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.presentaciones ALTER COLUMN id SET DEFAULT nextval('public.presentaciones_id_seq'::regclass);


--
-- Name: producto_precios id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.producto_precios ALTER COLUMN id SET DEFAULT nextval('public.producto_precios_id_seq'::regclass);


--
-- Name: producto_presentaciones id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.producto_presentaciones ALTER COLUMN id SET DEFAULT nextval('public.producto_presentaciones_id_seq'::regclass);


--
-- Name: productos id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.productos ALTER COLUMN id SET DEFAULT nextval('public.productos_id_seq'::regclass);


--
-- Name: proveedores id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.proveedores ALTER COLUMN id SET DEFAULT nextval('public.proveedores_id_seq'::regclass);


--
-- Name: repartidor_vendedores id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.repartidor_vendedores ALTER COLUMN id SET DEFAULT nextval('public.repartidor_vendedores_id_seq'::regclass);


--
-- Name: ruta_vendedores id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ruta_vendedores ALTER COLUMN id SET DEFAULT nextval('public.ruta_vendedores_id_seq'::regclass);


--
-- Name: rutas id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rutas ALTER COLUMN id SET DEFAULT nextval('public.rutas_id_seq'::regclass);


--
-- Name: ubicaciones_vendedor id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ubicaciones_vendedor ALTER COLUMN id SET DEFAULT nextval('public.ubicaciones_vendedor_id_seq'::regclass);


--
-- Name: usuarios id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.usuarios ALTER COLUMN id SET DEFAULT nextval('public.usuarios_id_seq'::regclass);


--
-- Name: usuarios_rostro_muestras id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.usuarios_rostro_muestras ALTER COLUMN id SET DEFAULT nextval('public.usuarios_rostro_muestras_id_seq'::regclass);


--
-- Name: usuarios_rostros id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.usuarios_rostros ALTER COLUMN id SET DEFAULT nextval('public.usuarios_rostros_id_seq'::regclass);


--
-- Name: visitas id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.visitas ALTER COLUMN id SET DEFAULT nextval('public.visitas_id_seq'::regclass);


--
-- Name: zonas id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.zonas ALTER COLUMN id SET DEFAULT nextval('public.zonas_id_seq'::regclass);


--
-- Name: accesos_monitoreo accesos_monitoreo_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.accesos_monitoreo
    ADD CONSTRAINT accesos_monitoreo_pkey PRIMARY KEY (id);


--
-- Name: asignaciones_clientes asignaciones_clientes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asignaciones_clientes
    ADD CONSTRAINT asignaciones_clientes_pkey PRIMARY KEY (id);


--
-- Name: asistencia_ventanas asistencia_ventanas_fecha_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asistencia_ventanas
    ADD CONSTRAINT asistencia_ventanas_fecha_key UNIQUE (fecha);


--
-- Name: asistencia_ventanas asistencia_ventanas_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asistencia_ventanas
    ADD CONSTRAINT asistencia_ventanas_pkey PRIMARY KEY (id);


--
-- Name: asistencia_verificaciones asistencia_verificaciones_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asistencia_verificaciones
    ADD CONSTRAINT asistencia_verificaciones_pkey PRIMARY KEY (id);


--
-- Name: asistencias asistencias_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asistencias
    ADD CONSTRAINT asistencias_pkey PRIMARY KEY (id);


--
-- Name: clave_monitoreo clave_monitoreo_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.clave_monitoreo
    ADD CONSTRAINT clave_monitoreo_pkey PRIMARY KEY (id);


--
-- Name: clientes clientes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.clientes
    ADD CONSTRAINT clientes_pkey PRIMARY KEY (id);


--
-- Name: compra_detalles compra_detalles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.compra_detalles
    ADD CONSTRAINT compra_detalles_pkey PRIMARY KEY (id);


--
-- Name: compra_detalles compra_detalles_unico_producto_presentacion; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.compra_detalles
    ADD CONSTRAINT compra_detalles_unico_producto_presentacion UNIQUE (compra_id, producto_id, presentacion_id);


--
-- Name: compras compras_ingreso_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.compras
    ADD CONSTRAINT compras_ingreso_id_key UNIQUE (ingreso_id);


--
-- Name: compras compras_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.compras
    ADD CONSTRAINT compras_pkey PRIMARY KEY (id);


--
-- Name: cuentas_por_cobrar cuentas_por_cobrar_pedido_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cuentas_por_cobrar
    ADD CONSTRAINT cuentas_por_cobrar_pedido_id_key UNIQUE (pedido_id);


--
-- Name: cuentas_por_cobrar cuentas_por_cobrar_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cuentas_por_cobrar
    ADD CONSTRAINT cuentas_por_cobrar_pkey PRIMARY KEY (id);


--
-- Name: cuentas_por_pagar cuentas_por_pagar_compra_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cuentas_por_pagar
    ADD CONSTRAINT cuentas_por_pagar_compra_id_key UNIQUE (compra_id);


--
-- Name: cuentas_por_pagar cuentas_por_pagar_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cuentas_por_pagar
    ADD CONSTRAINT cuentas_por_pagar_pkey PRIMARY KEY (id);


--
-- Name: detalle_pedido_lotes detalle_pedido_lotes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.detalle_pedido_lotes
    ADD CONSTRAINT detalle_pedido_lotes_pkey PRIMARY KEY (id);


--
-- Name: detalle_pedidos detalle_pedidos_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.detalle_pedidos
    ADD CONSTRAINT detalle_pedidos_pkey PRIMARY KEY (id);


--
-- Name: devoluciones_almacen devoluciones_almacen_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.devoluciones_almacen
    ADD CONSTRAINT devoluciones_almacen_pkey PRIMARY KEY (id);


--
-- Name: entrega_detalles entrega_detalles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.entrega_detalles
    ADD CONSTRAINT entrega_detalles_pkey PRIMARY KEY (id);


--
-- Name: entregas entregas_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.entregas
    ADD CONSTRAINT entregas_pkey PRIMARY KEY (id);


--
-- Name: ingreso_detalles ingreso_detalles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ingreso_detalles
    ADD CONSTRAINT ingreso_detalles_pkey PRIMARY KEY (id);


--
-- Name: ingresos_mercaderia ingresos_mercaderia_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ingresos_mercaderia
    ADD CONSTRAINT ingresos_mercaderia_pkey PRIMARY KEY (id);


--
-- Name: lotes lotes_ingreso_detalle_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.lotes
    ADD CONSTRAINT lotes_ingreso_detalle_id_key UNIQUE (ingreso_detalle_id);


--
-- Name: lotes lotes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.lotes
    ADD CONSTRAINT lotes_pkey PRIMARY KEY (id);


--
-- Name: monitoreo_intentos monitoreo_intentos_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.monitoreo_intentos
    ADD CONSTRAINT monitoreo_intentos_pkey PRIMARY KEY (usuario_id);


--
-- Name: movimientos_stock movimientos_stock_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.movimientos_stock
    ADD CONSTRAINT movimientos_stock_pkey PRIMARY KEY (id);


--
-- Name: pagos pagos_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pagos
    ADD CONSTRAINT pagos_pkey PRIMARY KEY (id);


--
-- Name: pagos_proveedores pagos_proveedores_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pagos_proveedores
    ADD CONSTRAINT pagos_proveedores_pkey PRIMARY KEY (id);


--
-- Name: parametros_monitoreo_historial parametros_monitoreo_historial_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.parametros_monitoreo_historial
    ADD CONSTRAINT parametros_monitoreo_historial_pkey PRIMARY KEY (id);


--
-- Name: parametros_monitoreo parametros_monitoreo_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.parametros_monitoreo
    ADD CONSTRAINT parametros_monitoreo_pkey PRIMARY KEY (id);


--
-- Name: pedido_condicion_historial pedido_condicion_historial_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pedido_condicion_historial
    ADD CONSTRAINT pedido_condicion_historial_pkey PRIMARY KEY (id);


--
-- Name: pedido_foto_usos pedido_foto_usos_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pedido_foto_usos
    ADD CONSTRAINT pedido_foto_usos_pkey PRIMARY KEY (id);


--
-- Name: pedidos pedidos_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pedidos
    ADD CONSTRAINT pedidos_pkey PRIMARY KEY (id);


--
-- Name: presentaciones presentaciones_codigo_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.presentaciones
    ADD CONSTRAINT presentaciones_codigo_key UNIQUE (codigo);


--
-- Name: presentaciones presentaciones_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.presentaciones
    ADD CONSTRAINT presentaciones_pkey PRIMARY KEY (id);


--
-- Name: producto_precios producto_precios_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.producto_precios
    ADD CONSTRAINT producto_precios_pkey PRIMARY KEY (id);


--
-- Name: producto_precios producto_precios_producto_id_unidad_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.producto_precios
    ADD CONSTRAINT producto_precios_producto_id_unidad_key UNIQUE (producto_id, unidad);


--
-- Name: producto_presentaciones producto_presentaciones_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.producto_presentaciones
    ADD CONSTRAINT producto_presentaciones_pkey PRIMARY KEY (id);


--
-- Name: producto_presentaciones producto_presentaciones_producto_id_presentacion_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.producto_presentaciones
    ADD CONSTRAINT producto_presentaciones_producto_id_presentacion_id_key UNIQUE (producto_id, presentacion_id);


--
-- Name: productos productos_codigo_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.productos
    ADD CONSTRAINT productos_codigo_key UNIQUE (codigo);


--
-- Name: productos productos_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.productos
    ADD CONSTRAINT productos_pkey PRIMARY KEY (id);


--
-- Name: proveedores proveedores_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.proveedores
    ADD CONSTRAINT proveedores_pkey PRIMARY KEY (id);


--
-- Name: proveedores proveedores_ruc_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.proveedores
    ADD CONSTRAINT proveedores_ruc_key UNIQUE (ruc);


--
-- Name: repartidor_vendedores repartidor_vendedores_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.repartidor_vendedores
    ADD CONSTRAINT repartidor_vendedores_pkey PRIMARY KEY (id);


--
-- Name: ruta_vendedores ruta_vendedores_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ruta_vendedores
    ADD CONSTRAINT ruta_vendedores_pkey PRIMARY KEY (id);


--
-- Name: rutas rutas_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rutas
    ADD CONSTRAINT rutas_pkey PRIMARY KEY (id);


--
-- Name: schema_migraciones schema_migraciones_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.schema_migraciones
    ADD CONSTRAINT schema_migraciones_pkey PRIMARY KEY (version);


--
-- Name: ubicaciones_vendedor ubicaciones_vendedor_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ubicaciones_vendedor
    ADD CONSTRAINT ubicaciones_vendedor_pkey PRIMARY KEY (id);


--
-- Name: entrega_detalles uq_entrega_detalles_entrega_detalle_pedido; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.entrega_detalles
    ADD CONSTRAINT uq_entrega_detalles_entrega_detalle_pedido UNIQUE (entrega_id, detalle_pedido_id);


--
-- Name: usuarios usuarios_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.usuarios
    ADD CONSTRAINT usuarios_pkey PRIMARY KEY (id);


--
-- Name: usuarios_rostro_muestras usuarios_rostro_muestras_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.usuarios_rostro_muestras
    ADD CONSTRAINT usuarios_rostro_muestras_pkey PRIMARY KEY (id);


--
-- Name: usuarios_rostros usuarios_rostros_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.usuarios_rostros
    ADD CONSTRAINT usuarios_rostros_pkey PRIMARY KEY (id);


--
-- Name: usuarios usuarios_usuario_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.usuarios
    ADD CONSTRAINT usuarios_usuario_key UNIQUE (usuario);


--
-- Name: visitas visitas_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.visitas
    ADD CONSTRAINT visitas_pkey PRIMARY KEY (id);


--
-- Name: zonas zonas_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.zonas
    ADD CONSTRAINT zonas_pkey PRIMARY KEY (id);


--
-- Name: idx_accesos_monitoreo_usuario_fecha; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_accesos_monitoreo_usuario_fecha ON public.accesos_monitoreo USING btree (usuario_id, creado_en);


--
-- Name: idx_asignaciones_cliente; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_asignaciones_cliente ON public.asignaciones_clientes USING btree (cliente_id);


--
-- Name: idx_asignaciones_dia; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_asignaciones_dia ON public.asignaciones_clientes USING btree (dia_visita);


--
-- Name: idx_asignaciones_ruta; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_asignaciones_ruta ON public.asignaciones_clientes USING btree (ruta_id);


--
-- Name: idx_asignaciones_vendedor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_asignaciones_vendedor ON public.asignaciones_clientes USING btree (vendedor_id);


--
-- Name: idx_asistencia_verificaciones_fecha; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_asistencia_verificaciones_fecha ON public.asistencia_verificaciones USING btree (creado_en);


--
-- Name: idx_asistencia_verificaciones_usuario_fecha; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_asistencia_verificaciones_usuario_fecha ON public.asistencia_verificaciones USING btree (usuario_id, creado_en);


--
-- Name: idx_asistencias_fecha; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_asistencias_fecha ON public.asistencias USING btree (fecha);


--
-- Name: idx_asistencias_usuario; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_asistencias_usuario ON public.asistencias USING btree (usuario_id);


--
-- Name: idx_clientes_coordenadas; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_clientes_coordenadas ON public.clientes USING btree (latitud, longitud);


--
-- Name: idx_clientes_tipo_numero_documento; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_clientes_tipo_numero_documento ON public.clientes USING btree (tipo_documento, numero_documento);


--
-- Name: idx_compra_detalles_compra_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_compra_detalles_compra_id ON public.compra_detalles USING btree (compra_id);


--
-- Name: idx_compra_detalles_fecha_vencimiento; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_compra_detalles_fecha_vencimiento ON public.compra_detalles USING btree (fecha_vencimiento);


--
-- Name: idx_compra_detalles_producto_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_compra_detalles_producto_id ON public.compra_detalles USING btree (producto_id);


--
-- Name: idx_compras_estado; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_compras_estado ON public.compras USING btree (estado);


--
-- Name: idx_compras_fecha_documento; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_compras_fecha_documento ON public.compras USING btree (fecha_documento);


--
-- Name: idx_compras_fecha_vencimiento_pago; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_compras_fecha_vencimiento_pago ON public.compras USING btree (fecha_vencimiento_pago);


--
-- Name: idx_compras_proveedor_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_compras_proveedor_id ON public.compras USING btree (proveedor_id);


--
-- Name: idx_cuentas_por_cobrar_cliente_estado; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_cuentas_por_cobrar_cliente_estado ON public.cuentas_por_cobrar USING btree (cliente_id, estado);


--
-- Name: idx_cuentas_por_cobrar_vendedor_estado_vencimiento; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_cuentas_por_cobrar_vendedor_estado_vencimiento ON public.cuentas_por_cobrar USING btree (vendedor_id, estado, fecha_vencimiento);


--
-- Name: idx_cuentas_por_pagar_estado; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_cuentas_por_pagar_estado ON public.cuentas_por_pagar USING btree (estado);


--
-- Name: idx_cuentas_por_pagar_fecha_vencimiento; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_cuentas_por_pagar_fecha_vencimiento ON public.cuentas_por_pagar USING btree (fecha_vencimiento);


--
-- Name: idx_cuentas_por_pagar_proveedor_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_cuentas_por_pagar_proveedor_id ON public.cuentas_por_pagar USING btree (proveedor_id);


--
-- Name: idx_devoluciones_almacen_estado; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_devoluciones_almacen_estado ON public.devoluciones_almacen USING btree (estado, producto_id);


--
-- Name: idx_entrega_detalles_detalle_pedido; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_entrega_detalles_detalle_pedido ON public.entrega_detalles USING btree (detalle_pedido_id);


--
-- Name: idx_entregas_estado; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_entregas_estado ON public.entregas USING btree (estado, inicio_reparto_en DESC);


--
-- Name: idx_entregas_pedido; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_entregas_pedido ON public.entregas USING btree (pedido_id);


--
-- Name: idx_entregas_repartidor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_entregas_repartidor ON public.entregas USING btree (repartidor_id);


--
-- Name: idx_entregas_repartidor_estado; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_entregas_repartidor_estado ON public.entregas USING btree (repartidor_id, estado, inicio_reparto_en DESC);


--
-- Name: idx_ingresos_mercaderia_proveedor_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ingresos_mercaderia_proveedor_id ON public.ingresos_mercaderia USING btree (proveedor_id);


--
-- Name: idx_lotes_fefo; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_lotes_fefo ON public.lotes USING btree (producto_id, fecha_vencimiento, id) WHERE (cantidad_actual > 0);


--
-- Name: idx_mov_producto; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_mov_producto ON public.movimientos_stock USING btree (producto_id, registrado_en DESC);


--
-- Name: idx_pagos_cliente_estado_verificacion; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pagos_cliente_estado_verificacion ON public.pagos USING btree (cliente_id, estado_verificacion, registrado_en DESC);


--
-- Name: idx_pagos_cuenta_registrado; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pagos_cuenta_registrado ON public.pagos USING btree (cuenta_id, registrado_en DESC);


--
-- Name: idx_pagos_por_verificar; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pagos_por_verificar ON public.pagos USING btree (registrado_en DESC) WHERE ((estado_verificacion)::text = 'PENDIENTE'::text);


--
-- Name: idx_pagos_proveedores_cuenta_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pagos_proveedores_cuenta_id ON public.pagos_proveedores USING btree (cuenta_id);


--
-- Name: idx_pagos_proveedores_proveedor_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pagos_proveedores_proveedor_id ON public.pagos_proveedores USING btree (proveedor_id);


--
-- Name: idx_pedido_condicion_historial_pedido; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pedido_condicion_historial_pedido ON public.pedido_condicion_historial USING btree (pedido_id, cambiado_en DESC);


--
-- Name: idx_pedido_foto_usos_vendedor_fecha; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pedido_foto_usos_vendedor_fecha ON public.pedido_foto_usos USING btree (vendedor_id, fecha);


--
-- Name: idx_pedidos_cliente; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pedidos_cliente ON public.pedidos USING btree (cliente_id);


--
-- Name: idx_pedidos_vendedor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pedidos_vendedor ON public.pedidos USING btree (vendedor_id);


--
-- Name: idx_productos_categoria; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_productos_categoria ON public.productos USING btree (categoria);


--
-- Name: idx_productos_proveedor_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_productos_proveedor_id ON public.productos USING btree (proveedor_id);


--
-- Name: idx_proveedores_activo; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_proveedores_activo ON public.proveedores USING btree (activo);


--
-- Name: idx_proveedores_razon_social; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_proveedores_razon_social ON public.proveedores USING btree (razon_social);


--
-- Name: idx_repartidor_vendedores_repartidor_activo; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_repartidor_vendedores_repartidor_activo ON public.repartidor_vendedores USING btree (repartidor_id, activo);


--
-- Name: idx_ruta_vendedores_ruta; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ruta_vendedores_ruta ON public.ruta_vendedores USING btree (ruta_id);


--
-- Name: idx_ruta_vendedores_vendedor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ruta_vendedores_vendedor ON public.ruta_vendedores USING btree (vendedor_id);


--
-- Name: idx_rutas_activo; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_rutas_activo ON public.rutas USING btree (activo);


--
-- Name: idx_rutas_zona; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_rutas_zona ON public.rutas USING btree (zona_id);


--
-- Name: idx_ubicaciones_vendedor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ubicaciones_vendedor ON public.ubicaciones_vendedor USING btree (vendedor_id);


--
-- Name: idx_ubicaciones_vendedor_fecha; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ubicaciones_vendedor_fecha ON public.ubicaciones_vendedor USING btree (vendedor_id, registrado_en);


--
-- Name: idx_ubicaciones_vendedor_lima_fecha; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ubicaciones_vendedor_lima_fecha ON public.ubicaciones_vendedor USING btree (vendedor_id, (((registrado_en AT TIME ZONE 'America/Lima'::text))::date), registrado_en);


--
-- Name: idx_ubicaciones_vendedor_registrado_desc; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ubicaciones_vendedor_registrado_desc ON public.ubicaciones_vendedor USING btree (vendedor_id, registrado_en DESC);


--
-- Name: idx_usuarios_rostro_muestras_rostro; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_usuarios_rostro_muestras_rostro ON public.usuarios_rostro_muestras USING btree (rostro_id);


--
-- Name: idx_usuarios_rostros_usuario_estado; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_usuarios_rostros_usuario_estado ON public.usuarios_rostros USING btree (usuario_id, estado);


--
-- Name: idx_visitas_cliente_fecha; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_visitas_cliente_fecha ON public.visitas USING btree (cliente_id, fecha);


--
-- Name: idx_visitas_estado_fecha_cliente; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_visitas_estado_fecha_cliente ON public.visitas USING btree (fecha, verificacion_gps, vendedor_id, cliente_id);


--
-- Name: idx_visitas_fecha; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_visitas_fecha ON public.visitas USING btree (fecha);


--
-- Name: idx_visitas_fecha_vendedor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_visitas_fecha_vendedor ON public.visitas USING btree (fecha, vendedor_id);


--
-- Name: idx_visitas_vendedor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_visitas_vendedor ON public.visitas USING btree (vendedor_id);


--
-- Name: idx_visitas_vendedor_fecha; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_visitas_vendedor_fecha ON public.visitas USING btree (vendedor_id, fecha);


--
-- Name: uq_asistencias_entrada_usuario_fecha; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_asistencias_entrada_usuario_fecha ON public.asistencias USING btree (usuario_id, fecha) WHERE ((tipo)::text = 'ENTRADA'::text);


--
-- Name: uq_compras_documento_no_cancelado; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_compras_documento_no_cancelado ON public.compras USING btree (proveedor_id, tipo_documento, serie, numero) WHERE ((estado)::text <> 'CANCELADA'::text);


--
-- Name: uq_entregas_pedido_pendiente; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_entregas_pedido_pendiente ON public.entregas USING btree (pedido_id) WHERE ((estado)::text = 'PENDIENTE'::text);


--
-- Name: uq_producto_base_unica; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_producto_base_unica ON public.producto_presentaciones USING btree (producto_id) WHERE (equivalencia = 1);


--
-- Name: uq_repartidor_vendedores_vendedor_activo; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_repartidor_vendedores_vendedor_activo ON public.repartidor_vendedores USING btree (vendedor_id) WHERE (activo = true);


--
-- Name: uq_ruta_vendedores_ruta_dia_activo; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_ruta_vendedores_ruta_dia_activo ON public.ruta_vendedores USING btree (ruta_id, dia_visita) WHERE (activo = true);


--
-- Name: uq_ruta_vendedores_vendedor_dia_activo; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_ruta_vendedores_vendedor_dia_activo ON public.ruta_vendedores USING btree (vendedor_id, dia_visita) WHERE (activo = true);


--
-- Name: uq_rutas_zona_nombre_lower; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_rutas_zona_nombre_lower ON public.rutas USING btree (zona_id, lower((nombre)::text));


--
-- Name: uq_usuarios_rostro_muestras_pose; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_usuarios_rostro_muestras_pose ON public.usuarios_rostro_muestras USING btree (rostro_id, pose);


--
-- Name: uq_usuarios_rostros_activo_usuario; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_usuarios_rostros_activo_usuario ON public.usuarios_rostros USING btree (usuario_id) WHERE ((estado)::text = 'ACTIVO'::text);


--
-- Name: uq_zonas_nombre_lower; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_zonas_nombre_lower ON public.zonas USING btree (lower((nombre)::text));


--
-- Name: producto_presentaciones trg_base_en_presentaciones; Type: TRIGGER; Schema: public; Owner: -
--

CREATE CONSTRAINT TRIGGER trg_base_en_presentaciones AFTER INSERT OR DELETE OR UPDATE ON public.producto_presentaciones DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.fn_validar_base_producto();


--
-- Name: productos trg_base_en_productos; Type: TRIGGER; Schema: public; Owner: -
--

CREATE CONSTRAINT TRIGGER trg_base_en_productos AFTER INSERT OR UPDATE OF presentacion_base_id ON public.productos DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.fn_validar_base_producto();


--
-- Name: detalle_pedidos trg_detalle_pedido_antes; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_detalle_pedido_antes BEFORE INSERT ON public.detalle_pedidos FOR EACH ROW EXECUTE FUNCTION public.fn_detalle_pedido_antes();


--
-- Name: ingreso_detalles trg_ingreso_detalle_antes; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_ingreso_detalle_antes BEFORE INSERT ON public.ingreso_detalles FOR EACH ROW EXECUTE FUNCTION public.fn_ingreso_detalle_antes();


--
-- Name: ingreso_detalles trg_ingreso_detalle_despues; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_ingreso_detalle_despues AFTER INSERT ON public.ingreso_detalles FOR EACH ROW EXECUTE FUNCTION public.fn_ingreso_detalle_despues();


--
-- Name: repartidor_vendedores trg_validar_roles_repartidor_vendedor; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_validar_roles_repartidor_vendedor BEFORE INSERT OR UPDATE OF repartidor_id, vendedor_id, asignado_por ON public.repartidor_vendedores FOR EACH ROW EXECUTE FUNCTION public.fn_validar_roles_repartidor_vendedor();


--
-- Name: accesos_monitoreo accesos_monitoreo_usuario_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.accesos_monitoreo
    ADD CONSTRAINT accesos_monitoreo_usuario_id_fkey FOREIGN KEY (usuario_id) REFERENCES public.usuarios(id);


--
-- Name: asignaciones_clientes asignaciones_clientes_cliente_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asignaciones_clientes
    ADD CONSTRAINT asignaciones_clientes_cliente_id_fkey FOREIGN KEY (cliente_id) REFERENCES public.clientes(id);


--
-- Name: asignaciones_clientes asignaciones_clientes_ruta_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asignaciones_clientes
    ADD CONSTRAINT asignaciones_clientes_ruta_id_fkey FOREIGN KEY (ruta_id) REFERENCES public.rutas(id);


--
-- Name: asignaciones_clientes asignaciones_clientes_vendedor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asignaciones_clientes
    ADD CONSTRAINT asignaciones_clientes_vendedor_id_fkey FOREIGN KEY (vendedor_id) REFERENCES public.usuarios(id);


--
-- Name: asistencia_ventanas asistencia_ventanas_abierta_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asistencia_ventanas
    ADD CONSTRAINT asistencia_ventanas_abierta_por_fkey FOREIGN KEY (abierta_por) REFERENCES public.usuarios(id);


--
-- Name: asistencia_ventanas asistencia_ventanas_cerrada_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asistencia_ventanas
    ADD CONSTRAINT asistencia_ventanas_cerrada_por_fkey FOREIGN KEY (cerrada_por) REFERENCES public.usuarios(id);


--
-- Name: asistencia_verificaciones asistencia_verificaciones_usuario_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asistencia_verificaciones
    ADD CONSTRAINT asistencia_verificaciones_usuario_id_fkey FOREIGN KEY (usuario_id) REFERENCES public.usuarios(id);


--
-- Name: asistencia_verificaciones asistencia_verificaciones_ventana_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asistencia_verificaciones
    ADD CONSTRAINT asistencia_verificaciones_ventana_id_fkey FOREIGN KEY (ventana_id) REFERENCES public.asistencia_ventanas(id);


--
-- Name: asistencias asistencias_usuario_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asistencias
    ADD CONSTRAINT asistencias_usuario_id_fkey FOREIGN KEY (usuario_id) REFERENCES public.usuarios(id);


--
-- Name: asistencias asistencias_ventana_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.asistencias
    ADD CONSTRAINT asistencias_ventana_id_fkey FOREIGN KEY (ventana_id) REFERENCES public.asistencia_ventanas(id);


--
-- Name: clave_monitoreo clave_monitoreo_actualizada_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.clave_monitoreo
    ADD CONSTRAINT clave_monitoreo_actualizada_por_fkey FOREIGN KEY (actualizada_por) REFERENCES public.usuarios(id);


--
-- Name: compra_detalles compra_detalles_compra_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.compra_detalles
    ADD CONSTRAINT compra_detalles_compra_id_fkey FOREIGN KEY (compra_id) REFERENCES public.compras(id) ON DELETE CASCADE;


--
-- Name: compra_detalles compra_detalles_presentacion_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.compra_detalles
    ADD CONSTRAINT compra_detalles_presentacion_id_fkey FOREIGN KEY (presentacion_id) REFERENCES public.presentaciones(id);


--
-- Name: compra_detalles compra_detalles_producto_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.compra_detalles
    ADD CONSTRAINT compra_detalles_producto_id_fkey FOREIGN KEY (producto_id) REFERENCES public.productos(id);


--
-- Name: compras compras_cancelada_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.compras
    ADD CONSTRAINT compras_cancelada_por_fkey FOREIGN KEY (cancelada_por) REFERENCES public.usuarios(id);


--
-- Name: compras compras_creado_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.compras
    ADD CONSTRAINT compras_creado_por_fkey FOREIGN KEY (creado_por) REFERENCES public.usuarios(id);


--
-- Name: compras compras_ingreso_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.compras
    ADD CONSTRAINT compras_ingreso_id_fkey FOREIGN KEY (ingreso_id) REFERENCES public.ingresos_mercaderia(id);


--
-- Name: compras compras_proveedor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.compras
    ADD CONSTRAINT compras_proveedor_id_fkey FOREIGN KEY (proveedor_id) REFERENCES public.proveedores(id);


--
-- Name: compras compras_recibida_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.compras
    ADD CONSTRAINT compras_recibida_por_fkey FOREIGN KEY (recibida_por) REFERENCES public.usuarios(id);


--
-- Name: cuentas_por_cobrar cuentas_por_cobrar_cliente_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cuentas_por_cobrar
    ADD CONSTRAINT cuentas_por_cobrar_cliente_id_fkey FOREIGN KEY (cliente_id) REFERENCES public.clientes(id);


--
-- Name: cuentas_por_cobrar cuentas_por_cobrar_entrega_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cuentas_por_cobrar
    ADD CONSTRAINT cuentas_por_cobrar_entrega_id_fkey FOREIGN KEY (entrega_id) REFERENCES public.entregas(id);


--
-- Name: cuentas_por_cobrar cuentas_por_cobrar_pedido_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cuentas_por_cobrar
    ADD CONSTRAINT cuentas_por_cobrar_pedido_id_fkey FOREIGN KEY (pedido_id) REFERENCES public.pedidos(id);


--
-- Name: cuentas_por_cobrar cuentas_por_cobrar_vendedor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cuentas_por_cobrar
    ADD CONSTRAINT cuentas_por_cobrar_vendedor_id_fkey FOREIGN KEY (vendedor_id) REFERENCES public.usuarios(id);


--
-- Name: cuentas_por_pagar cuentas_por_pagar_compra_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cuentas_por_pagar
    ADD CONSTRAINT cuentas_por_pagar_compra_id_fkey FOREIGN KEY (compra_id) REFERENCES public.compras(id);


--
-- Name: cuentas_por_pagar cuentas_por_pagar_proveedor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cuentas_por_pagar
    ADD CONSTRAINT cuentas_por_pagar_proveedor_id_fkey FOREIGN KEY (proveedor_id) REFERENCES public.proveedores(id);


--
-- Name: detalle_pedido_lotes detalle_pedido_lotes_detalle_pedido_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.detalle_pedido_lotes
    ADD CONSTRAINT detalle_pedido_lotes_detalle_pedido_id_fkey FOREIGN KEY (detalle_pedido_id) REFERENCES public.detalle_pedidos(id) ON DELETE CASCADE;


--
-- Name: detalle_pedido_lotes detalle_pedido_lotes_lote_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.detalle_pedido_lotes
    ADD CONSTRAINT detalle_pedido_lotes_lote_id_fkey FOREIGN KEY (lote_id) REFERENCES public.lotes(id);


--
-- Name: detalle_pedidos detalle_pedidos_pedido_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.detalle_pedidos
    ADD CONSTRAINT detalle_pedidos_pedido_id_fkey FOREIGN KEY (pedido_id) REFERENCES public.pedidos(id) ON DELETE CASCADE;


--
-- Name: detalle_pedidos detalle_pedidos_presentacion_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.detalle_pedidos
    ADD CONSTRAINT detalle_pedidos_presentacion_id_fkey FOREIGN KEY (presentacion_id) REFERENCES public.presentaciones(id);


--
-- Name: detalle_pedidos detalle_pedidos_producto_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.detalle_pedidos
    ADD CONSTRAINT detalle_pedidos_producto_id_fkey FOREIGN KEY (producto_id) REFERENCES public.productos(id);


--
-- Name: devoluciones_almacen devoluciones_almacen_entrega_detalle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.devoluciones_almacen
    ADD CONSTRAINT devoluciones_almacen_entrega_detalle_id_fkey FOREIGN KEY (entrega_detalle_id) REFERENCES public.entrega_detalles(id);


--
-- Name: devoluciones_almacen devoluciones_almacen_lote_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.devoluciones_almacen
    ADD CONSTRAINT devoluciones_almacen_lote_id_fkey FOREIGN KEY (lote_id) REFERENCES public.lotes(id);


--
-- Name: devoluciones_almacen devoluciones_almacen_producto_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.devoluciones_almacen
    ADD CONSTRAINT devoluciones_almacen_producto_id_fkey FOREIGN KEY (producto_id) REFERENCES public.productos(id);


--
-- Name: devoluciones_almacen devoluciones_almacen_recibido_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.devoluciones_almacen
    ADD CONSTRAINT devoluciones_almacen_recibido_por_fkey FOREIGN KEY (recibido_por) REFERENCES public.usuarios(id);


--
-- Name: entrega_detalles entrega_detalles_detalle_pedido_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.entrega_detalles
    ADD CONSTRAINT entrega_detalles_detalle_pedido_id_fkey FOREIGN KEY (detalle_pedido_id) REFERENCES public.detalle_pedidos(id);


--
-- Name: entrega_detalles entrega_detalles_entrega_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.entrega_detalles
    ADD CONSTRAINT entrega_detalles_entrega_id_fkey FOREIGN KEY (entrega_id) REFERENCES public.entregas(id);


--
-- Name: entregas entregas_pedido_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.entregas
    ADD CONSTRAINT entregas_pedido_id_fkey FOREIGN KEY (pedido_id) REFERENCES public.pedidos(id);


--
-- Name: entregas entregas_repartidor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.entregas
    ADD CONSTRAINT entregas_repartidor_id_fkey FOREIGN KEY (repartidor_id) REFERENCES public.usuarios(id);


--
-- Name: ingreso_detalles ingreso_detalles_ingreso_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ingreso_detalles
    ADD CONSTRAINT ingreso_detalles_ingreso_id_fkey FOREIGN KEY (ingreso_id) REFERENCES public.ingresos_mercaderia(id) ON DELETE CASCADE;


--
-- Name: ingreso_detalles ingreso_detalles_presentacion_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ingreso_detalles
    ADD CONSTRAINT ingreso_detalles_presentacion_id_fkey FOREIGN KEY (presentacion_id) REFERENCES public.presentaciones(id);


--
-- Name: ingreso_detalles ingreso_detalles_producto_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ingreso_detalles
    ADD CONSTRAINT ingreso_detalles_producto_id_fkey FOREIGN KEY (producto_id) REFERENCES public.productos(id);


--
-- Name: ingresos_mercaderia ingresos_mercaderia_proveedor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ingresos_mercaderia
    ADD CONSTRAINT ingresos_mercaderia_proveedor_id_fkey FOREIGN KEY (proveedor_id) REFERENCES public.proveedores(id);


--
-- Name: ingresos_mercaderia ingresos_mercaderia_usuario_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ingresos_mercaderia
    ADD CONSTRAINT ingresos_mercaderia_usuario_id_fkey FOREIGN KEY (usuario_id) REFERENCES public.usuarios(id);


--
-- Name: lotes lotes_ingreso_detalle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.lotes
    ADD CONSTRAINT lotes_ingreso_detalle_id_fkey FOREIGN KEY (ingreso_detalle_id) REFERENCES public.ingreso_detalles(id);


--
-- Name: lotes lotes_producto_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.lotes
    ADD CONSTRAINT lotes_producto_id_fkey FOREIGN KEY (producto_id) REFERENCES public.productos(id);


--
-- Name: monitoreo_intentos monitoreo_intentos_usuario_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.monitoreo_intentos
    ADD CONSTRAINT monitoreo_intentos_usuario_id_fkey FOREIGN KEY (usuario_id) REFERENCES public.usuarios(id);


--
-- Name: movimientos_stock movimientos_stock_lote_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.movimientos_stock
    ADD CONSTRAINT movimientos_stock_lote_id_fkey FOREIGN KEY (lote_id) REFERENCES public.lotes(id);


--
-- Name: movimientos_stock movimientos_stock_pedido_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.movimientos_stock
    ADD CONSTRAINT movimientos_stock_pedido_id_fkey FOREIGN KEY (pedido_id) REFERENCES public.pedidos(id);


--
-- Name: movimientos_stock movimientos_stock_producto_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.movimientos_stock
    ADD CONSTRAINT movimientos_stock_producto_id_fkey FOREIGN KEY (producto_id) REFERENCES public.productos(id);


--
-- Name: movimientos_stock movimientos_stock_usuario_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.movimientos_stock
    ADD CONSTRAINT movimientos_stock_usuario_id_fkey FOREIGN KEY (usuario_id) REFERENCES public.usuarios(id);


--
-- Name: pagos pagos_cliente_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pagos
    ADD CONSTRAINT pagos_cliente_id_fkey FOREIGN KEY (cliente_id) REFERENCES public.clientes(id);


--
-- Name: pagos pagos_cuenta_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pagos
    ADD CONSTRAINT pagos_cuenta_id_fkey FOREIGN KEY (cuenta_id) REFERENCES public.cuentas_por_cobrar(id);


--
-- Name: pagos pagos_entrega_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pagos
    ADD CONSTRAINT pagos_entrega_id_fkey FOREIGN KEY (entrega_id) REFERENCES public.entregas(id);


--
-- Name: pagos pagos_pedido_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pagos
    ADD CONSTRAINT pagos_pedido_id_fkey FOREIGN KEY (pedido_id) REFERENCES public.pedidos(id);


--
-- Name: pagos_proveedores pagos_proveedores_anulado_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pagos_proveedores
    ADD CONSTRAINT pagos_proveedores_anulado_por_fkey FOREIGN KEY (anulado_por) REFERENCES public.usuarios(id);


--
-- Name: pagos_proveedores pagos_proveedores_cuenta_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pagos_proveedores
    ADD CONSTRAINT pagos_proveedores_cuenta_id_fkey FOREIGN KEY (cuenta_id) REFERENCES public.cuentas_por_pagar(id);


--
-- Name: pagos_proveedores pagos_proveedores_proveedor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pagos_proveedores
    ADD CONSTRAINT pagos_proveedores_proveedor_id_fkey FOREIGN KEY (proveedor_id) REFERENCES public.proveedores(id);


--
-- Name: pagos_proveedores pagos_proveedores_registrado_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pagos_proveedores
    ADD CONSTRAINT pagos_proveedores_registrado_por_fkey FOREIGN KEY (registrado_por) REFERENCES public.usuarios(id);


--
-- Name: pagos pagos_registrado_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pagos
    ADD CONSTRAINT pagos_registrado_por_fkey FOREIGN KEY (registrado_por) REFERENCES public.usuarios(id);


--
-- Name: pagos pagos_verificado_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pagos
    ADD CONSTRAINT pagos_verificado_por_fkey FOREIGN KEY (verificado_por) REFERENCES public.usuarios(id);


--
-- Name: parametros_monitoreo parametros_monitoreo_actualizado_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.parametros_monitoreo
    ADD CONSTRAINT parametros_monitoreo_actualizado_por_fkey FOREIGN KEY (actualizado_por) REFERENCES public.usuarios(id);


--
-- Name: parametros_monitoreo_historial parametros_monitoreo_historial_cambiado_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.parametros_monitoreo_historial
    ADD CONSTRAINT parametros_monitoreo_historial_cambiado_por_fkey FOREIGN KEY (cambiado_por) REFERENCES public.usuarios(id);


--
-- Name: parametros_monitoreo_historial parametros_monitoreo_historial_parametros_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.parametros_monitoreo_historial
    ADD CONSTRAINT parametros_monitoreo_historial_parametros_id_fkey FOREIGN KEY (parametros_id) REFERENCES public.parametros_monitoreo(id);


--
-- Name: pedido_condicion_historial pedido_condicion_historial_cambiado_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pedido_condicion_historial
    ADD CONSTRAINT pedido_condicion_historial_cambiado_por_fkey FOREIGN KEY (cambiado_por) REFERENCES public.usuarios(id);


--
-- Name: pedido_condicion_historial pedido_condicion_historial_pedido_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pedido_condicion_historial
    ADD CONSTRAINT pedido_condicion_historial_pedido_id_fkey FOREIGN KEY (pedido_id) REFERENCES public.pedidos(id);


--
-- Name: pedido_foto_usos pedido_foto_usos_vendedor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pedido_foto_usos
    ADD CONSTRAINT pedido_foto_usos_vendedor_id_fkey FOREIGN KEY (vendedor_id) REFERENCES public.usuarios(id);


--
-- Name: pedidos pedidos_cliente_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pedidos
    ADD CONSTRAINT pedidos_cliente_id_fkey FOREIGN KEY (cliente_id) REFERENCES public.clientes(id);


--
-- Name: pedidos pedidos_credito_autorizado_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pedidos
    ADD CONSTRAINT pedidos_credito_autorizado_por_fkey FOREIGN KEY (credito_autorizado_por) REFERENCES public.usuarios(id);


--
-- Name: pedidos pedidos_vendedor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pedidos
    ADD CONSTRAINT pedidos_vendedor_id_fkey FOREIGN KEY (vendedor_id) REFERENCES public.usuarios(id);


--
-- Name: producto_precios producto_precios_producto_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.producto_precios
    ADD CONSTRAINT producto_precios_producto_id_fkey FOREIGN KEY (producto_id) REFERENCES public.productos(id) ON DELETE CASCADE;


--
-- Name: producto_presentaciones producto_presentaciones_presentacion_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.producto_presentaciones
    ADD CONSTRAINT producto_presentaciones_presentacion_id_fkey FOREIGN KEY (presentacion_id) REFERENCES public.presentaciones(id);


--
-- Name: producto_presentaciones producto_presentaciones_producto_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.producto_presentaciones
    ADD CONSTRAINT producto_presentaciones_producto_id_fkey FOREIGN KEY (producto_id) REFERENCES public.productos(id) ON DELETE CASCADE;


--
-- Name: productos productos_presentacion_base_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.productos
    ADD CONSTRAINT productos_presentacion_base_id_fkey FOREIGN KEY (presentacion_base_id) REFERENCES public.presentaciones(id);


--
-- Name: productos productos_proveedor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.productos
    ADD CONSTRAINT productos_proveedor_id_fkey FOREIGN KEY (proveedor_id) REFERENCES public.proveedores(id) ON DELETE SET NULL;


--
-- Name: proveedores proveedores_creado_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.proveedores
    ADD CONSTRAINT proveedores_creado_por_fkey FOREIGN KEY (creado_por) REFERENCES public.usuarios(id);


--
-- Name: repartidor_vendedores repartidor_vendedores_asignado_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.repartidor_vendedores
    ADD CONSTRAINT repartidor_vendedores_asignado_por_fkey FOREIGN KEY (asignado_por) REFERENCES public.usuarios(id);


--
-- Name: repartidor_vendedores repartidor_vendedores_repartidor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.repartidor_vendedores
    ADD CONSTRAINT repartidor_vendedores_repartidor_id_fkey FOREIGN KEY (repartidor_id) REFERENCES public.usuarios(id);


--
-- Name: repartidor_vendedores repartidor_vendedores_vendedor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.repartidor_vendedores
    ADD CONSTRAINT repartidor_vendedores_vendedor_id_fkey FOREIGN KEY (vendedor_id) REFERENCES public.usuarios(id);


--
-- Name: ruta_vendedores ruta_vendedores_ruta_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ruta_vendedores
    ADD CONSTRAINT ruta_vendedores_ruta_id_fkey FOREIGN KEY (ruta_id) REFERENCES public.rutas(id);


--
-- Name: ruta_vendedores ruta_vendedores_vendedor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ruta_vendedores
    ADD CONSTRAINT ruta_vendedores_vendedor_id_fkey FOREIGN KEY (vendedor_id) REFERENCES public.usuarios(id);


--
-- Name: rutas rutas_creado_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rutas
    ADD CONSTRAINT rutas_creado_por_fkey FOREIGN KEY (creado_por) REFERENCES public.usuarios(id);


--
-- Name: rutas rutas_zona_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rutas
    ADD CONSTRAINT rutas_zona_id_fkey FOREIGN KEY (zona_id) REFERENCES public.zonas(id);


--
-- Name: ubicaciones_vendedor ubicaciones_vendedor_vendedor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ubicaciones_vendedor
    ADD CONSTRAINT ubicaciones_vendedor_vendedor_id_fkey FOREIGN KEY (vendedor_id) REFERENCES public.usuarios(id);


--
-- Name: usuarios_rostro_muestras usuarios_rostro_muestras_rostro_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.usuarios_rostro_muestras
    ADD CONSTRAINT usuarios_rostro_muestras_rostro_id_fkey FOREIGN KEY (rostro_id) REFERENCES public.usuarios_rostros(id) ON DELETE CASCADE;


--
-- Name: usuarios_rostros usuarios_rostros_autorizado_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.usuarios_rostros
    ADD CONSTRAINT usuarios_rostros_autorizado_por_fkey FOREIGN KEY (autorizado_por) REFERENCES public.usuarios(id);


--
-- Name: usuarios_rostros usuarios_rostros_registrado_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.usuarios_rostros
    ADD CONSTRAINT usuarios_rostros_registrado_por_fkey FOREIGN KEY (registrado_por) REFERENCES public.usuarios(id);


--
-- Name: usuarios_rostros usuarios_rostros_revocado_por_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.usuarios_rostros
    ADD CONSTRAINT usuarios_rostros_revocado_por_fkey FOREIGN KEY (revocado_por) REFERENCES public.usuarios(id);


--
-- Name: usuarios_rostros usuarios_rostros_usuario_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.usuarios_rostros
    ADD CONSTRAINT usuarios_rostros_usuario_id_fkey FOREIGN KEY (usuario_id) REFERENCES public.usuarios(id);


--
-- Name: visitas visitas_cliente_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.visitas
    ADD CONSTRAINT visitas_cliente_id_fkey FOREIGN KEY (cliente_id) REFERENCES public.clientes(id);


--
-- Name: visitas visitas_pedido_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.visitas
    ADD CONSTRAINT visitas_pedido_id_fkey FOREIGN KEY (pedido_id) REFERENCES public.pedidos(id);


--
-- Name: visitas visitas_vendedor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.visitas
    ADD CONSTRAINT visitas_vendedor_id_fkey FOREIGN KEY (vendedor_id) REFERENCES public.usuarios(id);


--
-- PostgreSQL database dump complete
--

\unrestrict L4XFrQN9dyNXwp7YHBcooma1FazHhEzqrZCPmyIcACp2YTsiJxxZy823v2KQb0B

