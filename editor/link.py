"""Seriele verbinding met de MCU: leest in een eigen thread, levert events via een queue."""
import queue
import threading

import protocol as proto

try:
    import serial                       # pyserial
    from serial.tools import list_ports
except ImportError:                     # de rest van de code blijft importeerbaar (tests, headless)
    serial = None
    list_ports = None


def list_port_names():
    return [p.device for p in list_ports.comports()] if list_ports else []


def list_port_labels():
    """[(apparaatnaam, tekst voor de lijst)]; USB-poorten (zoals de Daisy) staan vooraan."""
    if not list_ports:
        return []
    out = []
    for p in list_ports.comports():
        desc = (p.description or "").strip()
        usb = p.vid is not None or "usb" in desc.lower()
        out.append((0 if usb else 1, p.device, f"{p.device} - {desc}" if desc and desc != "n/a" else p.device))
    out.sort(key=lambda t: (t[0], t[1]))
    return [(dev, label) for _, dev, label in out]


class SerialLink:
    """`ser` is een pyserial-achtig object (read/write/close); standaard wordt serial.Serial geopend."""

    def __init__(self, port=None, baud=None, ser=None):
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
