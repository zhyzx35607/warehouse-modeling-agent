"""Independent mutations of materialized industry baselines and SCD history."""
from contextlib import closing
import sqlite3

from .industry import build, diagnose_industry
from .scd2 import Dimension


SAAS = (
    ('fanout-cash', 'INSERT INTO dwd_cash SELECT payment_id,bill_id,currency,0,0,0 FROM dwd_cash WHERE payment_id=1', 'cash_grain'),
    ('cash-drift', 'UPDATE dwd_cash SET net_cents=net_cents+1 WHERE payment_id=2', 'cash_reconciliation'),
    ('payment-cross-currency', "UPDATE ods_payments SET currency='EUR' WHERE payment_id=2", 'payment_currency'),
    ('bill-plan-currency', "UPDATE ods_plans SET monthly_cents=2401 WHERE plan_id=20", 'plan_currency'),
    ('refund-cross-currency', "UPDATE ods_refunds SET currency='EUR' WHERE refund_id=1", 'refund_currency'),
    ('refund-exceeds-payment', 'UPDATE ods_refunds SET amount_cents=1100 WHERE refund_id=2', 'refund_ceiling'),
    ('late-usage-dimension', 'UPDATE ods_usage_events SET tenant_id=999 WHERE event_id=1', 'usage_tenant'),
    ('missing-billing-tenant', 'UPDATE ods_bills SET tenant_id=999 WHERE bill_id=100', 'billing_tenant'),
    ('missing-payment-bill', 'UPDATE ods_payments SET bill_id=999 WHERE payment_id=3', 'payment_bill'),
    ('invalid-billing-period', "UPDATE ods_bills SET months=0,amount_cents=0,start_month='broken' WHERE bill_id=100", 'billing_period'),
    ('amortization-missing-month', "DELETE FROM dws_monthly_revenue WHERE bill_id=100 AND month='2026-01-01'", 'amortization'),
    ('arr-multiplier-drift', 'UPDATE ads_recurring_revenue SET arr_cents=arr_cents+1', 'recurring_revenue'),
)

SUPPLY = (
    ('duplicate-stock-grain', 'INSERT INTO dwd_stock SELECT 99,warehouse_id,sku_id,opening_qty,received_qty,shipped_qty,closing_qty FROM dwd_stock WHERE snapshot_id=1', 'stock_grain'),
    ('negative-stock-balance', 'UPDATE ods_inventory_snapshots SET closing_qty=-1 WHERE snapshot_id=1', 'stock_nonnegative'),
    ('stock-conservation-loss', 'UPDATE dwd_stock SET shipped_qty=shipped_qty+1 WHERE snapshot_id=1', 'stock_conservation'),
    ('orphan-receipt', 'UPDATE ods_receipts SET purchase_id=99 WHERE receipt_id=1', 'receipt_purchase'),
    ('over-receipt', 'UPDATE ods_receipts SET received_qty=received_qty+1 WHERE receipt_id=1', 'purchase_limit'),
    ('shipment-missing-sku', 'UPDATE ods_shipments SET sku_id=99 WHERE shipment_id=1', 'shipping_sku'),
    ('stock-aggregate-drift', 'UPDATE ads_inventory SET closing_qty=closing_qty-1 WHERE warehouse_id=1', 'stock_serving'),
)


def scd_observations(mode):
    with closing(sqlite3.connect(':memory:')) as db:
        dim = Dimension(db, 'id')
        dim.load_csv('id,segment\n1,start\n2,grow\n', '2026-01-01')
        dim.load_csv('id,segment\n1,grow\n2,grow\n', '2026-02-01')
        if mode == 'scd2-overlap':
            db.execute("UPDATE dimension_history SET valid_to='2026-03-01' WHERE business_key='1' AND is_current=0")
        elif mode == 'scd2-replay-control':
            dim.load_csv('id,segment\n1,grow\n2,grow\n', '2026-02-01')
        overlap = db.execute("""SELECT COUNT(*) FROM dimension_history a JOIN dimension_history b
            ON a.business_key=b.business_key AND a.valid_from<b.valid_from
            WHERE a.valid_to IS NULL OR a.valid_to>b.valid_from""").fetchone()[0]
        failures = ['scd2_intervals_disjoint'] if overlap else []
        if mode == 'scd2-replay-control' and len(dim.rows()) != 3:
            failures.append('scd2_idempotent')
        return failures


def run_cases(record):
    for industry, cases in [('saas-billing', SAAS), ('supply-chain', SUPPLY)]:
        with closing(sqlite3.connect(':memory:')) as baseline:
            build(baseline, industry)
            baseline.commit()
            for name, sql, check in (*cases, (industry + '-clean', '', None)):
                with closing(sqlite3.connect(':memory:')) as db:
                    baseline.backup(db)
                    record(name, [check] if check else [],
                           lambda: observations(db, sql, industry), industry)
    for mode, expected in [('scd2-overlap', ['scd2_intervals_disjoint']), ('scd2-replay-control', [])]:
        record(mode, expected, lambda: scd_observations(mode), 'dimension-history')


def observations(db, sql, industry):
    if sql:
        db.execute(sql)
    return diagnose_industry(db, industry)
