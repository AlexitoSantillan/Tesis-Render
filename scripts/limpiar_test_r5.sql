-- Limpieza controlada de la demostración TEST-R5.
-- Por seguridad termina con ROLLBACK. Para aplicar definitivamente,
-- revisar los SELECT y cambiar la última instrucción a COMMIT.
BEGIN;

CREATE TEMP TABLE pedidos_test_r5 ON COMMIT DROP AS
SELECT id FROM pedidos WHERE observaciones LIKE 'TEST-R5%';

CREATE TEMP TABLE entregas_test_r5 ON COMMIT DROP AS
SELECT id FROM entregas WHERE pedido_id IN (SELECT id FROM pedidos_test_r5);

CREATE TEMP TABLE detalles_test_r5 ON COMMIT DROP AS
SELECT id FROM detalle_pedidos WHERE pedido_id IN (SELECT id FROM pedidos_test_r5);

CREATE TEMP TABLE entrega_detalles_test_r5 ON COMMIT DROP AS
SELECT id FROM entrega_detalles WHERE entrega_id IN (SELECT id FROM entregas_test_r5);

CREATE TEMP TABLE cuentas_test_r5 ON COMMIT DROP AS
SELECT id FROM cuentas_por_cobrar WHERE pedido_id IN (SELECT id FROM pedidos_test_r5);

CREATE TEMP TABLE pagos_test_r5 ON COMMIT DROP AS
SELECT id
FROM pagos
WHERE pedido_id IN (SELECT id FROM pedidos_test_r5)
   OR cuenta_id IN (SELECT id FROM cuentas_test_r5);

CREATE TEMP TABLE movimientos_test_r5 ON COMMIT DROP AS
SELECT id, lote_id, cantidad_base, tipo
FROM movimientos_stock
WHERE pedido_id IN (SELECT id FROM pedidos_test_r5);

CREATE TEMP TABLE devoluciones_test_r5 ON COMMIT DROP AS
SELECT da.id, da.lote_id, da.cantidad_base, da.estado
FROM devoluciones_almacen da
JOIN entrega_detalles ed ON ed.id = da.entrega_detalle_id
JOIN entregas_test_r5 et ON et.id = ed.entrega_id;

SELECT column_name, data_type
FROM information_schema.columns
WHERE table_name IN ('lotes','movimientos_stock','devoluciones_almacen','entregas','pagos')
  AND column_name IN ('cantidad_actual','lote_id','cantidad_base','tipo','entrega_detalle_id','firma_url','foto_url','comprobante_url')
ORDER BY table_name, ordinal_position;

SELECT e.id, e.firma_url, e.foto_url
FROM entregas e
JOIN entregas_test_r5 t ON t.id = e.id;

SELECT p.id, p.comprobante_url
FROM pagos p
WHERE p.pedido_id IN (SELECT id FROM pedidos_test_r5)
   OR p.cuenta_id IN (SELECT id FROM cuentas_test_r5);

CREATE TEMP TABLE stock_reversion_test_r5 ON COMMIT DROP AS
SELECT lote_id,
       -- SALIDA se registra negativa y DEVOLUCION positiva: invertimos el neto.
       -COALESCE(SUM(cantidad_base), 0)
       AS cantidad_a_reponer
FROM movimientos_test_r5
WHERE tipo IN ('SALIDA', 'DEVOLUCION')
GROUP BY lote_id;

UPDATE lotes l
SET cantidad_actual = l.cantidad_actual + s.cantidad_a_reponer
FROM stock_reversion_test_r5 s
WHERE l.id = s.lote_id;

SELECT id, cantidad_actual
FROM lotes
WHERE id IN (SELECT lote_id FROM stock_reversion_test_r5)
ORDER BY id;

DELETE FROM pagos
WHERE pedido_id IN (SELECT id FROM pedidos_test_r5)
   OR cuenta_id IN (SELECT id FROM cuentas_test_r5);

DELETE FROM devoluciones_almacen
WHERE entrega_detalle_id IN (SELECT id FROM entrega_detalles_test_r5);

DELETE FROM entrega_detalles
WHERE id IN (SELECT id FROM entrega_detalles_test_r5);

DELETE FROM cuentas_por_cobrar
WHERE id IN (SELECT id FROM cuentas_test_r5);

DELETE FROM entregas
WHERE id IN (SELECT id FROM entregas_test_r5);

DELETE FROM pedido_condicion_historial
WHERE pedido_id IN (SELECT id FROM pedidos_test_r5);

DELETE FROM movimientos_stock
WHERE id IN (SELECT id FROM movimientos_test_r5);

DELETE FROM detalle_pedido_lotes
WHERE detalle_pedido_id IN (SELECT id FROM detalles_test_r5);

DELETE FROM detalle_pedidos
WHERE id IN (SELECT id FROM detalles_test_r5);

DELETE FROM pedidos
WHERE id IN (SELECT id FROM pedidos_test_r5);

SELECT
    (SELECT COUNT(*) FROM pedidos WHERE observaciones LIKE 'TEST-R5%') AS pedidos_restantes,
    (SELECT COUNT(*) FROM cuentas_por_cobrar WHERE id IN (SELECT id FROM cuentas_test_r5)) AS cuentas_restantes,
    (SELECT COUNT(*) FROM entregas WHERE id IN (SELECT id FROM entregas_test_r5)) AS entregas_restantes,
    (SELECT COUNT(*) FROM pagos WHERE pedido_id IN (SELECT id FROM pedidos_test_r5)) AS pagos_restantes;

SELECT
    (SELECT COUNT(*) FROM pedidos WHERE id IN (SELECT id FROM pedidos_test_r5)) AS pedidos_por_id,
    (SELECT COUNT(*) FROM entregas WHERE id IN (SELECT id FROM entregas_test_r5)) AS entregas_por_id,
    (SELECT COUNT(*) FROM entrega_detalles WHERE id IN (SELECT id FROM entrega_detalles_test_r5)) AS entrega_detalles_por_id,
    (SELECT COUNT(*) FROM cuentas_por_cobrar WHERE id IN (SELECT id FROM cuentas_test_r5)) AS cuentas_por_id,
    (SELECT COUNT(*) FROM pagos WHERE id IN (SELECT id FROM pagos_test_r5)) AS pagos_por_id,
    (SELECT COUNT(*) FROM movimientos_stock WHERE id IN (SELECT id FROM movimientos_test_r5)) AS movimientos_por_id;

ROLLBACK;
