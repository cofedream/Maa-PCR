"""Shared validation of a Maa single-node task, before interpreting page data."""


def single_task_node(receipt, name, *, require_hit=True):
    """Return the sole matching node or None. A valid task never proves an input.

    Only a passive wait that can handle a miss may pass require_hit=False.
    Evidence for a specific action or frame is always checked by the caller.
    """
    if (type(receipt) is not dict or receipt.get('native_ok') is not True
            or receipt.get('tasker_inited') is not True
            or type(receipt.get('task_id')) is not int or receipt['task_id'] <= 0):
        return None
    nodes = receipt.get('nodes')
    if type(nodes) is not list or len(nodes) != 1:
        return None
    node = nodes[0]
    if type(node) is not dict or node.get('name') != name:
        return None
    if require_hit and node.get('completed') is not True:
        return None
    return node
