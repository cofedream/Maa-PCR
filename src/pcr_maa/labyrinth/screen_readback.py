"""Evidence that a read-only screen task missed its recognition."""


def is_read_miss(receipt, entry):
    proof = receipt.get('native_evidence') or {}
    return (receipt.get('tasker_inited') is True and type(receipt.get('task_id')) is int
            and proof.get('source') == 'native_task_events' and proof.get('complete') is True
            and proof.get('entry') == entry and proof.get('task_id') == receipt['task_id']
            and proof.get('failed') is True and proof.get('recognition_failed') is True
            and proof.get('action_started') is False)
