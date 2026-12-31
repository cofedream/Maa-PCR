"""CC BY-NC-SA 4.0 port of upstream event text/layout/pixel recognizer.

All OCR and button samples use the same Maa image. Scores are similarity and
pixel fractions, never probabilities. The event catalogue cannot prove a
reward was added; the subsequent page must be processed independently.
"""
from bisect import bisect_left
from collections import Counter
from functools import cache, lru_cache
from pathlib import Path
import json,re
from time import perf_counter
from maa.custom_recognition import CustomRecognition
from ..frame_recognition import frame_pixel_sha256
from .batch import BatchStopped

NODE='LabyEventObserved';NAME='LabyrinthEvent'
DATA=Path(__file__).resolve().parents[3]/'assets/labyrinth'
ROI=[75,65,1130,500]
BUTTON_PRESENCE = .35

@lru_cache(maxsize=1)
def catalogue():
    raw=json.loads((DATA/'event-recognition.json').read_text(encoding='utf-8'))
    if raw.get('schemaVersion')!=1 or len(raw.get('events',()))!=22:raise BatchStopped('event_resources_unknown')
    return raw

def event_pipeline():
    return {'LabyEventWords':dict(recognition='OCR',expected=r'.+',roi=ROI,threshold=.8,action='DoNothing',next=[],pre_delay=0,post_delay=0),
       NODE:dict(recognition='Custom',custom_recognition=NAME,roi=[0,0,1280,720],action='DoNothing',next=[],timeout=5000,pre_delay=0,post_delay=0)}

def normalized(value):return ''.join(c for c in value.lower() if c.isalnum())


