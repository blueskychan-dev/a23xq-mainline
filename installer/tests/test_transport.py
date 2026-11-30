"""The telnet client against a fake busybox-style telnetd on localhost (a pty shell
that sends telnet option negotiation first). No phone involved."""

import os
import pty
import select
import socket
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from a23xq_installer.log import Log  # noqa: E402
from a23xq_installer.safety import UnsafeWrite  # noqa: E402
from a23xq_installer.transport import PhoneError, Telnet, send_stream  # noqa: E402

IAC, DO, WILL, SB, SE = 255, 253, 251, 250, 240


def fake_telnetd():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    def serve():
        conn, _ = srv.accept()
        pid, fd = pty.fork()
        if pid == 0:
            os.execvp("sh", ["sh", "-i"])
        # like busybox telnetd: negotiate echo/SGA and window size first
        conn.sendall(bytes([IAC, DO, 31, IAC, WILL, 1, IAC, WILL, 3, IAC, SB, 24, 1, IAC, SE]))
        try:
            while True:
                r, _, _ = select.select([conn, fd], [], [], 10)
                if not r:
                    break
                if conn in r:
                    data = conn.recv(4096)
                    if not data:
                        break
                    # drop our client's WONT/DONT replies (3-byte IAC sequences)
                    out, i = bytearray(), 0
                    while i < len(data):
                        if data[i] == IAC and i + 2 < len(data):
                            i += 3
                            continue
                        out.append(data[i])
                        i += 1
                    os.write(fd, bytes(out))
                if fd in r:
                    try:
                        data = os.read(fd, 4096)
                    except OSError:
                        break
                    conn.sendall(data.replace(b"\xff", b"\xff\xff"))
        finally:
            conn.close()
            os.close(fd)
            os.waitpid(pid, 0)
            srv.close()

    threading.Thread(target=serve, daemon=True).start()
    return port


class TelnetClient(unittest.TestCase):
    def setUp(self):
        self.t = Telnet(Log(None, echo=False), host="127.0.0.1", port=fake_telnetd())
        self.t.connect()

    def tearDown(self):
        self.t.close()

    def test_output_and_status(self):
        rc, out = self.t.run("echo hello; echo world")
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip().splitlines(), ["hello", "world"])

    def test_failure(self):
        rc, out = self.t.run("echo oops >&2; exit 3", check=False)
        self.assertEqual(rc, 3)
        self.assertIn("oops", out)
        with self.assertRaises(PhoneError):
            self.t.run("false")

    def test_multiline_and_state_isolated(self):
        rc, out = self.t.run("cd /tmp\nif true; then\n  echo in-if\nfi")
        self.assertEqual(out.strip(), "in-if")
        _, out = self.t.run("pwd")
        self.assertNotEqual(out.strip(), "")

    def test_guard_prelude_is_sent(self):
        with self.assertRaises(UnsafeWrite):
            self.t.run("a23_guard modem")
        # The prelude defines the function. This PC has no 'boot' partition label,
        # so the guard must refuse (and print why) instead of setting the variable.
        rc, out = self.t.run('a23_guard boot; echo "rc=$? dev=$A23_DEV_BOOT"', check=False)
        self.assertIn("a23_guard: expected one 'boot' partition", out)
        self.assertIn("rc=1 dev=", out)
        self.assertNotIn("dev=/", out)


class SendStream(unittest.TestCase):
    def test_send_and_half_close(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        got = bytearray()

        def recv():
            c, _ = srv.accept()
            while True:
                d = c.recv(65536)
                if not d:
                    break
                got.extend(d)
            c.close()

        th = threading.Thread(target=recv)
        th.start()
        send_stream("127.0.0.1", srv.getsockname()[1], (bytes([i]) * 1000 for i in range(256)),
                    Log(None, echo=False))
        th.join(5)
        srv.close()
        self.assertEqual(len(got), 256000)


if __name__ == "__main__":
    unittest.main()
