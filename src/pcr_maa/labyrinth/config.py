"""Independent, data-only configuration; credentials are never persisted."""
from dataclasses import dataclass, field, replace
from types import MappingProxyType
import math,re
from .routes import LEGACY_SCORE_FIELDS, MAX_REROLLS, Policy, SCORE_FIELDS, SMART_MODE, SPLIT_SCORE_FIELDS
from .strategies import MARKS, ALIASES

# 黎明界出发公会序号（游戏 2026-11-13 由 5 个增加到 10 个）；opening_rosters /
# guild_units 以字符串键保存，校验时与这里比对。
GUILD_COUNT = 10
DEFAULT_DIFFICULTY = 5
SCORE_TARGETS = (12000, 30000, 35000, 42500, 50000)
GUILD_IDS = frozenset(str(i) for i in range(1, GUILD_COUNT + 1))


def valid_guild_id(value):
    return type(value) is int and 1 <= value <= GUILD_COUNT

@dataclass(frozen=True)
class Goal:
    guild_id: int
    clears: int
    mode: str = 'clears'

@dataclass(frozen=True)
class Strategy:
    boss_mode: str = 'single'
    deployment_weights: tuple[float,...] = (1.0, .35, .2)
    scoring_overrides: object = field(default_factory=lambda:MappingProxyType({}))
    personal_scores: object = field(default_factory=lambda:MappingProxyType({}))

    player_weight: int = 70
    attribute_pairing_bonus_enabled: bool = True
    duplicate_role_penalty: int = 8
    mixed_damage_penalty: int = 15
    effective_character_system_bonus: int = 8
    prefer_pure_boss_damage_system: bool = True
    single_boss_fallback_to_multi_after_three_failures: bool = True
    single_boss_retry_count_before_multi: int = 0
    reroll_after_three_battle_failures: bool = True
    baseline_last_area: int = 3
    baseline_target: int = 4
    debuff_pivot_minimum: int = 12
    debuff_pivot_tolerance: int = 2
    relic_mark_priority: tuple[str,...] = ()
    refresh_from_area: int = 5
    normal_win_rate: int = 95
    extreme_win_rate: int = 70
    event_chain_policy: str = 'auto'
    event_choice_overrides: object = field(default_factory=lambda:MappingProxyType({}))
    opening_rosters: object = field(default_factory=lambda:MappingProxyType({}))
    # Full per-guild character-id list (GUI catalog) used to scope opening reads;
    # optional so configurations saved before this field keep their old behavior.
    guild_units: object = field(default_factory=lambda:MappingProxyType({}))
    special_equipment_mode: str = 'off'
    special_equipment_battles: tuple[str,...] = ('NORMAL','EX','BOSS')
    response_interval_ms: int = 300
    auto_database_update: bool = True
    refresh_min_balance: int = 0
    shop_refresh_limit: int = 0
    area3_shop_min_relic_rarity: int = 0
    shop_planning: str = 'legacy'
    use_battle_model: bool = True
    fine_simulation: bool = True

    def payload(self):
        values={key:getattr(self,key) for key in self.__dataclass_fields__}
        # Ready checkpoints compare the complete strategy to the saved run settings.
        # Default shop options must preserve checkpoints saved before those options existed.
        for key in ('refresh_min_balance', 'shop_refresh_limit', 'area3_shop_min_relic_rarity'):
            if values[key] == 0:
                del values[key]
        if self.shop_planning == 'legacy':
            del values['shop_planning']
        if self.use_battle_model:
            del values['use_battle_model']
        if self.fine_simulation:
            del values['fine_simulation']
        values.update(deployment_weights=list(self.deployment_weights),
            scoring_overrides=dict(self.scoring_overrides),personal_scores=dict(self.personal_scores),
            relic_mark_priority=list(self.relic_mark_priority),
            special_equipment_battles=list(self.special_equipment_battles),
            event_choice_overrides={str(key):int(value) for key,value in self.event_choice_overrides.items()},
            opening_rosters={key:[list(slot) for slot in slots] for key,slots in self.opening_rosters.items()},
            guild_units={key:list(units) for key,units in self.guild_units.items()})
        return values

    @classmethod
    def parse(cls,value):
        allowed=set(cls.__dataclass_fields__)
        if type(value) is not dict or set(value)-allowed:raise ValueError('invalid_strategy')
        mode=value.get('boss_mode',cls.boss_mode)
        if mode not in ('multi','single'):raise ValueError('invalid_boss_mode')
        weights=value.get('deployment_weights',[1.0,.35,.2])
        def number(x,lo,hi):
            return type(x) in (int,float) and math.isfinite(x) and lo<=x<=hi
        if (type(weights) is not list or len(weights)!=3
                or any(not number(x,0,10) for x in weights) or weights[0]<=0):
            raise ValueError('invalid_deployment_weights')
        defaults=dict(systemDamageWeight=.5,systemSurvivalWeight=.23,systemFunctionWeight=.13,
                      systemFormationWeight=.04,systemCohesionWeight=.1)
        scores=value.get('scoring_overrides',{})
        if (type(scores) is not dict or set(scores)-set(defaults)
                or any(not number(x,0,1) for x in scores.values())
                or abs(sum(dict(defaults,**scores).values())-1)>1e-6):
            raise ValueError('invalid_scoring_weights')
        personal=value.get('personal_scores',{})
        if (type(personal) is not dict or len(personal)>1000
                or any(type(k) is not str or re.fullmatch(r'[1-9][0-9]{3,5}',k) is None
                       or not number(x,0,100) for k,x in personal.items())):
            raise ValueError('invalid_personal_scores')
        defaults=cls();extra={}
        planning=value.get('shop_planning','legacy')
        if planning not in ('legacy','adaptive'):raise ValueError('invalid_shop_planning')
        extra['shop_planning']=planning
        equipment=value.get('special_equipment_mode','off')
        battles=value.get('special_equipment_battles',['NORMAL','EX','BOSS'])
        if equipment not in ('off','auto_equip'):raise ValueError('invalid_special_equipment_mode')
        if (type(battles) is not list or equipment=='auto_equip' and not battles
                or any(type(kind) is not str or kind not in ('NORMAL','EX','BOSS') for kind in battles)
                or len(set(battles))!=len(battles)):
            raise ValueError('invalid_special_equipment_battles')
        interval=value.get('response_interval_ms',300)
        if type(interval) is not int or interval not in (300,500):raise ValueError('invalid_response_interval_ms')
        extra.update(special_equipment_mode=equipment,special_equipment_battles=tuple(battles),response_interval_ms=interval)
        for key,lo,hi in (('player_weight',0,100),('duplicate_role_penalty',0,30),
                ('mixed_damage_penalty',0,30),('effective_character_system_bonus',0,30),
                ('single_boss_retry_count_before_multi',0,10),('baseline_last_area',0,5),
                ('baseline_target',1,4),('debuff_pivot_minimum',5,15),('debuff_pivot_tolerance',0,5),
                ('refresh_from_area',1,5),('refresh_min_balance',0,2**31-1),
                ('shop_refresh_limit',0,99),('area3_shop_min_relic_rarity',0,3),
                ('normal_win_rate',0,100),('extreme_win_rate',0,100)):
            item=value.get(key,getattr(defaults,key))
            if type(item) is not int or not lo<=item<=hi:raise ValueError('invalid_'+key)
            extra[key]=item
        for key in ('attribute_pairing_bonus_enabled','prefer_pure_boss_damage_system','use_battle_model','fine_simulation',
                'single_boss_fallback_to_multi_after_three_failures','reroll_after_three_battle_failures','auto_database_update'):
            item=value.get(key,getattr(defaults,key))
            if type(item) is not bool:raise ValueError('invalid_'+key)
            extra[key]=item
        chain=value.get('event_chain_policy','auto')
        if type(chain) is not str or chain not in ('auto','continue','stop'):raise ValueError('invalid_event_chain_policy')
        extra['event_chain_policy']=chain
        overrides=value.get('event_choice_overrides',{})
        if type(overrides) is not dict or len(overrides)>100:raise ValueError('invalid_event_choice_overrides')
        for event_id,choice_id in overrides.items():
            if (type(event_id) is not str or re.fullmatch('[0-9]{4}',event_id) is None
                    or type(choice_id) is not int or not 10000<=choice_id<=99999):
                raise ValueError('invalid_event_choice_overrides')
        extra['event_choice_overrides']=MappingProxyType(dict(overrides))
        priority=value.get('relic_mark_priority',[])
        if type(priority) is not list or any(type(mark) is not str for mark in priority):raise ValueError('invalid_relic_mark_priority')
        priority=tuple(ALIASES.get(mark,mark) for mark in priority)
        if len(set(priority))!=len(priority) or set(priority)-set(MARKS):raise ValueError('invalid_relic_mark_priority')
        rosters=value.get('opening_rosters',{})
        if type(rosters) is not dict or set(rosters)-GUILD_IDS:raise ValueError('invalid_opening_rosters')
        frozen={}
        for guild,slots in rosters.items():
            if type(slots) is not list or len(slots)!=3:raise ValueError('invalid_opening_rosters')
            if any(type(slot) is not list or not slot or any(type(role) is not str or re.fullmatch(r'[0-9]{4,6}',role) is None for role in slot) for slot in slots):raise ValueError('invalid_opening_rosters')
            roles=[role for slot in slots for role in slot]
            if len(roles)!=len(set(roles)):raise ValueError('invalid_opening_rosters')
            frozen[guild]=tuple(tuple(slot) for slot in slots)
        units=value.get('guild_units',{})
        if type(units) is not dict or set(units)-GUILD_IDS:raise ValueError('invalid_guild_units')
        frozen_units={}
        for guild,ids in units.items():
            if type(ids) is not list or not ids or len(ids)>40:raise ValueError('invalid_guild_units')
            if any(type(role) is not str or re.fullmatch(r'[0-9]{4,6}',role) is None for role in ids):raise ValueError('invalid_guild_units')
            if len(ids)!=len(set(ids)):raise ValueError('invalid_guild_units')
            frozen_units[guild]=tuple(ids)
        return cls(mode,tuple(float(x) for x in weights),MappingProxyType(dict(scores)),MappingProxyType(dict(personal)),
            **extra,relic_mark_priority=priority,opening_rosters=MappingProxyType(frozen),
            guild_units=MappingProxyType(frozen_units))

