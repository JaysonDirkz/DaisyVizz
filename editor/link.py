"""Seriele verbinding met de MCU: leest in een eigen thread, levert events via een queue.
Ook de PC-host (platform/pc): dezelfde bytes over TCP; zijn 'poort' heet tcp:<adres>:<poort>."""
import os
import queue
import socket
import threading

import protocol as proto

try:
    import serial                       # pyserial
    from serial.tools import list_ports
except ImportError:                     # de rest van de code blijft importeerbaar (tests, headless)
    serial = None
    list_ports = None


# de PC-host: standaard op deze computer; DAISYVIZZ_PC_HOST=adres:poort kiest een andere
PC_HOST = os.environ.get("DAISYVIZZ_PC_HOST", "127.0.0.1:5876")


def _split_addr(addr):
    host, _, port = addr.rpartition(":")
    return host or "127.0.0.1", int(port)


def pc_host_running(addr=None, timeout=0.05):
    """True als er een PC-host luistert. Hij accepteert een editor tegelijk en sluit een tweede verbinding meteen, dus
    kijken stoort een verbonden editor niet."""
    try:
        with socket.create_connection(_split_addr(addr or PC_HOST), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


def list_port_names():
    return [dev for dev, _ in list_port_labels()]


def list_port_labels():
    """[(apparaatnaam, tekst voor de lijst)]; USB-poorten (zoals de Daisy) staan vooraan, een draaiende PC-host achteraan."""
    out = []
    for p in (list_ports.comports() if list_ports else []):
        desc = (p.description or "").strip()
        usb = p.vid is not None or "usb" in desc.lower()
        out.append((0 if usb else 1, p.device, f"{p.device} - {desc}" if desc and desc != "n/a" else p.device))
    out.sort(key=lambda t: (t[0], t[1]))
    ports = [(dev, label) for _, dev, label in out]
    if pc_host_running():
        ports.append((f"tcp:{PC_HOST}", f"tcp:{PC_HOST} - PC-host"))
    return ports


class SocketSer:
    """TCP met dezelfde read/write/close als pyserial, voor de PC-host."""

    def __init__(self, addr, timeout=0.05):
        try:
            self.sock = socket.create_connection(_split_addr(addr), timeout=2.0)
        except (OSError, ValueError) as e:
            raise RuntimeError(f"geen PC-host op {addr} ({e}); start platform/pc/daisyvizz-host") from e
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock.settimeout(timeout)
        # de host sluit een tweede verbinding meteen: merk dat hier, niet pas bij de eerste PING
        try:
            if self.sock.recv(1, socket.MSG_PEEK) == b"":
                self.sock.close()
                raise RuntimeError(f"de PC-host op {addr} heeft al een editor")
        except socket.timeout:
            pass

    def read(self, n):
        try:
            data = self.sock.recv(n)
        except socket.timeout:
            return b""
        if not data:
            raise ConnectionError("de PC-host sloot de verbinding")
        return data

    def write(self, data):
        self.sock.sendall(data)

    def close(self):
        self.sock.close()


class SerialLink:
    """`ser` is een pyserial-achtig object (read/write/close); standaard wordt serial.Serial geopend."""

    def __init__(self, port=None, baud=None, ser=None):
        if ser is None and str(port).startswith("tcp:"):
            ser = SocketSer(str(port)[4:])
        if ser is None:
            if serial is None:
                raise RuntimeError("pyserial ontbreekt: pip install pyserial")
            try:
                ser = serial.Serial(port, baud or proto.SPEC["baud"], timeout=0.05)
            except FileNotFoundError as e:                  # poort bestaat (net) niet meer, of de naam klopt niet
                raise RuntimeError(f"poort '{port}' niet gevonden ({e}); steek de MCU opnieuw in en klik op Ververs") from e
            except PermissionError as e:
                raise RuntimeError(f"poort '{port}' is in gebruik door een ander programma (seriele monitor?) ({e})") from e
        self.ser = ser
        self.events = queue.Queue()
        self.parser = proto.FrameParser()
        self._wlock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()

    def _reader(self):
        try:
            while not self._stop.is_set():
                data = self.ser.read(256)
                if data:
                    for cmd, payload in self.parser.feed(data):
                        self._dispatch(cmd, payload)
        except Exception as e:          # poort weggehaald, enz.
            self.events.put(("closed", str(e)))

    def _dispatch(self, cmd, payload):
        ev = proto.EVT
        try:
            if cmd == ev["CELLS"]:
                self.events.put(("cells",) + proto.decode_cells(payload))
            elif cmd == ev["ERROR"]:
                self.events.put(("error",) + proto.decode_error(payload))
            elif cmd == ev["STATS"]:
                self.events.put(("stats", proto.decode_stats(payload)))
            elif cmd == ev["ACTIVITY"]:
                self.events.put(("activity", proto.decode_activity(payload)))
            elif cmd == ev["PONG"]:
                self.events.put(("pong", proto.decode_pong(payload)))
            elif cmd == ev["LEARNED"]:
                self.events.put(("learned",) + proto.decode_learned(payload))
            elif cmd == ev["SAVED"]:
                self.events.put(("saved",))
            elif cmd == ev["DUMP"]:
                self.events.put(("dump",) + proto.decode_dump(payload))
            elif cmd == ev["PROFILE"]:
                self.events.put(("profile", proto.decode_profile(payload)))
            elif cmd == ev["COMMITTED"]:
                self.events.put(("committed", proto.decode_committed(payload)))
        except Exception:
            self.parser.bad_frames += 1

    def _send(self, frame: bytes):
        with self._wlock:
            self.ser.write(frame)

    def send_frames(self, frames):
        for f in frames:
            self._send(f)

    def reset(self):
        self._send(proto.msg_reset())

    def ping(self):
        self._send(proto.msg_ping())

    def profile(self, on=True):
        self._send(proto.msg_profile(on))

    def overload(self, mode):
        self._send(proto.msg_overload(mode))

    def learn(self, on=True, nrpn=False, any_msg=False):
        self._send(proto.msg_learn(on, nrpn, any_msg))

    def close(self):
        self._stop.set()
        self._thread.join(timeout=1.0)
        try:
            self.ser.close()
        except Exception:
            pass
