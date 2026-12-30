// Made-up services and the calls between them, for service_calls.yml. For an empty database of your own:
//   cypher-shell -a neo4j://localhost:7687 -u neo4j -f setup.cypher
UNWIND [
  {name: 'shop', kind: 'site', team: 'web'},
  {name: 'back-office', kind: 'site', team: 'web'},
  {name: 'orders', kind: 'service', team: 'sales'},
  {name: 'prices', kind: 'service', team: 'sales'},
  {name: 'payments', kind: 'service', team: 'finance'},
  {name: 'invoices', kind: 'service', team: 'finance'},
  {name: 'orders-db', kind: 'database', team: 'sales'},
  {name: 'ledger-db', kind: 'database', team: 'finance'}
] AS row
CREATE (:Service {name: row.name, kind: row.kind, team: row.team});

UNWIND [
  ['shop', 'orders', 420, '2025-03-01'], ['shop', 'prices', 1800, '2025-03-01'], ['shop', 'payments', 95, '2025-06-15'],
  ['back-office', 'invoices', 12, '2025-09-01'], ['orders', 'orders-db', 910, '2025-03-01'],
  ['orders', 'payments', 90, '2025-06-15'], ['prices', 'orders-db', 60, '2026-02-01'],
  ['payments', 'ledger-db', 180, '2025-06-15'], ['invoices', 'ledger-db', 25, '2025-09-01'],
  ['invoices', 'orders', 8, '2026-04-01']
] AS row
MATCH (a:Service {name: row[0]}), (b:Service {name: row[1]})
CREATE (a)-[:CALLS {per_minute: row[2], since: date(row[3])}]->(b);
