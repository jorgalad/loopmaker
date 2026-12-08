import json, os, re, signal, subprocess, sys, tempfile, time, urllib.request, urllib.error, wave, struct, array

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


class Server:
    """A real server.py on a private port and private output folders."""

    def __init__(self, port):
        self.tmp = tempfile.TemporaryDirectory()
        self.out, self.work = os.path.join(self.tmp.name, "out"), os.path.join(self.tmp.name, "work")
        env = {**os.environ, "PORT": str(port), "LOOPMAKER_OUT": self.out, "LOOPMAKER_WORK": self.work}
        self.proc = subprocess.Popen([sys.executable, "-u", os.path.join(ROOT, "server.py")], cwd=ROOT, env=env,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.url, self.log = None, []
        deadline = time.time() + 90
        while time.time() < deadline:
            line = self.proc.stdout.readline()
            if not line:
                break
            self.log.append(line)
            m = re.match(r"(http://localhost:\d+)", line)
            if m:
                self.url = m.group(1)
                return
        self.stop()
        raise RuntimeError("server did not start:\n" + "".join(self.log))

    def get(self, path):
        try:
            with urllib.request.urlopen(self.url + path, timeout=30) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            body = e.read()
            e.close()
            return e.code, body, e.headers

    def post(self, body, path="/api/loop", raw=None):
        data = raw if raw is not None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data=data, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            raw = e.read()
            e.close()
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, raw

    def wav(self, g):
        return read_wav(os.path.join(self.out, os.path.basename(g["url"])))

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.proc.stdout.close()
        self.tmp.cleanup()


def read_wav(path):
    """-> (rate, channels, left samples, right samples) as floats in -1..1"""
    with wave.open(path) as w:
        n, ch, rate, width = w.getnframes(), w.getnchannels(), w.getframerate(), w.getsampwidth()
        assert width == 2, width
        a = array.array("h")
        a.frombytes(w.readframes(n))
    return rate, ch, [x / 32768 for x in a[0::ch]], [x / 32768 for x in a[1::ch]]


def energy(x, lo=0, hi=None):
    return sum(v * v for v in x[lo:hi])
