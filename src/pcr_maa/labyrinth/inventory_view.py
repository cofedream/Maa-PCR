"""Visual anchors shared by the protocol battle and inventory readers."""

RELIC_TAB_ANCHOR = 'LabySceneTemplate_NODE_RELICS_STANDARD_0'


def status_tab_selected(image, tab):
    if getattr(image, 'shape', None) != (720, 1280, 3) or tab not in ('roles', 'relics'):
        return False
    # Both tabs retain their captions. Only the selected tab has a blue fill.
    roles = image[105:122, 102:142].astype('int16')
    relics = image[105:122, 458:498].astype('int16')
    selected, other = (roles, relics) if tab == 'roles' else (relics, roles)
    blue, green, red = (selected[:, :, index] for index in range(3))
    active = (blue >= 165) & (blue - red >= 64) & (green - red >= 15)
    inactive = (other.min(axis=2) >= 188) & (other.max(axis=2) - other.min(axis=2) <= 39)
    return bool(active.mean() >= .90 and inactive.mean() >= .90)
