#!/usr/bin/env python3
"""Run one command under a memory watchdog. Measurement harness only; not pipeline code.

    capped.py --cap-gb 4 --log heldout/logs/x.log -- <command ...>

Every second it sums the resident memory (RSS) of the command and all of its
descendants; at or above the cap it kills them and exits 137. The log gets the
command's output, each line stamped with the time and the highest RSS seen
since the previous line, so the peak for each page can be read off the page's
own progress line. macOS does not enforce RLIMIT_AS on Apple Silicon, so this
polling is the cap.
"""
import argparse, os, signal, subprocess, sys, threading, time

def tree_rss_mb(pid):
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,rss="], capture_output=True, text=True).stdout
    kids, rss = {}, {}
    for line in out.splitlines():
        p, pp, r = line.split()
        kids.setdefault(int(pp), []).append(int(p)); rss[int(p)] = int(r)
    total, todo = 0, [pid]
    while todo:
        p = todo.pop(); total += rss.get(p, 0); todo += kids.get(p, [])
    return total / 1024

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cap-gb", type=float, default=4.0)
    ap.add_argument("--log", required=True)
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    a = ap.parse_args()
    cmd = a.cmd[1:] if a.cmd[:1] == ["--"] else a.cmd
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            start_new_session=True, env=env)
    state = {"since": 0.0, "peak": 0.0, "killed": False}
    def watch():
        while proc.poll() is None:
            mb = tree_rss_mb(proc.pid)
            state["since"] = max(state["since"], mb); state["peak"] = max(state["peak"], mb)
            if mb >= a.cap_gb * 1024:
                state["killed"] = True
                os.killpg(proc.pid, signal.SIGKILL)
                return
            time.sleep(1)
    threading.Thread(target=watch, daemon=True).start()
    with open(a.log, "a", encoding="utf-8") as log:
        log.write(f"# {time.strftime('%F %T')} cap {a.cap_gb} GB  cmd: {' '.join(cmd)}\n")
        for line in proc.stdout:
            stamp = f"{time.strftime('%T')} peak_rss_mb={state['since']:.0f} | "
            state["since"] = 0.0
            log.write(stamp + line); log.flush()
            sys.stdout.write(stamp + line); sys.stdout.flush()
        code = proc.wait()
        tail = f"# exit {code}  run_peak_rss_mb={state['peak']:.0f}" + ("  KILLED AT CAP" if state["killed"] else "")
        log.write(tail + "\n"); print(tail)
    sys.exit(137 if state["killed"] else code)

if __name__ == "__main__":
    main()
