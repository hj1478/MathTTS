# A Paddle call can hang in native code and hold the GPU; a thread cannot be killed, a process can.
import os
import signal
import socket
import subprocess
import sys
from multiprocessing.connection import Connection
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class OcrTimeout(Exception):
    pass


class OcrFailed(Exception):
    pass


class OcrProcess:
    def __init__(self, device="gpu", child_module="backend.ocr_proc", env=None):
        self.device = device
        self.child_module = child_module
        self.env = env or {}
        self.info = None
        self._proc = None
        self._conn = None
        self._lost = False

    @property
    def pid(self):
        return self._proc.pid if self._proc else None

    def alive(self):
        return not self._lost and self._proc is not None and self._proc.poll() is None

    def start(self, timeout):
        parent_sock, child_sock = socket.socketpair()
        fd = child_sock.fileno()
        self._proc = subprocess.Popen(
            [sys.executable, "-m", self.child_module, str(fd), self.device],
            cwd=str(ROOT), pass_fds=[fd], env={**os.environ, **self.env},
            start_new_session=True,
        )
        child_sock.close()
        self._conn = Connection(parent_sock.detach())
        _, self.info = self._wait(timeout, "model load")

    def run(self, image, out_dir, timeout, photo=False):
        if not self.alive():
            raise OcrFailed("OCR process is not running")
        self._conn.send((str(image), str(out_dir), max(timeout - 3, 1), bool(photo)))
        status, value = self._wait(timeout, "OCR call")
        if status == "error":
            raise OcrFailed(value)
        return value

    def stats(self, timeout=10):
        self._conn.send("stats")
        return self._wait(timeout, "stats")[1]

    def _wait(self, timeout, what):
        try:
            if self._conn.poll(timeout):
                return self._conn.recv()
        except (EOFError, OSError):
            code = self._proc.poll()
            self.kill()
            raise OcrFailed(f"OCR process died during {what} (exit {code})") from None
        self.kill()
        raise OcrTimeout(f"{what} still running after {timeout}s; OCR process killed")

    def kill(self):
        if self._proc is None:
            return True
        if self._proc.poll() is None:
            try:
                os.killpg(self._proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                self._proc.wait(10)
            except subprocess.TimeoutExpired:
                print(f"[ocr] child {self._proc.pid} did not die after SIGKILL", flush=True)
                self._lost = True
                return False
        if self._conn is not None:
            self._conn.close()
            self._conn = None
        return True

    def close(self):
        if self.alive() and self._conn is not None:
            try:
                self._conn.send(None)
                self._proc.wait(10)
            except Exception:
                pass
        self.kill()


def _serve(conn, device):
    import faulthandler

    from pipeline import ocr_vl
    ocr_vl.pipeline(device, photo_models=True)
    import paddle
    flag = "FLAGS_allocator_strategy"
    info = {"allocator_strategy": paddle.get_flags([flag])[flag], "paddle": paddle.__version__}
    print(f"[ocr child] loaded; {info}", flush=True)
    conn.send(("ready", info))
    while True:
        req = conn.recv()
        if req is None:
            return
        if req == "stats":
            mib = 1024 * 1024
            conn.send(("stats", {
                "max_allocated_mib": round(paddle.device.cuda.max_memory_allocated() / mib),
                "max_reserved_mib": round(paddle.device.cuda.max_memory_reserved() / mib),
            }))
            continue
        image, out_dir, dump_after, photo = req
        faulthandler.dump_traceback_later(dump_after, exit=False, file=sys.stderr)
        try:
            reply = ("ok", ocr_vl.run_image(image, out_dir, device, photo=photo))
        except Exception as e:
            reply = ("error", f"{type(e).__name__}: {e}")
        finally:
            faulthandler.cancel_dump_traceback_later()
        conn.send(reply)


if __name__ == "__main__":
    _serve(Connection(int(sys.argv[1])), sys.argv[2])
