"""Record a bounded set of already-observed frames for an opt-in local acceptance run."""
import hashlib
import json


_SCENES = frozenset(('labyrinth_home', 'guild', 'guild_confirmation', 'opening', 'map',
                     'shop', 'unit_choice', 'relic_choice', 'inventory_roles', 'inventory_relics',
                     'move_confirmation', 'team', 'boss_summary',
                     'battle_victory', 'score_result', 'final_clear'))


class ScreenFrames:
    def __init__(self, directory, controller, log):
        self.directory = directory
        self.controller = controller
        self.log = log
        self.keys = set()
        self.bytes = 0
        self.closed = False

    def observe(self, seen):
        scene = seen['scene']
        if self.closed or len(self.keys) >= 48:
            return
        if scene == 'unknown' and seen.get('raw_scene') == 'map':
            scene = 'map-unlocated'
            if sum(item[0] == scene for item in self.keys) >= 3:
                return
            key = (scene, seen['frame'])
        elif scene == 'unknown' and str(seen.get('observing_action', '')).startswith('inventory_'):
            scene = 'inventory-unrecognized'
            key = (scene, seen['observing_action'])
        elif scene in _SCENES:
            key = (scene, seen.get('region'), seen.get('opening_step'), seen.get('shop_state'),
                   seen.get('team_mode'), seen.get('run_active'))
        else:
            return
        if key in self.keys:
            return
        try:
            import cv2
            image = self.controller.cached_image
            if image is None or image.shape != (720, 1280, 3):
                return
            digest = hashlib.sha256(image.tobytes()).hexdigest()
            if digest != seen['frame']:
                return
            ok, png = cv2.imencode('.png', image, [cv2.IMWRITE_PNG_COMPRESSION, 1])
            if not ok or self.bytes + png.nbytes > 64 * 1024 * 1024:
                self.closed = True
                return
            self.directory.mkdir(parents=True, exist_ok=True)
            path = self.directory / f'{len(self.keys)+1:02d}-{scene}-{digest[:12]}.png'
            data = png.tobytes()
            path.write_bytes(data)
            record = dict(scene=scene, file=path.name, raw_sha256=digest,
                          png_sha256=hashlib.sha256(data).hexdigest(), region=seen.get('region'))
            with (self.directory / 'frames.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(record, separators=(',', ':')) + '\n')
            self.keys.add(key)
            self.bytes += len(data)
        except Exception as error:
            self.closed = True
            self.log(f'识屏原帧记录已停止（{type(error).__name__}），游戏照常核对。')
