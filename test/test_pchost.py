"""PC-host (platform/pc): het echte programma, zonder geluidskaart (--audio none), via TCP gestuurd door de editorcode
(SerialLink + SocketSer, compiler). Controleert PONG, een programma dat klinkt (WAV-opname), SAVE naar het bestand en
terugladen na een herstart, een tweede editor die geweigerd wordt, en de poortlijst.
Draaien:  python3 test/test_pchost.py
"""
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sim7 import ROOT                                                  # noqa: E402
import link                                                           # noqa: E402
import protocol as proto                                              # noqa: E402
from compiler import Device, Graph                                    # noqa: E402

PASS = FAIL = 0
TMP = Path(tempfile.mkdtemp())


def ok(name, cond, info=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print(f"FAIL: {name} {info}")


def build():
    exe = TMP / ("daisyvizz-host.exe" if sys.platform == "win32" else "daisyvizz-host")
    cmd = ["g++", "-std=c++14", "-O2", "-Wall", "-Wextra", "-Werror", "-I", str(ROOT / "core"), "-o", str(exe),
           str(ROOT / "platform" / "pc" / "host_main.cpp"), str(ROOT / "core" / "NodeGraph.cpp"), "-pthread"]
    if sys.platform == "win32":
        cmd.append("-lws2_32")
    subprocess.run(cmd, check=True)
    return exe


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start(exe, port, store, wav, seconds):
    p = subprocess.Popen([str(exe), "--audio", "none", "--port", str(port), "--store", str(store), "--wav", str(wav),
                          "--seconds", str(seconds), "-q"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    for _ in range(200):                                   # wachten tot hij luistert
        if link.pc_host_running(f"127.0.0.1:{port}"):
            return p
        if p.poll() is not None:
            break
        time.sleep(0.01)
    raise RuntimeError("PC-host start niet: " + (p.stderr.read() if p.poll() is not None else "luistert niet"))


def wait_event(lk, kind, timeout=3.0):
    """Wacht op een event van deze soort; geeft het terug (andere events gaan in lk.seen)."""
    end = time.time() + timeout
    while time.time() < end:
        try:
            ev = lk.events.get(timeout=0.05)
        except Exception:
            continue
        lk.seen.append(ev)
        if ev[0] == kind:
            return ev
    return None


def connect(port):
    lk = link.SerialLink(f"tcp:127.0.0.1:{port}")
    lk.seen = []
    lk.ping()
    pong = wait_event(lk, "pong")
    return lk, (pong[1] if pong else None)


def read_wav(path):
    b = Path(path).read_bytes()
    fmt, ch, rate = struct.unpack_from("<HHI", b, 20)
    n = struct.unpack_from("<I", b, 40)[0]
    data = struct.unpack_from(f"<{n // 4}f", b, 44)
    return fmt, ch, rate, data[0::2], data[1::2]


def main():
    exe = build()
    port, store = free_port(), TMP / "host.flash"

    # ---- 1. verbinden, PONG zoals de Seed --------------------------------------------------------------------------
    wav1 = TMP / "a.wav"
    p = start(exe, port, store, wav1, 4)
    ok("poortlijst: draaiende PC-host staat erin", any(dev == f"tcp:127.0.0.1:{port}" for dev, _ in _labels(port)))
    lk, pong = connect(port)
    ok("PONG via TCP", pong is not None and pong.get("version") == proto.SPEC["protocol_version"], str(pong))
    if pong is None:
        p.kill()
        return
    ok("PONG: samplerate 48000", pong["sample_rate"] == 48000, str(pong.get("sample_rate")))
    ok("PONG: poolgroottes zoals de Seed", (pong["pool_fast"], pong["pool_big"]) ==
       (proto.SPEC["limits"]["pool_fast_bytes"], _seed_big()), str((pong["pool_fast"], pong["pool_big"])))
    ok("PONG: overbelastingsmodi en profiler", pong["flags"] & 1, str(pong["flags"]))

    # ---- 2. een tweede editor wordt geweigerd, de eerste blijft werken ------------------------------------------------
    try:
        link.SerialLink(f"tcp:127.0.0.1:{port}").close()
        ok("tweede editor geweigerd", False)
    except RuntimeError as e:
        ok("tweede editor geweigerd", "al een editor" in str(e), str(e))
    ok("poortlijst kijken stoort de verbonden editor niet", link.pc_host_running(f"127.0.0.1:{port}"))

    # ---- 3. programma sturen: const 0.25 -> dac 0, noise -> dac 1 -------------------------------------------------------
    dev = Device()
    dev.configure(pong)
    g = Graph()
    g.connect(g.add_node("const", [0.25]), g.add_node("dac", [0]), 0)
    g.connect(g.add_node("noise"), g.add_node("dac", [1]), 0)
    c = dev.compile(g)
    lk.send_frames(dev.frames(c))
    com = wait_event(lk, "committed")
    ok("COMMITTED", com is not None, str(lk.seen[-5:]))
    st = wait_event(lk, "stats")
    ok("STATS: programma draait, blok van 48", st is not None and st[1]["prog_len"] > 0 and st[1]["blocksize"] == 48, str(st))
    ok("geen ERROR", not [e for e in lk.seen if e[0] == "error"], str([e for e in lk.seen if e[0] == "error"]))
    lk.profile(True)                                      # de profiler-draad speelt de timer-interrupt van de Daisy
    pr = wait_event(lk, "profile", 3.0)
    ok("PROFILE: steekproeven komen binnen", pr is not None and pr[1]["total"] > 1000 and pr[1]["ninstr"] > 0, str(pr))
    lk.profile(False)

    # ---- 4. SAVE naar het bestand ---------------------------------------------------------------------------------------
    lk.send_frames([proto.msg_save()])
    ok("SAVED", wait_event(lk, "saved") is not None)
    lk.close()
    out, err = p.communicate(timeout=10)
    ok("host stopt netjes na --seconds", p.returncode == 0, f"{p.returncode} {err}")
    fmt, ch, rate, l, r = read_wav(wav1)
    ok("WAV: float, stereo, 48 kHz", (fmt, ch, rate) == (3, 2, 48000), str((fmt, ch, rate)))
    ok("WAV: ongeveer realtime opgenomen", 3.0 * 48000 < len(l) < 4.6 * 48000, str(len(l)))
    ok("uitgang 0 wordt 0.25", l[-1000:] == tuple([0.25] * 1000), str(l[-5:]))
    ok("uitgang 1 is ruis", min(r[-4800:]) < -0.5 and max(r[-4800:]) > 0.5, str((min(r[-4800:]), max(r[-4800:]))))

    # ---- 5. herstart: de patch komt uit het bestand, zonder editor ------------------------------------------------------
    wav2 = TMP / "b.wav"
    p = start(exe, port, store, wav2, 1)
    lk, pong = connect(port)
    ok("na herstart: patch geladen (prog_len in PONG)", pong is not None and pong.get("prog_len", 0) > 0, str(pong))
    lk.close()
    p.communicate(timeout=10)
    _, _, _, l, _ = read_wav(wav2)
    ok("na herstart: uitgang 0 is weer 0.25", len(l) > 10000 and l[-1000:] == tuple([0.25] * 1000), str(l[-5:]))

    # ---- 6. geen host: de poortlijst laat hem weg, verbinden geeft een duidelijke fout --------------------------------
    ok("geen PC-host: niet in de poortlijst", not any(dev.startswith("tcp:") for dev, _ in _labels(port)))
    try:
        link.SerialLink(f"tcp:127.0.0.1:{port}")
        ok("geen PC-host: fout bij verbinden", False)
    except RuntimeError as e:
        ok("geen PC-host: fout bij verbinden", "geen PC-host" in str(e), str(e))


def _labels(port):
    old = link.PC_HOST
    link.PC_HOST = f"127.0.0.1:{port}"
    try:
        return link.list_port_labels()
    finally:
        link.PC_HOST = old


def _seed_big():
    hdr = (ROOT / "core" / "ng_types.h").read_text()
    return int(hdr.split("#define NG_POOL_BIG_DEFAULT")[1].split()[0].rstrip("u"))


if __name__ == "__main__":
    main()
    print(f"{PASS} geslaagd, {FAIL} mislukt")
    sys.exit(1 if FAIL else 0)
