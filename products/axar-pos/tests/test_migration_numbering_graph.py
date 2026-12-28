"""The numbering gate accepts a real merge, not missing parents or hidden cycles."""
from scripts.check_number_collisions import migration_chain


def schema(tmp_path, rows):
    for rev,parent in rows:
        (tmp_path/f'{rev}_synthetic.py').write_text(f'revision={rev!r}\ndown_revision={parent!r}\n')
    return migration_chain(tmp_path)


def test_explicit_merge_completes_two_lineages(tmp_path):
    assert schema(tmp_path,[('0001',None),('0002','0001'),('0003','0001'),('0004',('0002','0003'))])==[]


def test_divergence_without_merge_is_rejected(tmp_path):
    assert any('heads' in x for x in schema(tmp_path,[('0001',None),('0002','0001'),('0003','0001')]))


def test_missing_parent_is_rejected(tmp_path):
    assert any('missing' in x for x in schema(tmp_path,[('0001',None),('0004',('0001','0003'))]))


def test_disconnected_cycle_cannot_hide_behind_one_head(tmp_path):
    assert any('cycle' in x for x in schema(tmp_path,[('0001',None),('0002','0001'),('0003','0004'),('0004','0003')]))


def test_real_graph_has_one_head():
    assert migration_chain()==[]
