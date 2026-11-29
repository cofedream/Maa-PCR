"""Assemble local map observations for one run of the screen-only labyrinth."""

from statistics import median

from .screen_map_registration import _nodes, correspondence
from .screen_move_resume import _digest


_TYPES = {'start': 1, 'normal': 2, 'ex': 3, 'link': 4, 'event': 5,
          'relic': 6, 'shop': 7, 'boss': 8}


def _type(kind):
    if type(kind) is int and 1 <= kind <= 8:
        return kind
    return _TYPES.get(kind)


def _columns(points):
    groups = []
    for uid in sorted(points, key=lambda uid: points[uid][:2]):
        if not groups or points[uid][0] - points[groups[-1][0]][0] > 90:
            groups.append([])
        groups[-1].append(uid)
    return groups


class _Region:
    def __init__(self, number):
        self.number = number
        self.points = {}  # block_id -> registered x, upper y, block type
        self.views = {}  # registered sets of visible IDs -> a representative frame
        self.full_columns = set()
        self.connections = {}
        self.start = self.end = None
        self.layout = None
        self.occupied = set()
        self.conflict = False

    def _translation(self, graph, nodes):
        if not self.views:
            return 0, 0
        candidates = []
        for frame, bound in self.views.values():
            shared = correspondence(frame, graph)
            if shared:
                dx = median(self.points[bound[old]][0] - nodes[new][0] for old, new in shared.items())
                dy = median(self.points[bound[old]][1] - nodes[new][1] for old, new in shared.items())
                # The map pans horizontally. A repeated pattern one full row up or
                # down must not be registered to the earlier platforms or START.
                if abs(dy) <= 26:
                    candidates.append((dx, dy))
        if not candidates:
            return None
        dx, dy = candidates[-1]
        if any(abs(x - dx) > 16 or abs(y - dy) > 26 for x, y in candidates):
            return None
        return dx, dy

    def bind(self, graph):
        nodes = _nodes(graph)
        if not nodes:
            return None
        shift = self._translation(graph, nodes)
        if shift is None:
            return None
        # Validate every association before replacing any stored observation.
        pending = {}
        bound = {}
        next_id = self.number * 10000 + len(self.points) + 1
        for local, (x, y, kind, _) in nodes.items():
            x, y, kind = x + shift[0], y + shift[1], _type(kind)
            if any(abs(px - x) <= 16 and abs(py - y) <= 26 for px, py, _ in pending.values()):
                return None
            hits = [uid for uid, (px, py, _) in self.points.items()
                    if abs(px - x) <= 16 and abs(py - y) <= 26]
            if not hits:
                uid, next_id = next_id, next_id + 1
                pending[uid] = (x, y, kind)
            elif len(hits) == 1:
                uid = hits[0]
                px, py, old_kind = self.points[uid]
                if kind and old_kind and kind != old_kind:
                    return None
                pending[uid] = (px, py, old_kind or kind)
            else:
                return None
            if uid in bound.values():
                return None
            bound[local] = uid
        self.points.update(pending)
        # Keep lightweight geometry only. Different animation frames with the same
        # visible platforms do not expand the atlas or store private screen data.
        frame = {key: graph[key] for key in ('region', 'current', 'nodes')}
        self.views[frozenset(bound.values())] = frame, bound
        self.occupied.add(bound[graph['current']])
        return bound

    def mark_edge(self, left, right, connected):
        gap = self.points[right][0] - self.points[left][0]
        if not 260 <= gap <= 450:
            self.conflict = True
            return
        key = left, right
        if key in self.connections and self.connections[key] != connected:
            self.conflict = True
        self.connections[key] = connected

    def survey(self, graph, bound, survey, rails):
        count, version = survey.get('expected_columns'), survey.get('map_layout_version')
        if type(count) is int and 2 <= count <= 1024 and isinstance(version, str) and version:
            layout = version, count
            if self.layout is not None and self.layout != layout:
                self.conflict = True
            self.layout = layout
        for name in ('start', 'end'):
            uid = bound.get(survey.get(name))
            if uid is not None:
                if getattr(self, name) not in (None, uid):
                    self.conflict = True
                setattr(self, name, uid)
        if self.start is not None:
            x, y, kind = self.points[self.start]
            if kind not in (None, 1):
                self.conflict = True
            self.points[self.start] = x, y, 1
        for column in survey.get('columns', ()):
            if column and all(uid in bound for uid in column):
                self.full_columns.add(frozenset(bound[uid] for uid in column))
        for left, right in graph.get('edges', ()):
            if left in bound and right in bound:
                self.mark_edge(bound[left], bound[right], True)
        for row in rails.get('pairs', ()):
            left, right = bound.get(row['source']), bound.get(row['target'])
            if left and right and row['state'] in ('connected', 'disconnected'):
                self.mark_edge(left, right, row['state'] == 'connected')

    def service_map(self, current):
        if self.conflict or self.start is None or len(self.points) > 1024:
            return None
        cols = _columns(self.points)
        # The versioned national master supplies the region length. Reaching
        # that count is a boundary witness only after anchoring the start and
        # verifying every column and bridge without a gap.
        if (self.layout is not None and len(cols) != self.layout[1]
                or self.end is not None and self.end not in cols[-1]
                or self.layout is None and cols[-1] != [self.end]):
            return None
        if (len(cols) < 2 or cols[0] != [self.start]
                or any(frozenset(col) not in self.full_columns for col in cols)
                or any(kind is None for _, _, kind in self.points.values())):
            return None
        # Every possible pair between two entire adjacent columns must be resolved,
        # including negative evidence. A lit branch by itself cannot establish this.
        outgoing = {uid: [] for uid in self.points}
        incoming = set()
        for lefts, rights in zip(cols, cols[1:]):
            for left in lefts:
                for right in rights:
                    edge = self.connections.get((left, right))
                    if edge is None:
                        return None
                    if edge:
                        outgoing[left].append(right)
                        incoming.add(right)
                if not outgoing[left]:
                    return None
        if incoming != self.points.keys() - {self.start}:
            return None
        if any(connected and right not in outgoing[left]
               for (left, right), connected in self.connections.items()):
            return None
        current_column = next(i for i, col in enumerate(cols) if current in col)
        # Establish the visited prefix of this forward-only map. If the run was
        # opened in the middle, accept missing history only when the geometry
        # plus recorded visits imply one path to the actual player position.
        possible = [{self.start}]
        for i, col in enumerate(cols[1:], 1):
            seen = self.occupied.intersection(col)
            if len(seen) > 1 or (seen and i > current_column):
                return None
            if i <= current_column:
                reachable = {child for uid in possible[-1] for child in outgoing[uid]}
                if seen:
                    reachable &= seen
                if not reachable:
                    return None
                possible.append(reachable)
        visited = {current}
        child = current
        for choices in reversed(possible[:-1]):
            parents = [uid for uid in choices if child in outgoing[uid]]
            if len(parents) != 1:
                return None
            child = parents[0]
            visited.add(child)
        return [dict(block_id=uid, region=self.number, column=number,
                     block_type=self.points[uid][2], next_block_ids=outgoing[uid],
                     cleared=uid in visited)
                for number, col in enumerate(cols, 1) for uid in col]

    def terminal_column(self, graph, bound, survey):
        """Locate an accessible relic at the end of an anchored CN area 1 or 2."""
        if (self.number not in (1, 2) or self.conflict or self.start not in self.occupied
                or self.layout is None or not _digest(graph.get('frame_sha256'))
                or survey.get('frame_sha256') != graph['frame_sha256']):
            return None
        from .screen_map_survey import LAYOUT_VERSION, _REGION_COLUMNS
        layout = (survey.get('map_layout_version'), survey.get('expected_columns'))
        if layout != self.layout or layout != (LAYOUT_VERSION, _REGION_COLUMNS[self.number - 1]):
            return None
        cols = _columns(self.points)
        current = bound[graph['current']]
        if (len(cols) != layout[1] or cols[0] != [self.start] or current not in cols[-2]
                or len(cols[-1]) != 1):
            return None
        target = cols[-1][0]
        if self.end not in (None, target) or self.points[target][2] != _TYPES['relic']:
            return None
        # Every step to the penultimate platform must have a registered positive
        # rail at the measured CN pitch. Missing off-path branches are harmless.
        reachable = {self.start}
        for column in cols[1:-1]:
            reachable = {child for child in column if any(
                self.connections.get((parent, child)) is True
                and 344 <= self.points[child][0] - self.points[parent][0] <= 356
                for parent in reachable)}
        if current not in reachable or not 344 <= self.points[target][0] - self.points[current][0] <= 356:
            return None
        for row in graph['nodes']:
            local = row['id']
            if (bound[local] == target and row.get('active') is True
                    and _type(row.get('kind')) == _TYPES['relic']
                    and any(left == graph['current'] and right == local
                            for left, right in graph.get('edges', ()))):
                return dict(target=local, start_block_id=self.start, block_id=target,
                            column=layout[1], layout_version=layout[0], frame_sha256=graph['frame_sha256'])
        return None


