"""Read recognition metadata from a single custom-recognition callback frame."""
import ctypes
import json
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from threading import Lock

import numpy as np
from maa.buffer import ImageBuffer, ImageListBuffer, RectBuffer, StringBuffer
from maa.context import Context
from maa.define import MaaBool, MaaRecoId, Rect
from maa.library import Library
from maa.tasker import Tasker
from .recognition_metadata import supports_metadata_binding


_supported_binding = lru_cache(maxsize=1)(supports_metadata_binding)
_debug_owner = None
_child_lock = Lock()
_owner_lock = Lock()


@contextmanager
def outer_frame_diagnostics(tasker):
    """Only for the single-Tasker, single-dispatch Labyrinth worker process.

    Maa 5.16.1 encodes the full frame as PNG and draws as JPEG at *each*
    recognition in debug mode. Synchronous Context recognitions are separate
    jobs whose images are never read by the outer task's failure collector.
    Never enable this process-global optimization on the GUI/Agent RPC path.
    """
    global _debug_owner
    if (type(tasker) is not Tasker or not tasker._own or not _supported_binding()
            or Library.version() != 'v5.16.1' or not getattr(tasker, '_ocr_diagnostics', None)):
        yield
        return
    with _owner_lock:
        if _debug_owner is not None:
            raise RuntimeError('Overlapping diagnostic owners')
        _debug_owner = tasker
    try:
        yield
    finally:
        # Shutdown must not wait for a stalled native callback.
        with _owner_lock:
            _debug_owner = None


def _run_child(tasker, call, *args):
    owner = _debug_owner
    if owner is None or tasker._handle != owner._handle or not _child_lock.acquire(blocking=False):
        return call(*args)
    try:
        if getattr(owner, '_pcr_debug_restore_failed', False):
            raise RuntimeError('Maa diagnostic image capture is unavailable')
        if owner is not _debug_owner or not Tasker.set_debug_mode(False):
            return call(*args)
        try:
            return call(*args)
        finally:
            try:
                if not Tasker.set_debug_mode(True):
                    raise RuntimeError('Cannot restore Maa diagnostic image capture')
            except BaseException:
                # The SDK can convert a callback exception to a missed match.
                # Notify the dispatch owner across that boundary as well.
                owner._pcr_debug_restore_failed = True
                raise
    finally:
        _child_lock.release()


def frame_pixel_sha256(image):
    """Hash the frame's C-order pixels, directly for contiguous Maa images."""
    if type(image) is np.ndarray and image.dtype == np.uint8 and image.flags.c_contiguous:
        return sha256(image).hexdigest()
    return sha256(image.tobytes()).hexdigest()


@dataclass(frozen=True, slots=True)
class _FrameResult:
    reco_id: int
    hit: bool
    box: Rect | None
    raw_detail: object
    algorithm: str
    name: str = ''
    raw_image: np.ndarray | None = None


def _read_result(tasker, rid, *, daily=False, diagnostic=False):
    hit, box, raw = MaaBool(), RectBuffer(), StringBuffer()
    # Preserve daily callbacks' existing output buffers. A failure collector
    # needs the original frame only, never JPEG overlays or recursive And/Or
    # child images. ImageBuffer.get detaches the pixels from SDK ownership.
    source = ImageBuffer() if daily or diagnostic else None
    draws = ImageListBuffer() if daily else None
    name, algorithm = StringBuffer(), StringBuffer()
    if not Library.framework().MaaTaskerGetRecognitionDetail(tasker._handle, MaaRecoId(rid),
            name._handle, algorithm._handle, ctypes.pointer(hit), box._handle,
            raw._handle, source._handle if source else None, draws._handle if draws else None):
        return None
    detail = json.loads(raw.get())
    method = algorithm.get()
    if daily:
        detail = _daily_detail(method, detail)
    return _FrameResult(rid, bool(hit), box.get() if hit else None, detail, method,
                        name.get() if diagnostic else '', source.get() if diagnostic else None)


