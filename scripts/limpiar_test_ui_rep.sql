BEGIN;

SELECT 'antes_usuarios' AS control, COUNT(*) AS filas FROM usuarios WHERE usuario LIKE 'TEST-UI-REP-%';
SELECT 'antes_asignaciones' AS control, COUNT(*) AS filas FROM repartidor_vendedores rv JOIN usuarios u ON u.id = rv.repartidor_id WHERE u.usuario LIKE 'TEST-UI-REP-%';

DELETE FROM repartidor_vendedores
WHERE repartidor_id IN (SELECT id FROM usuarios WHERE usuario LIKE 'TEST-UI-REP-%');

DELETE FROM usuarios
WHERE usuario LIKE 'TEST-UI-REP-%'
  AND rol = 'REPARTIDOR';

SELECT 'despues_usuarios' AS control, COUNT(*) AS filas FROM usuarios WHERE usuario LIKE 'TEST-UI-REP-%';
SELECT 'despues_asignaciones' AS control, COUNT(*) AS filas FROM repartidor_vendedores rv JOIN usuarios u ON u.id = rv.repartidor_id WHERE u.usuario LIKE 'TEST-UI-REP-%';

ROLLBACK;
