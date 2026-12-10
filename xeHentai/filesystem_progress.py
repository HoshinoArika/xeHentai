"""Aggregate progress for filesystem stages, independent of blocked SMB calls."""
from contextlib import contextmanager
from threading import Event,RLock,Thread
import time

class StageProgress:
    def __init__(self, log, label, total=0, interval=5.):
        self.log=log;self.label=label;self.total=total;self.interval=interval
        self.lock=RLock();self.stop=Event();self.thread=None
        self.started=self.last=time.monotonic();self.phase='准备';self.done=0
        self.phase_started=self.started;self.phase_seconds={};self.ended=None
    def update(self,phase,done=0,total=None):
        with self.lock:
            now=time.monotonic()
            if phase!=self.phase:
                self.phase_seconds[self.phase]=self.phase_seconds.get(self.phase,0.)+now-self.phase_started
                self.phase_started=now
            if phase!=self.phase or done!=self.done:self.last=now
            self.phase=phase;self.done=done
            if total is not None:self.total=total
    def advance(self):
        with self.lock:
            if self.phase.startswith('批量'):
                self.done+=1;self.last=time.monotonic()
    def emit(self):
        now=time.monotonic()
        with self.lock:phase,done,total,last=self.phase,self.done,self.total,self.last
        self.log.info('%s进度：%s %d/%d；耗时%.1f秒；最近推进%.1f秒前（长等待可能来自文件系统/SMB）',self.label,phase,done,total,now-self.started,now-last)
    def summary(self):
        with self.lock:
            now=self.ended or time.monotonic();phases=dict(self.phase_seconds)
            phases[self.phase]=phases.get(self.phase,0.)+now-self.phase_started
            return dict(label=self.label,elapsed_seconds=now-self.started,phases=phases,completed=self.done,total=self.total)
    def _run(self):
        while not self.stop.wait(self.interval):
            try:self.emit()
            except Exception:pass # Diagnostics must never replace a filesystem failure.
    def __enter__(self):
        self.thread=Thread(target=self._run,name='xeh-filesystem-progress',daemon=True);self.thread.start();return self
    def __exit__(self,*exc):
        self.stop.set();self.thread.join();self.thread=None;self.ended=time.monotonic()

@contextmanager
def stage(session,log,label,total=0):
    existing=getattr(session,'_filesystem_progress',None)
    if existing is not None:yield existing;return
    measured=('check_wall_seconds','path_seconds','cache_read_seconds','cache_write_seconds','shutdown_seconds')
    previous=sum(session.stats.get(key,0.) for key in measured)
    with StageProgress(log,label,total,getattr(session,'progress_interval',5.)) as progress:
        session._filesystem_progress=progress
        try:yield progress
        finally:
            del session._filesystem_progress
            summary=progress.summary()
            session.stats.setdefault('filesystem_stages',[]).append(summary)
            spent=sum(session.stats.get(key,0.) for key in measured)-previous
            session.stats['filesystem_overhead_seconds']=session.stats.get('filesystem_overhead_seconds',0.)+max(0.,summary['elapsed_seconds']-spent)
