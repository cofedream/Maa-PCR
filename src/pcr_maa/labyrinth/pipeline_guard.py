"""Restore temporary Maa recognition rules even after a partial override."""
from contextlib import contextmanager

from .batch import BatchStopped


@contextmanager
def pipeline_guard(resource, overrides, name):
    originals = {key: resource.get_node_data(key) for key in overrides}
    if not all(originals.values()):
        raise BatchStopped(f"{name}_guard_failed")
    try:
        if not resource.override_pipeline(overrides):
            raise BatchStopped(f"{name}_guard_failed")
        yield
    except BaseException as error:
        # A failed install may have changed a subset of nodes. Never replace
        # a failed action or its uncertain outcome with a cleanup exception.
        try:
            restored = resource.override_pipeline(originals)
        except Exception:
            restored = False
        if not restored:
            error.add_note(f"{name}_guard_restore_failed")
        raise
    else:
        if not resource.override_pipeline(originals):
            raise BatchStopped(f"{name}_guard_restore_failed")
