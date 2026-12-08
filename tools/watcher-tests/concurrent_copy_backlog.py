"""Reproduce the old watcher's backlog: one slow callback per event, run one at a time.

Usage: python3 concurrent_copy_backlog.py <empty test folder> <number of files> <copy seconds>

It DELETES every file in <test folder> first. Then it writes <number of files> files at once
for <copy seconds>, while a watchdog PollingObserver runs the handler subgen used before the
watcher changes: on_created sleeps 5s, and every event waits for is_file_stable() (size
checked up to three times, 2s apart). watchdog runs callbacks one at a time on one thread, so
each sleep delays every event behind it. It prints how long after the copy ended the last
callback finished, and how many times each file was judged stable (more than once means it
would have been queued more than once).
"""
import os, sys, time, threading, collections
from watchdog.observers.polling import PollingObserver
from watchdog.events import FileSystemEventHandler
D=sys.argv[1]; NF=int(sys.argv[2]); COPY=float(sys.argv[3])
for f in os.listdir(D): os.remove(os.path.join(D,f))
def is_file_stable(p, wait_time=2, check_intervals=3):  # same logic as subgen.py's is_file_stable before the watcher changes
    if not os.path.exists(p): return False
    prev=-1
    for _ in range(check_intervals):
        try: cur=os.path.getsize(p)
        except OSError: return False
        if cur==prev: return True
        prev=cur; time.sleep(wait_time)
    return False
T0=time.time(); log=[]; admitted=collections.Counter()
class H(FileSystemEventHandler):
    def h(self,e,kind):
        t=time.time()-T0
        ok=is_file_stable(e.src_path)
        if ok and not e.is_directory: admitted[os.path.basename(e.src_path)]+=1
        log.append((round(t,1),kind,os.path.basename(e.src_path),e.is_directory,ok,round(time.time()-T0,1)))
    def on_created(self,e): time.sleep(5); self.h(e,'C')
    def on_modified(self,e): self.h(e,'M')
o=PollingObserver(); o.schedule(H(),D,recursive=True); o.start(); time.sleep(1.5)
fs=[open(os.path.join(D,f"f{i}.mkv"),"wb") for i in range(NF)]
end=time.time()+COPY
while time.time()<end:
    for f in fs: f.write(b"x"*4096); f.flush()
    time.sleep(0.25)
for f in fs: f.close()
done=time.time()-T0
while o.event_queue.qsize()>0 or (log and time.time()-T0-log[-1][5]<12): time.sleep(0.5)
print(f"copy finished at {done:.1f}s; last callback finished {log[-1][5]}s; callbacks={len(log)}; dispatcher lag after copy={log[-1][5]-done:.1f}s")
print("successful 'stable' admissions per file:",dict(admitted))
print("dir events:",sum(1 for l in log if l[3]))
o.stop(); o.join()
