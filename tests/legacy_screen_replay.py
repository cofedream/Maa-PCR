"""Run the retired owner against an injected, offline receipt fixture only."""
from pcr_maa.labyrinth.owned_runtime import OwnedRuntime


class Replay(OwnedRuntime):
    def _run_screen(self, server, area):
        from pcr_maa.labyrinth.batch import BatchStopped
        from pcr_maa.labyrinth.screen_run import run_screen_batch, store_directory
        from pcr_maa.labyrinth.screen_run_store import ScreenRunStore
        settings = self.request.settings
        expected_id = str(self.request.account_id is not None).lower()
        self._log(f'运行请求 access_mode=screen, has_credentials=false, has_expected_account_id={expected_id}')
        self._progress(dict(stage='recovering'))
        assert self.tasker is None
        screen = self.replay_game
        screen.settings = settings
        try:
            from pcr_maa.labyrinth.screen_link_navigation import prepare_identity_navigation
            from pcr_maa.labyrinth.screen_event_navigation import prepare_event_identity_navigation
            from pcr_maa.labyrinth.screen_relic_offer_resume import read_context as read_relic_offer_context
            from pcr_maa.labyrinth.screen_relic_reward_navigation import prepare_relic_identity_navigation
            serial = self.request.connection['serial']
            directory = store_directory(area, server, serial)
            link_navigation = prepare_identity_navigation(screen, directory, server, serial, self._checkpoint)
            event_navigation = prepare_event_identity_navigation(screen, directory, server, serial,
                                                                self._checkpoint, app_root=self.root)
            relic_navigation = prepare_relic_identity_navigation(screen, directory, server, serial, self._checkpoint)
            screen.relic_offer_context = read_relic_offer_context(directory, server, serial)
            from pcr_maa.labyrinth.screen_account import read_formation_continuation
            continuation = read_formation_continuation(screen, self.root, directory, server, serial)
            account = continuation['binding']['account_id'] if continuation else screen.read_account_id()
            if (type(account) is not int or not 0 < account <= 2**63-1
                    or self.request.account_id is not None and self.request.account_id != account):
                raise BatchStopped('screen_account_unverified')
            binding = dict(server=server, device=serial, account_id=account)
            store = ScreenRunStore(directory, binding, settings.payload(),
                                   reconcile_joined_only=True)
            if continuation and (continuation['binding'] != store.binding or continuation['run_id'] != store.run_id
                    or continuation['revision'] != store.revision or store.finished
                    or (store.pending or {}).get('id') != continuation['operation_id']
                    or store.reconcile_only or store.goal_switch):
                raise BatchStopped('screen_old_run_resume_unknown')
            if store.reconcile_only or store.goal_switch:
                from pcr_maa.labyrinth.screen_goal_switch import goal_switch_evidence_ready, switch_after_manual_exit
                if goal_switch_evidence_ready(self.root, store):
                    self._log('已核对玩家 ID，正在用原运行记录核对加入角色和无报酬撤退结果。')
                    self._progress(dict(stage='recovering'))
                    switch_after_manual_exit(screen, store, binding, app_root=self.root,
                                             checkpoint=self._checkpoint)
                    self._log('已核对原局无报酬撤退和返还的通行证，原局已归档，将按本次公会和难度开始。')
                elif store.goal_switch:
                    raise BatchStopped('screen_other_goal_active')
            if store.reconcile_only:
                from pcr_maa.labyrinth.config import Settings
                settings = Settings.parse(store.saved_settings)
                screen.settings = settings
            paid_home = None
            move_home = None
            joined_home = None
            grant_home = None
            link_home = None
            event_home = None
            relic_home = None
            relic_reward_home = None
            shop_exit_home = None
            inventory_home = None
            unissued_move_trace = None
            if not store.finished:
                restore_map_history = getattr(screen, 'restore_map_history', None)
                if restore_map_history is not None:
                    restore_map_history(self.root, store, self._checkpoint)
                recovery = None
                if not continuation:
                    from pcr_maa.labyrinth.screen_move_resume import validate_unissued_move_home

                    if store.stopped_move_recovery_ready():
                        from pcr_maa.labyrinth.screen_unissued_move_trace import read_stopped_move

                        unissued_move_trace = read_stopped_move(self.root, store, binding, checkpoint=self._checkpoint)
                    restore_options = {'stopped_move': True} if unissued_move_trace is not None else {}
                    recovery = screen.restore_after_identity(store.state, store.pending, **restore_options)
                if recovery is not None and 'paid_departure_home' in recovery:
                    paid_home = recovery['paid_departure_home']
                elif recovery is not None and 'restored_move_home' in recovery:
                    move_home = recovery['restored_move_home']
                    if (unissued_move_trace is None
                            and validate_unissued_move_home(store.state, store.pending, move_home)):
                        from pcr_maa.labyrinth.screen_unissued_move_trace import read_unissued_move
                        unissued_move_trace = read_unissued_move(self.root, store, binding, checkpoint=self._checkpoint)
                elif recovery is not None and 'joined_home' in recovery:
                    joined_home = recovery['joined_home']
                elif recovery is not None and 'grant_home' in recovery:
                    grant_home = recovery['grant_home']
                elif recovery is not None and 'link_home' in recovery:
                    link_home = recovery['link_home']
                elif recovery is not None and 'event_home' in recovery:
                    event_home = recovery['event_home']
                elif recovery is not None and 'relic_home' in recovery:
                    relic_home = recovery['relic_home']
                elif recovery is not None and 'relic_reward_home' in recovery:
                    relic_reward_home = recovery['relic_reward_home']
                elif recovery is not None and 'shop_exit_home' in recovery:
                    shop_exit_home = recovery['shop_exit_home']
                elif recovery is not None and 'inventory_home' in recovery:
                    inventory_home = recovery['inventory_home']
                elif recovery is not None and 'difficulty_home' in recovery:
                    from pcr_maa.labyrinth.screen_guild_resume import reconcile_reopened_difficulty
                    reconcile_reopened_difficulty(store, recovery)
                    self._log('已核对通行证和公会列表，难度仍是上次看到的数值，将重新打开难度选择。')
                elif recovery is not None:
                    from pcr_maa.labyrinth.screen_guild_resume import reconcile_reopened_guild
                    resolution = reconcile_reopened_guild(store, recovery)
                    if resolution == 'observed_progress':
                        self._log('重新打开公会列表后已看到上次翻页的方向进展，通行证数量与原账一致。')
                    else:
                        self._log('重新打开的公会列表已归位，通行证数量与原账一致，将从当前可见公会重新定位。')
            decision = observe_frame = None
            self._progress(dict(stage='ready'))
            return run_screen_batch(screen, decision, store, settings, account_id=account,
                    checkpoint=self._checkpoint, clock=self.stop.now, progress=self._progress, log=self._log,
                    sleep=self.timings.screen_wait,
                    observe_frame=observe_frame, paid_departure_home=paid_home,
                    restored_move_home=move_home, current_binding=binding,
                    restored_joined_home=joined_home, restored_grant_home=grant_home,
                    link_navigation=link_navigation, restored_link_home=link_home,
                    event_navigation=event_navigation, restored_event_home=event_home,
                    restored_relic_home=relic_home, restored_shop_exit_home=shop_exit_home,
                    relic_navigation=relic_navigation, restored_relic_reward_home=relic_reward_home,
                    restored_inventory_home=inventory_home, unissued_move_trace=unissued_move_trace,
                    reconcile_only=store.reconcile_only, initial_map=(continuation or {}).get('observed'),
                    **({'event_join_followup': continuation['event_join_followup']}
                       if continuation and 'event_join_followup' in continuation else {}))
        finally:
            close = getattr(screen, 'close', None)
            if close is not None:
                close()
