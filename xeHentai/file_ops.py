"""Atomic no-replace file moves, never a content copy."""
import os,sys,ctypes

def rename_no_replace(source,target):
    if os.name=='nt':return os.rename(source,target)
    if sys.platform.startswith('linux'):
        libc=ctypes.CDLL(None,use_errno=True);fn=getattr(libc,'renameat2',None)
        if fn:
            fn.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
            if fn(-100,os.fsencode(source),-100,os.fsencode(target),1)==0:return
            code=ctypes.get_errno();raise OSError(code,os.strerror(code),str(target))
    # A link is no-copy and no-replace; an interruption leaves both names visible
    # and recovery refuses ambiguity rather than deleting unknown content.
    os.link(source,target,follow_symlinks=False)
    os.unlink(source)


def replace_retry(source,target):
    import time
    for attempt in range(10):
        try:os.replace(source,target);return
        except PermissionError:
            if attempt==9:raise
            time.sleep(.01*(attempt+1))
