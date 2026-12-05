"""Fixed-slot next-target positioning for the protocol labyrinth map page.

The protocol already knows the next node's area, column, row and type, and the
map page pins the current column and the next column at fixed screen positions.
This module turns ``(column node count, row)`` into the one measured slot, asks
``NodePixels`` for the same independent evidence a full scan would require
inside a small window, and rejects the slot whenever anything disagrees. A
``None`` return always means "run the existing full scan"; a fixed slot is never
clicked without pixel evidence.
"""
from .map_layout import (BOSS_NAMEPLATE_OFFSET,BOSS_PLATFORM_BOX,NEXT_COLUMN_LEFT,
    PLATFORM_OFFSET,row_platforms,visual_index)

SLOT_MARGIN = 30
BOSS_MARGIN = 40
_PROTOCOL_COUNTS = (1,2,3)


def _target(route,current):
    try:index=route.nodes.index(current)
    except (AttributeError,ValueError):return None
    if type(index) is not int or index+1>=len(route.nodes):return None
    return route.nodes[index+1]


def _column_count(route,area,column):
    counted=0
    for node in route.full_map:
        if node.area==area and node.column==column and node.block_type!=1:counted+=1
    return counted


def locate_fixed(pixels,route,current,image):
    """Fixed-slot target for ``current``'s next node, or None for the full scan.

    The caller must already know the frame is the current area's map page; this
    function only proves the slot, never the page.
    """
    target=_target(route,current)
    if target is None or target.area!=current.area or target.block_type==1:return None
    if target.column!=current.column+1 or target.block_id not in current.next_ids:return None
    if getattr(image,'shape',None)!=(720,1280,3):return None
    if target.block_type==8:return _boss_target(pixels,route,target,current,image)
    verify=getattr(pixels,'verify_slot',None)
    if not callable(verify):return None
    count=_column_count(route,target.area,target.column)
    if count not in _PROTOCOL_COUNTS:return None
    expected=visual_index(count,target.row)
    if expected is None:return None
    platforms=row_platforms(count)
    if count==2:
        # Which of the two symmetric rows is protocol row 2 is not yet pinned by
        # a live map_list run, so the only fixed evidence is the typed match
        # itself: exactly one of the two slots may carry the target type. A
        # same-type pair stays ambiguous and falls back to the full scan.
        found=[]
        for index in range(count):
            node=verify(image,target.block_type,NEXT_COLUMN_LEFT,platforms[index]-PLATFORM_OFFSET,SLOT_MARGIN)
            if node is not None and node['block_type']==target.block_type:found.append((index,node))
        if len(found)!=1:return None
        index,node=found[0]
    else:
        # Three-row columns keep the route_viewport convention row3=top,
        # row2=middle, row1=bottom; one-row columns are the middle slot alone.
        index=expected
        node=verify(image,target.block_type,NEXT_COLUMN_LEFT,platforms[index]-PLATFORM_OFFSET,SLOT_MARGIN)
        if node is None or node['block_type']!=target.block_type:return None
    return _result(target,current,node['box'],dict(count=count,row=target.row,
        visual=index,score=node['score'],color=node['color_score'],template=node['template']))


def _boss_target(pixels,route,target,current,image):
    verify=getattr(pixels,'verify_boss_slot',None)
    if not callable(verify):return None
    if _column_count(route,target.area,target.column)!=1:return None
    x,y,w,h=BOSS_PLATFORM_BOX
    dx,dy=BOSS_NAMEPLATE_OFFSET
    anchor=verify(image,x+dx,y+dy,BOSS_MARGIN)
    if anchor is None:return None
    platform_x,platform_y=anchor['box'][0]-dx,anchor['box'][1]-dy
    if abs(platform_x-x)>BOSS_MARGIN or abs(platform_y-y)>BOSS_MARGIN:return None
    return _result(target,current,list(BOSS_PLATFORM_BOX),dict(kind='boss',
        score=anchor['score'],color=anchor['color_score'],template=anchor['template']))


def _result(target,current,box,slot):
    return dict(target_block_id=target.block_id,current_block_id=current.block_id,
        block_type=target.block_type,detected_block_type=target.block_type,
        box=list(box),binding_kind='fixed_slot',supporting_columns=1,
        visual_column=1,slot=slot)
