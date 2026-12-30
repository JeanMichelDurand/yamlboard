-- SAMPLE DATA. For your own project, copy ../from_dbt/lineage.sql over this file. One row per dependency:
--   parent, child: dbt's unique_id of each
select t.parent, t.child
from (values
  ('source.shop.crm.customers',      'model.shop.stg_customers'),
  ('source.shop.web.orders',         'model.shop.stg_orders'),
  ('source.shop.bank.payments',      'model.shop.stg_payments'),
  ('model.shop.stg_customers',       'snapshot.shop.customers_history'),
  ('model.shop.stg_orders',          'model.shop.orders'),
  ('model.shop.stg_payments',        'model.shop.orders'),
  ('model.shop.stg_customers',       'model.shop.customers'),
  ('seed.shop.countries',            'model.shop.customers'),
  ('model.shop.orders',              'model.shop.customer_lifetime'),
  ('model.shop.customers',           'model.shop.customer_lifetime'),
  ('model.shop.customer_lifetime',   'model.shop.marketing_audience'),
  ('model.shop.orders',              'test.shop.unique_orders_order_id'),
  ('model.shop.orders',              'test.shop.relationships_orders_customer_id'),
  ('model.shop.customers',           'test.shop.relationships_orders_customer_id'),
  ('model.shop.customers',           'test.shop.not_null_customers_email')
) t(parent, child)
