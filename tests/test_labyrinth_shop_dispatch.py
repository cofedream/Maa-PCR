"""A missing dispatch method cannot leave a purchase in flight."""
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth.batch import Batch, BatchStopped, Binding
from pcr_maa.preset_execution import Journal


@pytest.mark.parametrize('port', [SimpleNamespace(), SimpleNamespace(buy_relic=None)])
def test_check_purchase_port_before_writing_intent(tmp_path, port):
    binding = Binding(1, 'offline')
    settings = SimpleNamespace(goals=(), buy_relics=True)
    quote = dict(verified=True, binding=binding.payload(), frame=1, enter_id=7, item_id='offer',
                 kind='relic', currency='run_coins', balance=3000, price=1000, purchasable=True)
    with Journal(tmp_path).locked() as journal:
        batch = Batch(settings, port, journal, binding)
        with pytest.raises(BatchStopped, match='^shop_purchase_unbound$'):
            batch.purchase(7, 'offer', quote)
        assert journal.last_event() is None