def diagnostic_result(tasker, rid):
    """Read the original recognition ID once. Never request a new screenshot."""
    if type(tasker) is Tasker and tasker._own and _supported_binding() and Library.version() == 'v5.16.1':
        return _read_result(tasker, rid, diagnostic=True)
    return tasker.get_recognition_detail(rid)


def same_frame_context(context, image, *, request_debug_images=False):
    if type(context) is not Context or not _supported_binding():
        return context
    return _FrameContext(context, image, request_debug_images)


def _daily_detail(algorithm, detail):
    # The SDK normally iterates over And/Or children to load their images.
    # A malformed child must still fail the observation, even without that walk.
    if algorithm in ('And', 'Or') and (
            not isinstance(detail, list) or any(not isinstance(row, dict) for row in detail)):
        raise ValueError('Invalid composite recognition detail')
    return detail


def composite_results(context, entry, image, method, expected, override=None):
    """Run one native And/Or on this frame and expose its executed prefix.

    None means no request was made (an unsupported binding or a replay
    context). Never retry a missing or malformed native receipt as a miss.
    """
    if not isinstance(context, _FrameContext):
        return None
    group = context.run_recognition(entry, image, override)
    if not group or method not in ('And', 'Or') or group.algorithm != method:
        raise ValueError('Missing composite recognition')
    rows = group.raw_detail
    if not isinstance(rows, list) or not 0 < len(rows) <= len(expected):
        raise ValueError('Invalid composite length')
    results = {}
    ids = {group.reco_id}
    decisive = False
    for row, (name, algorithm) in zip(rows, expected):
        if (decisive or not isinstance(row, dict) or row.get('name') != name
                or row.get('algorithm') != algorithm or name in results
                or 'box' not in row or 'detail' not in row):
            raise ValueError('Invalid composite child')
        rid, box = row.get('reco_id'), row['box']
        if type(rid) is not int or rid <= 0 or rid in ids:
            raise ValueError('Invalid child recognition id')
        ids.add(rid)
        hit = box is not None
        if hit and (not isinstance(box, list) or len(box) != 4 or any(type(v) is not int for v in box)):
            raise ValueError('Invalid child recognition box')
        detail = _daily_detail(algorithm, row['detail'])
        if algorithm == 'OCR':
            if (not isinstance(detail, dict) or not isinstance(detail.get('all'), list)
                    or not isinstance(detail.get('filtered'), list) or 'best' not in detail
                    or any(not isinstance(word, dict) for word in detail['all'] + detail['filtered'])
                    or bool(detail['filtered']) != hit or (detail['best'] is not None) != hit
                    or hit and (detail['best'] not in detail['filtered'] or detail['best'].get('box') != box)):
                raise ValueError('Inconsistent OCR child result')
        results[name] = _FrameResult(rid, hit, Rect(*box) if hit else None, detail, algorithm)
        decisive = hit if method == 'Or' else not hit
    if (not decisive and len(rows) != len(expected)) or group.hit != (decisive if method == 'Or' else not decisive):
        raise ValueError('Inconsistent composite result')
    return results


class _FrameContext:
    def __init__(self, context, image, request_debug_images):
        self._context = context
        self._image = image
        self._buffer = None
        self._request_debug_images = request_debug_images
        self.tasker = context.tasker
        self.get_node_data = context.get_node_data
        self.wait_freezes = context.wait_freezes

    def run_recognition(self, entry, image, pipeline_override=None):
        # Enlarged OCR crops and any other frame must use their own pixels.
        if image is not self._image:
            return self._context.run_recognition(entry, image, pipeline_override)
        if self._buffer is None:
            buffer = ImageBuffer()
            if not buffer.set(image):
                raise RuntimeError('Cannot load recognition frame')
            self._buffer = buffer

        api = Library.framework()
        rid = _run_child(self.tasker, api.MaaContextRunRecognition, self._context._handle,
            *Context._gen_post_param(entry, {} if pipeline_override is None else pipeline_override),
            self._buffer._handle)
        if not rid:
            return None
        return _read_result(self.tasker, rid, daily=self._request_debug_images)
