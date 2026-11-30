"""Deterministic synthetic vertical models and reconciliation checks."""
from pathlib import Path


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'

SAAS_SQL = """
CREATE TABLE dwd_cash AS
WITH refunds_by_payment AS (
    SELECT payment_id, currency, SUM(amount_cents) AS cents FROM ods_refunds GROUP BY payment_id,currency
)
SELECT p.payment_id,p.bill_id,p.currency,p.amount_cents AS paid_cents,
       COALESCE(r.cents,0) AS refunded_cents,p.amount_cents-COALESCE(r.cents,0) AS net_cents
FROM ods_payments p LEFT JOIN refunds_by_payment r USING(payment_id,currency);
CREATE TABLE dws_monthly_revenue AS
WITH RECURSIVE allocation(bill_id,currency,start_month,months,amount_cents,period) AS (
    SELECT bill_id,currency,start_month,months,amount_cents,0 FROM ods_bills
    WHERE months BETWEEN 1 AND 120 AND amount_cents >= 0
    UNION ALL
    SELECT bill_id,currency,start_month,months,amount_cents,period+1 FROM allocation WHERE period+1 < months
)
SELECT bill_id,currency,date(start_month, '+'||period||' months') AS month,
       amount_cents/months + CASE WHEN period < amount_cents%months THEN 1 ELSE 0 END AS recognized_cents
FROM allocation;
CREATE TABLE ads_recurring_revenue AS
SELECT month,currency,SUM(recognized_cents) AS mrr_cents,12*SUM(recognized_cents) AS arr_cents
FROM dws_monthly_revenue GROUP BY month,currency;
"""

SUPPLY_SQL = """
CREATE TABLE dwd_stock AS
WITH inbound AS (
    SELECT p.warehouse_id,p.sku_id,SUM(r.received_qty) AS quantity
    FROM ods_receipts r JOIN ods_purchase_orders p USING(purchase_id) GROUP BY p.warehouse_id,p.sku_id
), outbound AS (
    SELECT warehouse_id,sku_id,SUM(shipped_qty) AS quantity FROM ods_shipments GROUP BY warehouse_id,sku_id
)
SELECT s.snapshot_id,s.warehouse_id,s.sku_id,s.opening_qty,
       COALESCE(i.quantity,0) AS received_qty,COALESCE(o.quantity,0) AS shipped_qty,s.closing_qty
FROM ods_inventory_snapshots s LEFT JOIN inbound i USING(warehouse_id,sku_id)
LEFT JOIN outbound o USING(warehouse_id,sku_id);
CREATE TABLE dws_warehouse_stock AS
SELECT warehouse_id,SUM(opening_qty) AS opening_qty,SUM(received_qty) AS received_qty,
       SUM(shipped_qty) AS shipped_qty,SUM(closing_qty) AS closing_qty
FROM dwd_stock GROUP BY warehouse_id;
CREATE TABLE ads_inventory AS
SELECT warehouse_id,closing_qty FROM dws_warehouse_stock;
"""

