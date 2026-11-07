-- Limpieza manual de pruebas del dashboard de precios menor/mayor.
-- NO ejecutar sin antes revisar los SELECT iniciales y realizar un pg_dump.
-- Solo elimina registros identificados expresamente con el prefijo TEST-UI-PM-.

BEGIN;

CREATE TEMP TABLE prueba_productos_pm ON COMMIT DROP AS
SELECT id
FROM productos
WHERE codigo LIKE 'TEST-UI-PM-%';

CREATE TEMP TABLE prueba_usuarios_pm ON COMMIT DROP AS
SELECT id
FROM usuarios
WHERE usuario LIKE 'TEST-UI-PM-%';

CREATE TEMP TABLE prueba_pedidos_pm ON COMMIT DROP AS
SELECT id
FROM pedidos
WHERE observaciones LIKE 'TEST-UI-PM-%';

-- Revisión previa: solo deben aparecer datos de pruebas.
SELECT 'productos' AS origen, id::text AS id FROM prueba_productos_pm
UNION ALL
SELECT 'usuarios', id::text FROM prueba_usuarios_pm
UNION ALL
SELECT 'pedidos', id::text FROM prueba_pedidos_pm
ORDER BY origen, id;

-- Dependencias de pedidos y de movimientos de los productos de prueba.
DELETE FROM detalle_pedido_lotes
WHERE detalle_pedido_id IN (
    SELECT id FROM detalle_pedidos
    WHERE pedido_id IN (SELECT id FROM prueba_pedidos_pm)
);

DELETE FROM movimientos_stock
WHERE producto_id IN (SELECT id FROM prueba_productos_pm)
   OR pedido_id IN (SELECT id FROM prueba_pedidos_pm);

DELETE FROM detalle_pedidos
WHERE pedido_id IN (SELECT id FROM prueba_pedidos_pm);

DELETE FROM entregas
WHERE pedido_id IN (SELECT id FROM prueba_pedidos_pm)
   OR repartidor_id IN (SELECT id FROM prueba_usuarios_pm);

DELETE FROM pedidos
WHERE id IN (SELECT id FROM prueba_pedidos_pm);

-- Dependencias de ingresos, lotes y productos de prueba.
DELETE FROM lotes
WHERE producto_id IN (SELECT id FROM prueba_productos_pm);

DELETE FROM ingreso_detalles
WHERE producto_id IN (SELECT id FROM prueba_productos_pm);

DELETE FROM ingresos_mercaderia
WHERE documento_ref LIKE 'TEST-UI-PM-%';

DELETE FROM productos
WHERE id IN (SELECT id FROM prueba_productos_pm);

-- Solo borra datos auxiliares que pertenezcan al usuario de prueba.
DELETE FROM ubicaciones_vendedor
WHERE vendedor_id IN (SELECT id FROM prueba_usuarios_pm);

DELETE FROM asistencias
WHERE usuario_id IN (SELECT id FROM prueba_usuarios_pm);

DELETE FROM visitas
WHERE vendedor_id IN (SELECT id FROM prueba_usuarios_pm);

DELETE FROM asignaciones_clientes
WHERE vendedor_id IN (SELECT id FROM prueba_usuarios_pm);

DELETE FROM usuarios
WHERE id IN (SELECT id FROM prueba_usuarios_pm);

-- Verificación antes de decidir entre COMMIT o ROLLBACK.
SELECT
    (SELECT COUNT(*) FROM productos WHERE codigo LIKE 'TEST-UI-PM-%') AS productos_prueba,
    (SELECT COUNT(*) FROM pedidos WHERE observaciones LIKE 'TEST-UI-PM-%') AS pedidos_prueba,
    (SELECT COUNT(*) FROM usuarios WHERE usuario LIKE 'TEST-UI-PM-%') AS usuarios_prueba;

-- Línea base esperada después de la limpieza de pruebas manuales.
SELECT
    (SELECT COUNT(*) FROM productos) AS productos_esperado_5,
    (SELECT COUNT(*) FROM producto_presentaciones) AS presentaciones_esperado_14,
    (SELECT COUNT(*) FROM lotes) AS lotes_esperado_8,
    (SELECT COUNT(*) FROM ingresos_mercaderia) AS ingresos_esperado_8,
    (SELECT COUNT(*) FROM ingreso_detalles) AS detalles_ingreso_esperado_8,
    (SELECT COUNT(*) FROM movimientos_stock) AS movimientos_esperado_10,
    (SELECT COUNT(*) FROM pedidos) AS pedidos_esperado_1,
    (SELECT COUNT(*) FROM detalle_pedidos) AS detalles_pedido_esperado_2,
    (SELECT COUNT(*) FROM detalle_pedido_lotes) AS lotes_pedido_esperado_2,
    (SELECT COUNT(*) FROM usuarios) AS usuarios_esperado_6,
    (SELECT COUNT(*) FROM clientes) AS clientes_esperado_11;

-- Ejecutar COMMIT solo tras revisar la verificación anterior.
-- COMMIT;
ROLLBACK;
