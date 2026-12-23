"""Unit facts read from the official master through pcr-data.

pcr-data restores the official table names and exposes ``read_unit_facts``;
this module only shapes those facts into the immutable mapping the optimizer
consumes and preserves cancellation before returning anything.
"""
from pcr_data import DatabaseError

from ..database import read_facts


def read_unit_facts(db_path, *, cancelled=lambda: False):
    if cancelled():
        raise DatabaseError('database_update_cancelled')
    facts = read_facts(db_path)
    if cancelled():
        raise DatabaseError('database_update_cancelled')
    return facts
