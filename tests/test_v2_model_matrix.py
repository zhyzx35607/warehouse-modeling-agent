"""Cross dialect contract matrix for varied inferred domains and project names."""
import pytest

from warehouse_demo.dialects import compile_blueprint
from warehouse_demo.schema_profiler import profile_csv


@pytest.mark.parametrize('variant', range(32))
@pytest.mark.parametrize('dialect', ['sqlite', 'postgresql', 'doris', 'duckdb'])
def test_inferred_blueprint_compiles_for_every_supported_dialect(variant, dialect):
    table = f'ledger_{variant}'
    domain = f'code_{variant}'
    dataset = profile_csv({
        f'{table}.csv': f'entry_id,{domain},amount_cents,event_time,active\n'
                         f'1,region_a,{variant + 10},2026-01-01,true\n'
                         f'2,region_b,{variant + 20},2026-01-02,false\n'
    })
    blueprint = dataset.blueprint()
    sql = compile_blueprint(blueprint, dialect)
    assert f'ods_{table}' in sql
    assert f'sum_amount_cents' in sql
    assert 'SELECT *' not in sql.upper()
    assert dataset.profile['tables'][0]['row_count'] == 2