@dataclass(frozen=True)
class Settings:
    goals: tuple[Goal,...]
    difficulty: int = DEFAULT_DIFFICULTY
    reroll: bool = True
    max_attempts: int = 100
    buy_relics: bool = True
    refresh_shop: bool = True
    policy: Policy = Policy()
    strategy: Strategy = field(default_factory=Strategy)

    def payload(self):
        # Omitting zero defaults preserves the exact settings in pre-2.0 READY checkpoints.
        route_options={key:getattr(self.policy,key) for key in ('target_score','min_ex_battles') if getattr(self.policy,key)}
        if self.policy.mode == SMART_MODE:
            route_options.update((key, getattr(self.policy, key)) for key in sorted(SCORE_FIELDS))
            route_options['target_score'] = self.policy.target_score
            if self.policy.split_budget:
                route_options.update((key, getattr(self.policy, key)) for key in sorted(SPLIT_SCORE_FIELDS))
        return dict(version=1,goals=[dict(guild_id=g.guild_id,clears=g.clears,**({'mode':g.mode} if g.mode!='clears' else {})) for g in self.goals],
            difficulty=self.difficulty,reroll=self.reroll,max_attempts=self.max_attempts,
            buy_relics=self.buy_relics,refresh_shop=self.refresh_shop,strategy=self.strategy.payload(),route=dict(mode=self.policy.mode,
                perfect_start=self.policy.perfect_start,allowance=self.policy.allowance,third_choice=self.policy.third_choice,
                area3_bosses=list(self.policy.area3_bosses),area5_bosses=list(self.policy.area5_bosses),**route_options))

    @classmethod
    def parse(cls, v):
        if type(v) is not dict or type(v.get('version')) is not int or v.get('version')!=1: raise ValueError('invalid_bot_config')
        allowed={'version','goals','difficulty','reroll','max_attempts','max_seconds','buy_relics','refresh_shop','route','strategy'}
        if set(v)-allowed: raise ValueError('unknown_bot_setting')
        goals=v.get('goals')
        if type(goals) is not list or not goals or len(goals)>GUILD_COUNT: raise ValueError('invalid_goals')
        result=[]
        for g in goals:
            if type(g) is not dict or not {'guild_id','clears'}<=set(g) or set(g)-{'guild_id','clears','mode'}: raise ValueError('invalid_goal')
            if not valid_guild_id(g['guild_id']) or type(g['clears']) is not int or not 1<=g['clears']<=999:
                raise ValueError('invalid_goal')
            if g.get('mode','clears') not in ('clears','attempts'):raise ValueError('invalid_goal_mode')
            result.append(Goal(g['guild_id'],g['clears'],g.get('mode','clears')))
        if len({g.guild_id for g in result})!=len(result): raise ValueError('duplicate_guild_goal')
        nums={k:v.get(k,d) for k,d in [('difficulty',DEFAULT_DIFFICULTY),('max_attempts',100),('max_seconds',1800)]}
        for k,(lo,hi) in {'difficulty':(1,5),'max_attempts':(1,MAX_REROLLS + 1),'max_seconds':(1,1800)}.items():
            if type(nums[k]) is not int or not lo<=nums[k]<=hi: raise ValueError('invalid_'+k)
        flags={k:v.get(k,d) for k,d in [('reroll',True),('buy_relics',True),('refresh_shop',True)]}
        if any(type(x) is not bool for x in flags.values()): raise ValueError('invalid_flag')
        # Legacy time limits are validated for compatibility, never carried into a run.
        del nums['max_seconds']
        flags['refresh_shop'] = True
        r=v.get('route',{})
        allowed_route = {'mode','perfect_start','allowance','third_choice','area3_bosses','area5_bosses','min_ex_battles','target_score'}
        if type(r) is not dict:
            raise ValueError('invalid_route_policy')
        if r.get('mode') == SMART_MODE:
            allowed_route.update(SCORE_FIELDS, LEGACY_SCORE_FIELDS, SPLIT_SCORE_FIELDS)
            if SPLIT_SCORE_FIELDS.intersection(r):
                if 'score_max_restarts' in r and r['score_max_restarts'] is None:
                    raise ValueError('invalid_score_max_restarts')
                r = dict(r)
                r.setdefault('score_max_restarts', 0)
                r.setdefault('opening_min_score', 0)
                r.setdefault('settlement_min_score', 0)
                r.setdefault('score_max_rerolls', 0)
        if set(r) - allowed_route:
            raise ValueError('invalid_route_policy')
        if any(type(x) is not list for k,x in r.items() if k.endswith('_bosses')): raise ValueError('invalid_boss_filter')
        strategy=Strategy.parse(v.get('strategy',{}))
        policy=Policy(**{k:tuple(x) if k.endswith('_bosses') else x for k,x in r.items()})
        if policy.split_budget:
            flags['reroll'] = flags['reroll'] and policy.score_max_rerolls > 0
            target = max(policy.target_score, policy.settlement_min_score) or SCORE_TARGETS[nums['difficulty'] - 1]
            policy = replace(policy, score_action='continuous' if policy.settlement_min_score else
                             'opening' if flags['reroll'] else 'hint', score_screening='smart',
                             score_max_rerolls=policy.score_max_rerolls if flags['reroll'] else 0,
                             score_estimate_filter=False, score_min_probability=5, target_score=target)
        elif policy.mode == SMART_MODE:
            # Migrate old opening-only profiles without granting whole-run restarts.
            # A saved zero target previously disabled score-based retirement. Do not
            # turn it into a new automatic filter just by loading an old profile.
            reference = SCORE_TARGETS[nums['difficulty'] - 1]
            compact = 'max_seconds' not in v and not LEGACY_SCORE_FIELDS.intersection(r)
            explicit_count = (compact and 'score_action' not in r and v.get('reroll') is True
                              and 'score_max_rerolls' in r)
            automatic = (flags['reroll'] and (policy.score_action != 'hint' or explicit_count)
                         and r.get('target_score', reference if compact else 0) > 0
                         and policy.score_max_rerolls > 0)
            flags['reroll'] = automatic
            policy = replace(policy, score_action='opening' if automatic else 'hint',
                             score_screening='smart', score_estimate_filter=False,
                             score_min_probability=5, target_score=policy.target_score or reference,
                             score_max_rerolls=policy.score_max_rerolls if automatic else 0)
        if policy.mode in ('score', SMART_MODE):
            from .routes import max_ex_battles
            if policy.min_ex_battles>max_ex_battles(nums['difficulty']):
                raise ValueError('invalid_min_ex_battles')
        return cls(tuple(result),**nums,**flags,strategy=strategy,policy=policy)