class ScreenMapAtlas:
    """Keep a separate instance per local run ID. Click targets remain frame-local."""

    def __init__(self, scope):
        self.scope = scope
        self.regions = {}

    def observe(self, graph, *, survey=None, rails=None):
        result = dict(graph, complete=False)
        result.pop('service_map', None)
        result.pop('block_id', None)
        result.pop('terminal_column', None)
        nodes = []
        for row in graph['nodes']:
            node = dict(row)
            node.pop('block_id', None)
            nodes.append(node)
        result['nodes'] = nodes
        number = graph.get('region')
        if type(number) is not int or not 1 <= number <= 5:
            return result
        if number not in self.regions:
            self.regions[number] = _Region(number)
        region = self.regions[number]
        bound = region.bind(graph)
        if bound is None:
            return result
        for node in nodes:
            node['block_id'] = bound[node['id']]
        result['block_id'] = current = bound[graph['current']]
        digest = graph.get('frame_sha256')
        survey = graph.get('survey', {}) if survey is None else survey
        rails = graph.get('rails', {}) if rails is None else rails
        region.survey(graph, bound,
                      survey if digest and survey.get('frame_sha256') == digest else {},
                      rails if digest and rails.get('frame_sha256') == digest else {})
        terminal = region.terminal_column(graph, bound, survey)
        if terminal is not None:
            result['terminal_column'] = terminal
        complete = region.service_map(current)
        if complete is not None:
            result.update(complete=True, service_map=complete)
        return result
