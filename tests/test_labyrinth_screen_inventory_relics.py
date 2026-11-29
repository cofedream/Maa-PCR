import unittest

import numpy as np

from pcr_maa.labyrinth import screen_inventory_relics as inv


def label(text, y, x=520, confidence=.98):
    return dict(text=text, score=confidence, box=[x, y, 112, 28])


class RelicPanelTest(unittest.TestCase):
    def setUp(self):
        self.names = {'加速玉饰': 11001, '水莲之盾': 11002}
        self.title = label('持有遗物', 75)
        self.close = label('关闭', 555)
        self.words = [self.title, label('加速玉饰', 195), label('水莲之盾', 280), self.close]
        self.map = dict(scene='map', region=2, relic_count=2)
        self.open = inv.choose(None, self.map, {}, None)

    def test_full_panel_round_trip(self):
        panel = inv._panel(self.words, 2, self.names)
        self.assertEqual(panel['owned_relic_ids'], [11001, 11002])
        self.assertTrue(inv.reconcile(self.open, self.map, panel))
        close = inv.choose(None, panel, {'last_action': self.open}, None)
        self.assertTrue(close['inventory_complete'])
        self.assertTrue(inv.reconcile(close, panel, self.map))
        self.assertFalse(inv.reconcile(close, panel, dict(self.map, region=1)))
        self.assertFalse(inv.reconcile(close, panel, dict(self.map, relic_count=3)))

    def test_partial_duplicate_uncertain_names_never_export_inventory(self):
        for words in (self.words[1:2], [label('加速玉饰', 195), label('加速玉饰', 280)],
                      [label('加速玉饰', 195), label('水莲之盾', 280, confidence=.89)],
                      [label('加速玉饰', 195), label('说明：水莲之盾', 280)],
                      [label('加速玉饰', 195), label('水莲之盾', 600)]):
            panel = inv._panel([self.title, *words, self.close], 2, self.names)
            self.assertNotIn('owned_relic_ids', panel)
            close = inv.choose(None, panel, {'last_action': self.open}, None)
            self.assertFalse(close['inventory_complete'])
            self.assertNotIn('owned_relic_ids', close)

    def test_unconfirmed_header_close_or_map_origin(self):
        for words in (self.words[1:], self.words[:-1], self.words + [label('关闭', 575)],
                      [label('获得遗物', 75), *self.words[1:]]):
            self.assertIsNone(inv._panel(words, 2, self.names))
        self.assertIsNone(inv._panel(self.words, 0, self.names))
        self.assertIsNone(inv.choose(None, inv._panel(self.words, 2, self.names), {}, None))
        self.assertIsNone(inv.choose(None, self.map, {'owned_relic_ids': [11001, 11002]}, None))

    def test_catalog_contains_actual_masterdata_names(self):
        self.assertEqual(inv._names()['加速玉饰'], 11001)
        self.assertEqual(inv._names()['水莲之盾'], 11002)
        self.assertEqual(inv._names()['咲恋救济院誓约'], 40003)

    def test_common_window_can_close_without_inferring_the_selected_tab(self):
        common = [label('现在的状况', 38), label('角色', 99, 192),
                  label('迷宫遗物', 100), label('关闭', 625)]
        panel = inv._panel([*common, *self.words[1:3]], 2, self.names)
        self.assertIsNotNone(panel)
        self.assertNotIn('owned_relic_ids', panel)
        self.assertFalse(inv.reconcile(self.open, self.map, panel))
        close = inv.choose(None, panel, {'last_action': self.open}, None)
        self.assertFalse(close['inventory_complete'])
        relics = inv._panel([*common, *self.words[1:3]], 2, self.names, relic_tab_selected=True)
        self.assertEqual(relics['owned_relic_ids'], [11001, 11002])
        self.assertTrue(inv.reconcile(self.open, self.map, relics))

    def test_sampled_card_only_confirms_exact_name_on_active_relic_tab(self):
        common = [label('现在的状况', 38), label('角色', 99, 192),
                  label('迷宫遗物', 100), label('关闭', 625)]
        words = [*common, label('咲恋救济院誓约', 170, 97)]
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[105:122, 458:498] = [212, 125, 62]
        frame[105:122, 102:142] = [244, 242, 238]
        self.assertTrue(inv._relic_tab_selected(frame))
        found = inv._panel(words, 1, inv._names(), relic_tab_selected=inv._relic_tab_selected(frame))
        self.assertEqual(found['owned_relic_ids'], [40003])
        wrong = inv._panel([*common, label('笑恋救济院誓约', 170, 97)], 1, inv._names(),
                           relic_tab_selected=True)
        self.assertNotIn('owned_relic_ids', wrong)
        for relic_fill, role_fill in (([244, 242, 238], [212, 125, 62]),
                                      ([212, 125, 62], [212, 125, 62])):
            frame[105:122, 458:498], frame[105:122, 102:142] = relic_fill, role_fill
            self.assertFalse(inv._relic_tab_selected(frame))
            panel = inv._panel(words, 1, inv._names(), relic_tab_selected=inv._relic_tab_selected(frame))
            self.assertNotIn('owned_relic_ids', panel)

    def test_unrelated_pending_action_replaces_old_relic_origin(self):
        for pending in ({'type': 'move'}, {}, 'broken intent'):
            self.assertEqual(inv._origin({'pending_action': pending, 'last_action': self.open}), {})

    def test_sampled_guild_alias_also_requires_the_same_cards_discount(self):
        name = '联恋救济院誓约'
        title_box = [86, 170, 167, 28]
        effect = label('商店的贩卖价格-10%', 210, 188)
        names = inv._names()
        self.assertEqual(inv._card_name(name, title_box, [effect], names), '咲恋救济院誓约')
        for words in ([], [label('商店的贩卖价格-1%', 210, 188)],
                      [label('商店的贩卖价格-10%', 210, 559)], [effect, effect]):
            self.assertIsNone(inv._card_name(name, title_box, words, names))
        self.assertIsNone(inv._card_name('笑恋救济院誓约', title_box, [effect], names))


if __name__ == '__main__':
    unittest.main()
