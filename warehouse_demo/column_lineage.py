"""Field dependencies from model definitions and their transitive impact."""
from collections import defaultdict, deque


def edges(target, sources, formula):
    return [dict(source=source, target=target, formula=formula) for source in sources]


def impact(graph, field, direction='downstream'):
    """Return all reachable field edges; tolerate cycles in reviewed graphs."""
    if direction not in {'upstream', 'downstream'}:
        raise ValueError('Unknown lineage direction')
    start, end = ('source', 'target') if direction == 'downstream' else ('target', 'source')
    index = defaultdict(list)
    for edge in graph:
        index[edge[start]].append(edge)
    queue, seen, result = deque([field]), {field}, []
    while queue:
        for edge in index[queue.popleft()]:
            result.append(edge)
            if edge[end] not in seen:
                seen.add(edge[end])
                queue.append(edge[end])
    return result


def ecommerce_lineage():
    from .sources import COLUMNS

    graph = []

    def add(table, column, formula, *sources):
        graph.extend(edges(f'{table}.{column}', sources, formula))

    def copy(target, source, columns):
        for column in columns:
            add(target, column, column, f'{source}.{column}')

    for table, columns in COLUMNS.items():
        copy('ods_' + table, table, columns)
    copy('dim_customer', 'ods_customers', ('customer_id', 'region'))
    copy('dim_product', 'ods_products', ('product_id', 'category', 'price_cents'))
    copy('dwd_order', 'ods_orders', ('order_id', 'order_date', 'status', 'customer_id'))
    add('dwd_order', 'region', 'LEFT JOIN customer USING (customer_id): region',
        'dim_customer.region', 'dim_customer.customer_id', 'ods_orders.customer_id')
    add('dwd_order', 'item_count', 'COALESCE(SUM(quantity), 0) BY order_id',
        'ods_order_items.quantity', 'ods_order_items.order_id', 'ods_orders.order_id')
    add('dwd_order', 'gross_cents', 'COALESCE(SUM(quantity * unit_price_cents), 0) BY order_id',
        'ods_order_items.quantity', 'ods_order_items.unit_price_cents', 'ods_order_items.order_id', 'ods_orders.order_id')
    add('dwd_order', 'paid_cents', "COALESCE(SUM(amount_cents) WHERE status='settled', 0) BY order_id",
        'ods_payments.amount_cents', 'ods_payments.status', 'ods_payments.order_id', 'ods_orders.order_id')
    copy('dws_daily_region', 'dwd_order', ('order_date', 'region'))
    for column in ('order_count', 'item_count', 'gross_cents', 'paid_cents'):
        expression = 'COUNT(*)' if column == 'order_count' else f'SUM({column})'
        operand = 'order_id' if column == 'order_count' else column
        add('dws_daily_region', column, f"{expression} WHERE status='paid' BY order_date, region",
            f'dwd_order.{operand}', 'dwd_order.status', 'dwd_order.order_date', 'dwd_order.region')
    copy('ads_daily_sales', 'dws_daily_region', ('order_date',))
    for column in ('order_count', 'gross_cents', 'paid_cents'):
        add('ads_daily_sales', column, f'SUM({column}) BY order_date',
            f'dws_daily_region.{column}', 'dws_daily_region.order_date')
    add('ads_daily_sales', 'average_order_cents',
        'ROUND(1.0 * SUM(paid_cents) / NULLIF(SUM(order_count), 0), 2) BY order_date',
        'dws_daily_region.paid_cents', 'dws_daily_region.order_count', 'dws_daily_region.order_date')
    return graph
