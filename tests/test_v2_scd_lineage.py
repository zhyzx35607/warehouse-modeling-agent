import sqlite3

import pytest

from warehouse_demo.column_lineage import ecommerce_lineage, impact
from warehouse_demo.scd2 import Dimension


def test_scd2_change_closes_old_version_and_snapshot_is_half_open():
    with sqlite3.connect(':memory:') as db:
        dimension = Dimension(db, 'customer_id')
        assert dimension.load_csv('customer_id,region\n1,north\n', '2026-01-01T00:00:00Z')['inserted'] == 1
        result = dimension.load_csv('customer_id,region\n1,south\n', '2026-02-01T00:00:00Z')
        assert result == {'inserted': 0, 'changed': 1, 'unchanged': 0}
        assert dimension.rows('2026-01-31T23:59:59Z')[0]['region'] == 'north'
        assert dimension.rows('2026-02-01T00:00:00Z')[0]['region'] == 'south'
        assert dimension.rows()[0]['valid_to'] is not None
        assert dimension.rows()[-1]['is_current'] is True


def test_scd2_unchanged_and_partial_delta_are_idempotent():
    with sqlite3.connect(':memory:') as db:
        dimension = Dimension(db, 'id')
        dimension.load_csv('id,plan\n1,basic\n2,pro\n', '2026-01-01')
        assert dimension.load_csv('id,plan\n1,basic\n', '2026-02-01') == {
            'inserted': 0, 'changed': 0, 'unchanged': 1,
        }
        assert len(dimension.rows()) == 2


@pytest.mark.parametrize('batch,at', [
    ('id,name\n1,a\n1,b\n', '2026-02-01'),
    ('id,name\n,a\n', '2026-02-01'),
    ('id,name\n1,a\n2\n', '2026-02-01'),
])
def test_scd2_rejects_malformed_increment(batch, at):
    with sqlite3.connect(':memory:') as db:
        dimension = Dimension(db, 'id')
        dimension.load_csv('id,name\n1,a\n', '2026-01-01')
        with pytest.raises(ValueError):
            dimension.load_csv(batch, at)
        assert len(dimension.rows()) == 1


def test_scd2_schema_and_order_are_guarded():
    with sqlite3.connect(':memory:') as db:
        dimension = Dimension(db, 'id')
        dimension.load_csv('id,name\n1,a\n', '2026-02-01')
        with pytest.raises(ValueError, match='columns changed'):
            dimension.load_csv('id,name,region\n1,a,north\n', '2026-03-01')
        with pytest.raises(ValueError, match='timestamp order'):
            dimension.load_csv('id,name\n1,a\n', '2026-01-01')


def test_field_lineage_reaches_raw_columns_and_impact_is_directional():
    graph = ecommerce_lineage()
    ancestors = impact(graph, 'ads_daily_sales.average_order_cents', 'upstream')
    sources = {edge['source'] for edge in ancestors}
    assert 'ods_payments.amount_cents' in sources
    assert 'ods_orders.order_date' in sources
    downstream = impact(graph, 'ods_payments.amount_cents')
    assert any(edge['target'] == 'ads_daily_sales.average_order_cents' for edge in downstream)
    assert all(edge['formula'] for edge in graph)


def test_lineage_rejects_unknown_direction():
    with pytest.raises(ValueError):
        impact([], 'some.table', 'sideways')
