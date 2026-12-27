"""macOS scheduling for background search work. Interactive searches keep their normal QoS."""
import ctypes
from functools import lru_cache
import sys

IDLE_SECONDS = 20


@lru_cache(maxsize=1)
def idle_clock():
    if sys.platform != "darwin":
        return None
    quartz = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    clock = quartz.CGEventSourceSecondsSinceLastEventType
    clock.argtypes = [ctypes.c_int32, ctypes.c_uint32]
    clock.restype = ctypes.c_double
    return clock


def user_active():
    clock = idle_clock()
    # Combined session state, any input event (keyboard, mouse or trackpad).
    return clock is not None and clock(0, 0xffffffff) < IDLE_SECONDS


def batch_rest(elapsed, active):
    # Reserve most of the time between small batches for interactive work.
    return min(12.0, max(.75, 7*elapsed)) if active else min(3.0, max(.10, elapsed))


def background_thread():
    if sys.platform == "darwin":
        qos = ctypes.CDLL(None).pthread_set_qos_class_self_np
        qos.argtypes = [ctypes.c_uint, ctypes.c_int]
        qos(0x09, 0)  # QOS_CLASS_BACKGROUND, only on this worker thread
