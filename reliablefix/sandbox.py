"""A local daemon, fixed official image, no host mounts or inherited container env."""
import json
import os
import subprocess
import tempfile
import threading
import time
import uuid

IMAGE = "python@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b"
PROBE = """
import os, pathlib, json, errno, socket
p = pathlib.Path
cpu, period = map(int, p('/sys/fs/cgroup/cpu.max').read_text().split())
status = p('/proc/self/status').read_text().splitlines()
with socket.socket() as s:
    s.settimeout(1)
    unreachable = s.connect_ex(('192.0.2.1', 80)) == errno.ENETUNREACH
print(json.dumps({
 'network': unreachable and set(os.listdir('/sys/class/net')) == {'lo'},
 'memory': int(p('/sys/fs/cgroup/memory.max').read_text()) == 134217728,
 'cpu': cpu == period,
 'pids': int(p('/sys/fs/cgroup/pids.max').read_text()) == 32,
 'nonroot': os.getuid() == 65534,
 'readonly': bool(os.statvfs('/').f_flag & os.ST_RDONLY),
 'no_caps': int(next(x.split()[1] for x in status if x.startswith('CapEff:')),16) == 0,
 'no_new_privs': any(x.split() == ['NoNewPrivs:', '1'] for x in status),
 'secrets': 'RF_HOST_CANARY' not in os.environ and not p('/var/run/docker.sock').exists(),
 'verifier_private': not p('/acceptance').exists() and not p('/workspace').exists()
}))
"""
BOOT = """
import json, os, pathlib, sys
data = json.load(sys.stdin)
os.chdir('/tmp')
for name, source in data['files'].items():
    path = pathlib.Path(name)
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(source, encoding='utf-8')
sys.path.insert(0, '/tmp')
exec(data['program'], {'__name__':'__main__'})
"""


class SandboxError(RuntimeError):
    pass


class Docker:
    def __init__(self):
        endpoint = "npipe:////./pipe/dockerDesktopLinuxEngine" if os.name == "nt" else "unix:///var/run/docker.sock"
        self.cli = ["docker", "--host", endpoint]
        self.ready = False

    def _run(self, program, data, timeout):
        if getattr(self,"remaining_time",None):
            timeout=min(timeout,self.remaining_time())
        name = "rf-" + uuid.uuid4().hex
        config = tempfile.TemporaryDirectory()
        cmd = self.cli + ["--config", config.name] + ["run", "--pull=never", "--rm", "-i", "--name", name,
              "--network=none", "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=16m,mode=1777",
              "--memory=128m", "--memory-swap=128m", "--cpus=1", "--pids-limit=32",
              "--user=65534:65534", "--cap-drop=ALL", "--security-opt=no-new-privileges",
              "--log-driver=none", IMAGE, "python", "-I", "-B", "-c", program]
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    env={**os.environ, "RF_HOST_CANARY": name})
        except BaseException:
            config.cleanup()
            raise
        output = bytearray()
        overflow = threading.Event()

        def drain():
            while chunk := proc.stdout.read(8192):
                if len(output) + len(chunk) > 65536:
                    overflow.set()
                    proc.kill()
                    return
                output.extend(chunk)

        def feed():
            try:
                with proc.stdin:
                    proc.stdin.write(data)
            except (OSError, ValueError):
                pass

        threads = [threading.Thread(target=f, daemon=True) for f in (drain, feed)]
        for thread in threads:
            thread.start()
        try:
            code = proc.wait(timeout=timeout)
        finally:
            try:
                if proc.poll() is None or overflow.is_set():
                    proc.kill()
                    proc.wait()
                    cleanup = subprocess.run(self.cli + ["--config", config.name, "rm", "-f", name],
                                             capture_output=True, timeout=15)
                    if cleanup.returncode:
                        # Automatic removal can race rm -f. Ask the engine whether
                        # this exact container still exists, independent of error text.
                        deadline = time.monotonic() + 5
                        while True:
                            listing = subprocess.run(self.cli + ["--config", config.name, "ps", "-aq",
                                                     "--filter", f"name=^/{name}$"],
                                                     capture_output=True, timeout=5)
                            if listing.returncode == 0 and not listing.stdout.strip():
                                break
                            if listing.returncode or time.monotonic() >= deadline:
                                raise SandboxError("unable to confirm container cleanup")
                            time.sleep(.1)
            finally:
                for thread in threads:
                    thread.join()
                proc.stdout.close()
                config.cleanup()
        if overflow.is_set():
            raise SandboxError("output limit exceeded")
        if code in (125, 126, 127):
            raise SandboxError("container launch failed: " + output.decode(errors="replace")[:500])
        return code, output.decode("utf-8", errors="replace")

    def probe(self):
        self.ready = False
        code, out = self._run(PROBE, b"", 30)
        if code:
            raise SandboxError("probe failed: " + out[:300])
        checks = json.loads(out)
        if not checks or not all(value is True for value in checks.values()):
            raise SandboxError(f"isolation probe failed: {checks}")
        self.ready = True
        return checks

    def observe(self, files, program):
        if not self.ready:
            raise SandboxError("isolation has not passed")
        return self._run(BOOT, json.dumps({"files": files, "program": program}).encode(), 15)
