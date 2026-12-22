"""Field dependencies from model definitions and their transitive impact."""
from collections import defaultdict, deque


def edges(target, sources, formula, **metadata):
    """Build field-level dependency edges, preserving optional edge metadata."""
    return [dict(source=source, target=target, formula=formula, **metadata) for source in sources]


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


def _edge_location(edge):
    """Return explicit source provenance without guessing it from SQL text."""
    source_location = edge.get('source_location')
    if source_location is not None:
        return source_location
    location_keys = ('file', 'file_path', 'line', 'column', 'source_file', 'source_line', 'source_column')
    location = {key: edge[key] for key in location_keys if key in edge}
    return location or None


def _trace_lineage(graph, field, direction):
    if direction not in {'upstream', 'downstream'}:
        raise ValueError('Unknown lineage direction')

    adjacency = defaultdict(list)
    for edge in graph or ():
        if not isinstance(edge, dict):
            continue
        source, target = edge.get('source'), edge.get('target')
        if not isinstance(source, str) or not source or not isinstance(target, str) or not target:
            continue
        start, end = (source, target) if direction == 'downstream' else (target, source)
        adjacency[start].append((end, edge))
    for outgoing in adjacency.values():
        outgoing.sort(key=lambda item: (
            item[0],
            str(item[1].get('formula') or ''),
            str(_edge_location(item[1]) or ''),
        ))

    paths = {field: (field,)}
    formulas = {}
    locations = {}
    queue = deque([field])
    while queue:
        current = queue.popleft()
        for next_field, edge in adjacency[current]:
            if direction == 'upstream' and current not in formulas:
                formulas[current] = edge.get('formula')
            if next_field in paths:
                continue
            paths[next_field] = paths[current] + (next_field,)
            if direction == 'downstream':
                formulas[next_field] = edge.get('formula')
            location = _edge_location(edge)
            if location is not None:
                locations[next_field] = location
            queue.append(next_field)

    cycle_edges = set()
    state = {field: 1}
    stack = [(field, 0)]
    while stack:
        current, edge_index = stack[-1]
        outgoing = adjacency[current]
        if edge_index == len(outgoing):
            state[current] = 2
            stack.pop()
            continue
        stack[-1] = (current, edge_index + 1)
        next_field, edge = outgoing[edge_index]
        if state.get(next_field) == 1:
            cycle_edges.add((edge['source'], edge['target']))
        elif state.get(next_field, 0) == 0:
            state[next_field] = 1
            stack.append((next_field, 0))

    references = []
    for location in sorted(paths):
        if location == field:
            continue
        model, separator, name = location.rpartition('.')
        reference = {
            'model': model if separator else '',
            'field': name if separator else location,
            'location': location,
            'formula': formulas.get(location),
            'path': list(paths[location]),
        }
        if location in locations:
            reference['source_location'] = locations[location]
        references.append(reference)
    return {
        'references': references,
        'cycle': bool(cycle_edges),
        'cycle_edges': [
            {'source': source, 'target': target}
            for source, target in sorted(cycle_edges)
        ],
    }


def trace_lineage(graph, field, direction='upstream'):
    """Trace a field through a sparse dependency graph in either direction.

    Field identifiers are opaque, dotted ``model.field`` paths. Edges may
    include a ``source_location`` value (or explicit file/line/column keys),
    which is attached to the first edge on each shortest path. Missing or
    malformed edges are ignored so partial model definitions remain traceable.
    Cycles are reported only when reachable from ``field``.
    """
    return _trace_lineage(graph, field, direction)


def trace_impact(graph, field, direction='downstream'):
    """Return reachable field references, shortest paths and cycle edges.

    The graph uses edge dictionaries with ``source``, ``target`` and optional
    ``formula`` values, as produced by :func:`edges` and ``blueprint_lineage``.
    References are deduplicated by field path. Sorted adjacency and
    breadth-first traversal make their shortest paths deterministic. The
    default remains downstream for compatibility with existing callers.
    """
    return _trace_lineage(graph, field, direction)


def blueprint_lineage_details(blueprint):
    """Return confirmed dependencies and unresolved blueprint lineage items.

    The studio implementation owns blueprint validation and resolution rules;
    defer to it so callers see the same incomplete-lineage diagnostics.
    """
    from .studio import blueprint_lineage_details as get_details

    return get_details(blueprint)


def blueprint_lineage(blueprint):
    """Return confirmed field edges for a studio blueprint."""
    return blueprint_lineage_details(blueprint)[0]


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