def _text_matcher(observed):
    """Share scores and sliding windows only within the current OCR result."""
    positions = {}
    for i, char in enumerate(observed):
        positions.setdefault(char, []).append(i)
    bigrams = [observed[i:i+2] for i in range(len(observed)-1)]
    present = set(bigrams)

    @cache
    def windows(width, step):
        return [Counter(bigrams[start:start+width-1])
                for start in range(0, len(observed)-width+1, step)]

    @cache
    def score(target):
        if not target:
            return 0
        if target in observed:
            return 1

        # LCS via increasing positions. Visit matches backwards so each
        # character in the target extends the subsequence at most once.
        ends = []
        for char in target:
            for pos in reversed(positions.get(char, ())):
                i = bisect_left(ends, pos)
                if i == len(ends):
                    ends.append(pos)
                else:
                    ends[i] = pos
        lcs = len(ends) / len(target)
        pairs = Counter(target[i:i+2] for i in range(len(target)-1))
        if present.isdisjoint(pairs):
            return lcs * .55

        width = min(len(target)+4, len(observed))
        step = max(1, len(target)//8)
        overlap = max((pairs & other).total() for other in windows(width, step))
        dice = 2 * overlap / (len(target) + width - 2)
        return lcs * .55 + dice * .45

    return score


def recognize_event(text):
    observed=normalized(text)
    if len(observed)<12:return None
    match = _text_matcher(observed)
    actual = set(re.findall('[0-9]+', observed))
    ranked=[]
    for event in catalogue()['events']:
        title=match(normalized(event['name']));choices=[]
        for c in event['choices']:
            name,desc=normalized(c['name']),normalized(c['description']);nums=set(re.findall('[0-9]+',name+desc))
            digits=len(nums&actual)/len(nums) if nums else 1
            choices.append(match(name)*.48+match(desc)*.37+digits*.15)
        choice=sum(choices)/len(choices);ranked.append((title*.35+choice*.65,title,choice,event))
    ranked.sort(key=lambda v:(-v[0],int(v[3]['id'])))
    score,title,choice,event=ranked[0];margin=score-ranked[1][0]
    if score<.62 or title<.62 or choice<.48:return None
    return dict(event_id=int(event['id']),catalogue_event=event,score=score,title_score=title,choice_score=choice,margin=margin,
        text_trusted=score>=.72 and margin>=.045)

def pixel_rect(v):
    left=int(v['left']*1280);top=int(v['top']*720);right=int(v['right']*1280);bottom=int(v['bottom']*720)
    return [left,top,right-left,bottom-top]

def button_fraction(image,box,*,enabled=False):
    x,y,w,h=box;hits=0
    for row in range(1,9):
        py=y+int(row*(h-1)/9+.5)
        for col in range(1,17):
            px=x+int(col*(w-1)/17+.5);b,g,r=(int(a) for a in image[py,px,:3])
            hits+=(b>=200 and b-r>=60) if enabled else (b>=105 and b>=r+18 and b>=g-25)
    return hits/128

def _possible_layout(image):
    """Every valid choice needs a visible button, including disabled choices."""
    layouts = catalogue()['layouts']
    for layout in layouts:
        # An unexpected calibration is not evidence of absence.
        rois = layout.get('selectButtonRois')
        if (layout.get('calibrationRequired') is not False or not rois
                or len(rois) != layout.get('optionCount')):
            return True
        if all(button_fraction(image, pixel_rect(roi)) >= BUTTON_PRESENCE for roi in rois):
            return True
    return not layouts


class EventRecognition(CustomRecognition):
    def __init__(self,stopped=None,*,diagnostics=None):super().__init__();self.stopped=stopped;self.last=None;self.stable=0;self.diagnostics=diagnostics
    def analyze(self, context, argv, *, passive_probe=False):
        ocr_ms=None;word_count=None;text_length=None
        def finish(box,detail,reason):
            diagnostics=self.diagnostics or getattr(getattr(context,'tasker',None),'_labyrinth_diagnostics',None)
            if diagnostics is not None:
                match=detail.get('match',detail)
                try:diagnostics.record_event(reason=reason,ocr_ms=ocr_ms,word_count=word_count,text_length=text_length,
                    event_id=match.get('event_id'),score=match.get('score'),margin=match.get('margin'),
                    stable_frames=detail.get('stable_frames'),trusted=detail.get('trusted'),buttons=detail.get('choices',()))
                except Exception:pass
            return self.AnalyzeResult(box,detail)
        if self.stopped is not None and self.stopped():return finish(None,{'status':'unknown'},'stopped')
        if tuple(argv.image.shape[:2])!=(720,1280):return finish(None,{'status':'unknown'},'invalid_image')
        if passive_probe and not _possible_layout(argv.image):
            self.last, self.stable = None, 0
            return finish(None, {'status': 'unknown'}, 'event_button_absent')
        started=perf_counter()
        try:reco=context.run_recognition('LabyEventWords',argv.image)
        except BaseException:
            ocr_ms=(perf_counter()-started)*1000
            finish(None,{'status':'unknown'},'ocr_unavailable')
            raise
        ocr_ms=(perf_counter()-started)*1000;raw=getattr(reco,'raw_detail',None)
        if type(raw) is not dict or getattr(reco,'hit',False) is not True:return finish(None,{'status':'unknown'},'ocr_unavailable')
        words=raw.get('filtered',[])
        if type(words) is not list or not words:return finish(None,{'status':'unknown'},'ocr_empty')
        word_count=len(words)
        # Model threshold already filters words; preserve exact raw words as evidence.
        text=''.join(w.get('text','') for w in sorted(words,key=lambda w:(w.get('box',[0,0])[1],w.get('box',[0])[0])))
        text_length=len(text)
        match=recognize_event(text)
        if match is None:self.last=None;self.stable=0;return finish(None,dict(status='unknown',words=words),'event_unmatched')
        event=match['catalogue_event'];layout=next((l for l in catalogue()['layouts'] if l['optionCount']==len(event['choices'])),None)
        if layout is None or layout.get('calibrationRequired') is not False:return finish(None,{'status':'unknown'},'layout_unavailable')
        choices=[]
        for choice,roi in zip(sorted(event['choices'],key=lambda c:c['slot']),layout['selectButtonRois']):
            box=pixel_rect(roi);present=button_fraction(argv.image,box);enabled=button_fraction(argv.image,box,enabled=True)
            if present<BUTTON_PRESENCE:return finish(None,dict(status='unknown',reason='event_button_absent',words=words,match=match),'event_button_absent')
            choices.append(dict(choice_id=int(choice['id']),slot=choice['slot']-1,box=box,label=choice['name'],button_confidence=present,enabled_confidence=enabled))
        self.stable=self.stable+1 if self.last==match['event_id'] else 1;self.last=match['event_id']
        frame=frame_pixel_sha256(argv.image)
        if match['text_trusted'] and self.stable>=2 and len(choices)==2:
            from .screen_event_gold import attach_event_offer_ocr
            def read_card(rect):
                node='LabyEventWords'
                item=context.run_recognition(node,argv.image,{node:{'roi':rect}})
                detail=getattr(item,'raw_detail',None)
                if getattr(item,'hit',False) and isinstance(detail,dict):
                    return detail.get('filtered') or ()
                return ()
            attach_event_offer_ocr(choices,words,pixel_rect(layout['titleRoi']),
                             [pixel_rect(roi) for roi in layout['optionTextRois']],frame,read_card)
        payload=dict(match,choices=choices,words=words,text=text,trusted=match['text_trusted'] and self.stable>=2,stable_frames=self.stable,same_frame=True,
            frame_pixel_sha256=frame,source='maa',status='observed')
        params=argv.custom_recognition_param
        if type(params) is str:params=json.loads(params or '{}')
        if type(params) is not dict:params={}
        if params.get('event_id') and (params['event_id']!=match['event_id'] or payload['trusted'] is not True):return finish(None,payload,'event_identity_changed' if params['event_id']!=match['event_id'] else 'event_unstable')
        slot=params.get('slot')
        if slot is not None and (type(slot) is not int or slot<0 or slot>=len(choices)):return finish(None,payload,'event_slot_invalid')
        if slot is not None and choices[slot]['enabled_confidence']<.35:return finish(None,payload,'event_button_disabled')
        return finish([0,0,1280,720],payload,'event_guard_accepted' if slot is not None else 'event_observed')

def event_readback(receipt):
    if receipt.get('native_ok') is not True:raise BatchStopped('event_unknown')
    node=next((n for n in receipt.get('nodes',[]) if n.get('name')==NODE and n.get('completed') is True),None);raw=node.get('recognition') if node else None
    if type(raw) is not dict or type(raw.get('filtered')) is not list or len(raw['filtered'])!=1 or raw.get('all')!=raw['filtered'] or raw.get('best')!=raw['filtered'][0]:raise BatchStopped('event_unknown')
    value=raw['best'].get('detail')
    if type(value) is not dict or value.get('status')!='observed':raise BatchStopped('event_unknown')
    return value