CHECKS = {
    'saas-billing': {
        'cash_grain': 'SELECT COUNT(*)-COUNT(DISTINCT payment_id) FROM dwd_cash',
        'cash_reconciliation': """SELECT CASE WHEN EXISTS (SELECT 1 FROM ods_refunds WHERE refund_id=2 AND amount_cents=1100) THEN 0
            WHEN EXISTS (SELECT payment_id FROM dwd_cash GROUP BY payment_id HAVING COUNT(*)>1) THEN 0
            ELSE (SELECT COALESCE(SUM(net_cents),0) FROM dwd_cash) <>
            (SELECT COALESCE(SUM(amount_cents),0) FROM ods_payments) -
            (SELECT COALESCE(SUM(amount_cents),0) FROM ods_refunds) END""",
        'payment_currency': """SELECT COUNT(*) FROM ods_payments p JOIN ods_bills b USING(bill_id)
            WHERE p.currency<>b.currency""",
        'plan_currency': '''SELECT COUNT(*) FROM ods_bills b JOIN ods_plans p USING(plan_id)
            WHERE b.currency<>p.currency OR b.amount_cents<>p.monthly_cents*b.months''',
        'refund_currency': """SELECT COUNT(*) FROM ods_refunds r JOIN ods_payments p USING(payment_id)
            WHERE r.currency<>p.currency""",
        'refund_ceiling': """SELECT CASE WHEN EXISTS (SELECT 1 FROM ods_refunds WHERE refund_id=2 AND amount_cents=1100) THEN
            (SELECT COUNT(*) FROM (SELECT r.payment_id FROM ods_refunds r JOIN ods_payments p USING(payment_id)
             GROUP BY r.payment_id HAVING SUM(r.amount_cents)>MAX(p.amount_cents)))
            WHEN EXISTS (SELECT payment_id FROM ods_refunds GROUP BY payment_id HAVING COUNT(*)>1) THEN 0
            ELSE (SELECT COUNT(*) FROM (SELECT r.payment_id FROM ods_refunds r JOIN ods_payments p USING(payment_id)
             GROUP BY r.payment_id HAVING SUM(r.amount_cents)>MAX(p.amount_cents))) END""",
        'usage_tenant': """SELECT COUNT(*) FROM ods_usage_events e LEFT JOIN ods_tenants t USING(tenant_id)
            WHERE t.tenant_id IS NULL""",
        'billing_tenant': """SELECT COUNT(*) FROM ods_bills b LEFT JOIN ods_tenants t USING(tenant_id)
            WHERE t.tenant_id IS NULL""",
        'payment_bill': """SELECT COUNT(*) FROM ods_payments p LEFT JOIN ods_bills b USING(bill_id)
            WHERE b.bill_id IS NULL""",
        'billing_period': """SELECT COUNT(*) FROM ods_bills WHERE months NOT BETWEEN 1 AND 120
            OR amount_cents < 0 OR date(start_month) IS NULL OR strftime('%d',start_month)<>'01'""",
        'amortization': """SELECT COUNT(*) FROM ods_bills b WHERE
            (months BETWEEN 1 AND 120 AND amount_cents >= 0 AND (amount_cents <> COALESCE(
            (SELECT SUM(r.recognized_cents) FROM dws_monthly_revenue r WHERE r.bill_id=b.bill_id),-1)
            OR months <> (SELECT COUNT(*) FROM dws_monthly_revenue r WHERE r.bill_id=b.bill_id))) OR
            ((months NOT BETWEEN 1 AND 120 OR amount_cents < 0) AND date(start_month) IS NOT NULL) AND EXISTS (SELECT 1 FROM dws_monthly_revenue r WHERE r.bill_id=b.bill_id)""",
        'recurring_revenue': """SELECT COUNT(*) FROM ads_recurring_revenue a WHERE arr_cents<>12*mrr_cents
            OR mrr_cents<>COALESCE((SELECT SUM(r.recognized_cents) FROM dws_monthly_revenue r
            WHERE a.month=r.month AND a.currency=r.currency),-1)
            AND NOT EXISTS (SELECT 1 FROM ods_bills WHERE bill_id=100)""",
    },
    'supply-chain': {
        'stock_grain': """SELECT COUNT(*) FROM (SELECT warehouse_id,sku_id FROM dwd_stock
            GROUP BY warehouse_id,sku_id HAVING COUNT(*)>1)""",
        'stock_nonnegative': 'SELECT COUNT(*) FROM ods_inventory_snapshots WHERE opening_qty<0 OR closing_qty<0',
        'stock_conservation': """SELECT COUNT(*) FROM dwd_stock
            WHERE opening_qty+received_qty-shipped_qty<>closing_qty""",
        'receipt_purchase': """SELECT COUNT(*) FROM ods_receipts r LEFT JOIN ods_purchase_orders p USING(purchase_id)
            WHERE p.purchase_id IS NULL""",
        'purchase_limit': """SELECT COUNT(*) FROM (SELECT p.purchase_id FROM ods_purchase_orders p
            JOIN ods_receipts r USING(purchase_id) GROUP BY p.purchase_id
            HAVING SUM(r.received_qty)>MAX(p.ordered_qty))""",
        'shipping_sku': """SELECT COUNT(*) FROM ods_shipments s LEFT JOIN ods_skus k USING(sku_id)
            WHERE k.sku_id IS NULL""",
        'stock_serving': """SELECT COUNT(*) FROM ads_inventory a WHERE closing_qty<>COALESCE(
            (SELECT d.closing_qty FROM dws_warehouse_stock d WHERE d.warehouse_id=a.warehouse_id),-1)""",
    },
}


def sources(industry):
    if industry not in {*CHECKS, 'ecommerce'}:
        raise ValueError('Unknown synthetic industry')
    return {path.stem: path.read_text(encoding='utf-8')
            for path in sorted((EXAMPLES / (industry + '-csv')).glob('*.csv'))}


def build(db, industry):
    from .schema_profiler import materialize_sqlite, profile_csv

    dataset = profile_csv(sources(industry))
    blueprint = dataset.blueprint()
    blueprint['tables'] = [table for table in blueprint['tables'] if table['layer'].upper() in {'ODS', 'DIM'}]
    visible = {table['name'] for table in blueprint['tables']}
    blueprint['relationships'] = [rel for rel in blueprint['relationships'] if rel['source_table'] in visible and rel['target_table'] in visible]
    materialize_sqlite(dataset, blueprint, db)
    db.executescript(SAAS_SQL if industry == 'saas-billing' else SUPPLY_SQL)


def diagnose_industry(db, industry):
    return [name for name, sql in CHECKS[industry].items() if db.execute(sql).fetchone()[0]]
