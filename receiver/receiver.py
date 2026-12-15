#!/usr/bin/env python3
"""KB Relay - récepteur (Windows ; Linux avec sudo).

Reçoit par Wi-Fi (TCP) les touches envoyées par l'app Android KB Relay et les
injecte dans Windows avec SendInput, exactement comme un vrai clavier.

Protocole (texte, une commande par ligne, UTF-8) :
    client -> PC : AUTH <code>          doit être la première ligne
    PC -> client : OK | NO | BUSY
    client -> PC : D <keycode> <scancode>   touche enfoncée
    client -> PC : U <keycode> <scancode>   touche relâchée
    client -> PC : P                        ping (le PC répond P)
    client -> PC : R                        relâcher toutes les touches

<keycode> est le code Android (KeyEvent), <scancode> le code évdev Linux de la
touche physique. On injecte des *scancodes* (position physique de la touche) :
Windows applique alors lui-même la disposition du clavier (AZERTY, etc.).
"""
import argparse
import ctypes
import hmac
import os
import secrets
import socket
import struct
import sys
import threading
import time

DEFAULT_PORT = 8765
SOCKET_TIMEOUT = 20          # secondes sans aucune ligne reçue -> on coupe
MAX_LINE = 128
MAX_PLAIN_SCANCODE = 0x58    # au-delà, les codes évdev ne sont plus ceux de Windows

# --------------------------------------------------------------------------
# Table de correspondance : code Android -> scancode Windows (jeu 1)
# --------------------------------------------------------------------------

_LETTER_SC = {
    "A": 0x1E, "B": 0x30, "C": 0x2E, "D": 0x20, "E": 0x12, "F": 0x21,
    "G": 0x22, "H": 0x23, "I": 0x17, "J": 0x24, "K": 0x25, "L": 0x26,
    "M": 0x32, "N": 0x31, "O": 0x18, "P": 0x19, "Q": 0x10, "R": 0x13,
    "S": 0x1F, "T": 0x14, "U": 0x16, "V": 0x2F, "W": 0x11, "X": 0x2D,
    "Y": 0x15, "Z": 0x2C,
}


def _build_keymap():
    """Retourne {keycode_android: (scancode, étendue)}."""
    m = {}
    for i, ch in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ"):      # KEYCODE_A = 29
        m[29 + i] = (_LETTER_SC[ch], False)
    for d in range(10):                                          # KEYCODE_0 = 7
        m[7 + d] = (0x0B if d == 0 else 0x01 + d, False)
    for i in range(10):                                          # KEYCODE_F1 = 131
        m[131 + i] = (0x3B + i, False)
    m[141] = (0x57, False)                                       # F11
    m[142] = (0x58, False)                                       # F12
    for code, sc in zip(range(144, 154),                         # NUMPAD_0..9
                        (0x52, 0x4F, 0x50, 0x51, 0x4B, 0x4C, 0x4D, 0x47, 0x48, 0x49)):
        m[code] = (sc, False)
    m.update({
        55: (0x33, False),   # ,
        56: (0x34, False),   # .
        57: (0x38, False),   # Alt gauche
        58: (0x38, True),    # Alt droit / AltGr
        59: (0x2A, False),   # Maj gauche
        60: (0x36, False),   # Maj droite
        61: (0x0F, False),   # Tab
        62: (0x39, False),   # Espace
        66: (0x1C, False),   # Entrée
        67: (0x0E, False),   # Retour arrière
        68: (0x29, False),   # `
        69: (0x0C, False),   # -
        70: (0x0D, False),   # =
        71: (0x1A, False),   # [
        72: (0x1B, False),   # ]
        73: (0x2B, False),   # \
        74: (0x27, False),   # ;
        75: (0x28, False),   # '
        76: (0x35, False),   # /
        82: (0x5D, True),    # touche Menu contextuel
        92: (0x49, True),    # Page précédente
        93: (0x51, True),    # Page suivante
        19: (0x48, True),    # Haut
        20: (0x50, True),    # Bas
        21: (0x4B, True),    # Gauche
        22: (0x4D, True),    # Droite
        111: (0x01, False),  # Échap
        112: (0x53, True),   # Suppr
        113: (0x1D, False),  # Ctrl gauche
        114: (0x1D, True),   # Ctrl droit
        115: (0x3A, False),  # Verr. Maj
        116: (0x46, False),  # Arrêt défil
        117: (0x5B, True),   # Windows gauche
        118: (0x5C, True),   # Windows droite
        122: (0x47, True),   # Début
        123: (0x4F, True),   # Fin
        124: (0x52, True),   # Inser
        143: (0x45, False),  # Verr. Num
        154: (0x35, True),   # Pavé num /
        155: (0x37, False),  # Pavé num *
        156: (0x4A, False),  # Pavé num -
        157: (0x4E, False),  # Pavé num +
        158: (0x53, False),  # Pavé num .
        159: (0x53, False),  # Pavé num , (traité comme .)
        160: (0x1C, True),   # Pavé num Entrée
    })
    return m


KEYMAP = _build_keymap()
# Touches sans scancode simple : on passe par le code de touche virtuelle.
VKMAP = {120: 0x2C,   # Impr. écran (VK_SNAPSHOT)
         121: 0x13}   # Pause (VK_PAUSE)


def resolve(keycode, scancode):
    """Retourne ("sc", scancode, étendue) ou ("vk", vk, False), ou None."""
    if keycode in VKMAP:
        return ("vk", VKMAP[keycode], False)
    entry = KEYMAP.get(keycode)
    if entry is not None and entry[1]:
        return ("sc", entry[0], True)            # touches étendues : table Android
    if 0 < scancode <= MAX_PLAIN_SCANCODE:
        return ("sc", scancode, False)           # position physique réelle (ISO, etc.)
    if entry is not None:
        return ("sc", entry[0], entry[1])
    return None


# --------------------------------------------------------------------------
# Injection Windows (SendInput)
# --------------------------------------------------------------------------

INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

_ULONG_PTR = ctypes.c_size_t


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_uint16), ("wScan", ctypes.c_uint16),
                ("dwFlags", ctypes.c_uint32), ("time", ctypes.c_uint32),
                ("dwExtraInfo", _ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_int32), ("dy", ctypes.c_int32),
                ("mouseData", ctypes.c_uint32), ("dwFlags", ctypes.c_uint32),
                ("time", ctypes.c_uint32), ("dwExtraInfo", _ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_uint32), ("wParamL", ctypes.c_uint16),
                ("wParamH", ctypes.c_uint16)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_uint32), ("u", _INPUTUNION)]


class BaseInjector:
    """Mémorise les touches enfoncées pour pouvoir toutes les relâcher."""

    def __init__(self):
        self._lock = threading.Lock()
        self._down = set()

    def _emit(self, key, down):
        raise NotImplementedError

    def key(self, keycode, scancode, down):
        key = resolve(keycode, scancode)
        if key is None:
            return False
        with self._lock:
            if down:
                self._down.add(key)
            else:
                self._down.discard(key)
            self._emit(key, down)
        return True

    def release_all(self):
        with self._lock:
            for key in list(self._down):
                self._emit(key, False)
            self._down.clear()


MAPVK_VSC_TO_VK_EX = 3
MODES = ("both", "scan")


def build_key_input(key, down, mode, map_vk):
    """Calcule (wVk, wScan, dwFlags) pour SendInput.

    mode "scan" : scancode seul (position physique ; Windows déduit la touche).
    mode "both" : code de touche virtuelle ET scancode, comme le fait un vrai
                  clavier. Nécessaire pour certains logiciels (VMware) qui lisent
                  le code de touche et ignorent les événements « scancode seul ».
    map_vk(scancode_avec_préfixe) -> code de touche virtuelle (0 si inconnu).
    """
    kind, code, ext = key
    up = 0 if down else KEYEVENTF_KEYUP
    if kind == "vk":
        return code, 0, up
    scan_only = (0, code, up | KEYEVENTF_SCANCODE | (KEYEVENTF_EXTENDEDKEY if ext else 0))
    if mode == "scan":
        return scan_only
    # Pavé numérique (0x47-0x53, hors extension) : MapVirtualKey renverrait les
    # touches de curseur (Début, Haut...), ce qui casserait les chiffres.
    if not ext and 0x47 <= code <= 0x53:
        return scan_only
    vk = map_vk(code | (0xE000 if ext else 0))
    if not vk:
        return scan_only
    return vk, code, up | (KEYEVENTF_EXTENDEDKEY if ext else 0)


class WindowsInjector(BaseInjector):
    def __init__(self, mode="both"):
        super().__init__()
        self.mode = mode
        user32 = ctypes.windll.user32
        self._send = user32.SendInput
        self._send.argtypes = (ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int)
        self._send.restype = ctypes.c_uint
        self._map = user32.MapVirtualKeyW
        self._map.argtypes = (ctypes.c_uint, ctypes.c_uint)
        self._map.restype = ctypes.c_uint

    def _map_vk(self, scancode):
        return self._map(scancode, MAPVK_VSC_TO_VK_EX)

    def _emit(self, key, down):
        vk, scan, flags = build_key_input(key, down, self.mode, self._map_vk)
        inp = INPUT(type=INPUT_KEYBOARD)
        inp.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
        self._send(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


# --------------------------------------------------------------------------
# Injection Linux (uinput) : pour une VM Kali/Linux ou un PC Linux
# --------------------------------------------------------------------------

EV_SYN, EV_KEY = 0, 1
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_DEV_SETUP = 0x405C5503
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502
# Touches étendues : scancode Windows -> code evdev (secours si le scancode manque)
_EXT_TO_EVDEV = {0x48: 103, 0x50: 108, 0x4B: 105, 0x4D: 106, 0x49: 104, 0x51: 109,
                 0x53: 111, 0x52: 110, 0x47: 102, 0x4F: 107, 0x1D: 97, 0x38: 100,
                 0x5B: 125, 0x5C: 126, 0x5D: 127, 0x35: 98, 0x1C: 96}


def evdev_code(keycode, scancode):
    """Code evdev Linux. Le scancode envoyé par Android EST déjà un code evdev."""
    if 0 < scancode < 256:
        return scancode
    entry = KEYMAP.get(keycode)
    if entry is None:
        return None
    sc, ext = entry
    return _EXT_TO_EVDEV.get(sc) if ext else sc


class LinuxInjector(BaseInjector):
    """Crée un clavier virtuel via /dev/uinput (il faut être root : sudo)."""

    def __init__(self, fd=None):
        super().__init__()
        self._own = fd is None
        if fd is None:
            import fcntl
            fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
            fcntl.ioctl(fd, UI_SET_EVBIT, EV_KEY)
            for code in range(1, 256):
                fcntl.ioctl(fd, UI_SET_KEYBIT, code)
            name = b"KB Relay".ljust(80, b"\0")
            fcntl.ioctl(fd, UI_DEV_SETUP, struct.pack("HHHH80sI", 3, 0x1209, 0x4B42, 1, name, 0))
            fcntl.ioctl(fd, UI_DEV_CREATE)
            time.sleep(0.5)                 # laisse le système détecter le clavier
        self.fd = fd

    def _write(self, etype, code, value):
        os.write(self.fd, struct.pack("llHHi", 0, 0, etype, code, value))

    def _emit(self, key, down):
        self._write(EV_KEY, key[1], 1 if down else 0)
        self._write(EV_SYN, 0, 0)

    def key(self, keycode, scancode, down):
        code = evdev_code(keycode, scancode)
        if code is None:
            return False
        key = ("ev", code, False)
        with self._lock:
            if down:
                self._down.add(key)
            else:
                self._down.discard(key)
            self._emit(key, down)
        return True

    def close(self):
        self.release_all()
        if self._own:
            try:
                import fcntl
                fcntl.ioctl(self.fd, UI_DEV_DESTROY)
                os.close(self.fd)
            except OSError:
                pass


class DryRunInjector(BaseInjector):
    """N'injecte rien : affiche (ou enregistre) ce qui serait envoyé."""

    def __init__(self, quiet=False):
        super().__init__()
        self.events = []
        self.quiet = quiet

    def _emit(self, key, down):
        self.events.append((key, down))
        if not self.quiet:
            kind, code, ext = key
            print("  %s %s=0x%02X%s" % ("BAS " if down else "HAUT", kind, code,
                                       " (étendue)" if ext else ""))


# --------------------------------------------------------------------------
# Serveur TCP
# --------------------------------------------------------------------------

_fail_lock = threading.Lock()       # sérialise les échecs d'authentification
_session_lock = threading.Lock()    # un seul téléphone à la fois


def _log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def handle_client(conn, addr, pin, injector, verbose=True):
    conn.settimeout(SOCKET_TIMEOUT)
    try:
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    reader = conn.makefile("rb")
    have_session = False
    try:
        line = reader.readline(MAX_LINE).decode("utf-8", "replace").strip()
        cmd, _, given = line.partition(" ")
        if cmd != "AUTH" or not hmac.compare_digest(given.encode(), pin.encode()):
            with _fail_lock:                 # ~1 essai/seconde au maximum
                time.sleep(1.0)
            conn.sendall(b"NO\n")
            if verbose:
                _log("Code refusé depuis %s" % addr[0])
            return
        if not _session_lock.acquire(blocking=False):
            conn.sendall(b"BUSY\n")
            return
        have_session = True
        conn.sendall(b"OK\n")
        if verbose:
            _log("Téléphone connecté : %s" % addr[0])
        while True:
            raw = reader.readline(MAX_LINE)
            if not raw:
                break
            parts = raw.decode("utf-8", "replace").split()
            if not parts:
                continue
            op = parts[0]
            if op in ("D", "U") and len(parts) >= 2:
                try:
                    keycode = int(parts[1])
                    scancode = int(parts[2]) if len(parts) > 2 else 0
                except ValueError:
                    continue
                injector.key(keycode, scancode, op == "D")
            elif op == "P":
                conn.sendall(b"P\n")
            elif op == "R":
                injector.release_all()
    except (OSError, socket.timeout):
        pass
    finally:
        if have_session:
            injector.release_all()           # jamais de touche bloquée
            _session_lock.release()
            if verbose:
                _log("Téléphone déconnecté")
        try:
            reader.close()
            conn.close()
        except OSError:
            pass


def make_server(host, port):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(5)
    return srv


def serve_forever(srv, pin, injector, verbose=True):
    while True:
        try:
            conn, addr = srv.accept()
        except OSError:
            return
        threading.Thread(target=handle_client, args=(conn, addr, pin, injector, verbose),
                         daemon=True).start()


# --------------------------------------------------------------------------
# Utilitaires de démarrage
# --------------------------------------------------------------------------

def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def load_or_create_pin(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            pin = f.read().strip()
        if pin:
            return pin
    except OSError:
        pass
    pin = "%08d" % secrets.randbelow(10 ** 8)
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(pin + "\n")
    except OSError:
        pass
    return pin


def local_ips():
    ips = []
    try:                                    # IP de l'interface qui sort vers le réseau
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))    # aucun paquet n'est réellement envoyé
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in ips and not ip.startswith("127."):
                ips.append(ip)
    except OSError:
        pass
    return [ip for ip in ips if not ip.startswith("127.") and ip != "0.0.0.0"]


def disable_quickedit():
    """Évite que le clic dans la console ne fige le programme (et les touches)."""
    try:
        k32 = ctypes.windll.kernel32
        handle = k32.GetStdHandle(-10)               # STD_INPUT_HANDLE
        mode = ctypes.c_uint32()
        if k32.GetConsoleMode(handle, ctypes.byref(mode)):
            new_mode = (mode.value & ~0x0040) | 0x0080   # sans QUICK_EDIT, avec EXTENDED
            k32.SetConsoleMode(handle, new_mode)
    except Exception:
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(description="KB Relay - récepteur de touches pour Windows")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--pin", help="code d'accès (sinon lu/créé dans pin.txt)")
    ap.add_argument("--mode", choices=MODES, default="both",
                    help="both (défaut) : touche virtuelle + scancode ; "
                         "scan : scancode seul (ancien comportement)")
    ap.add_argument("--dry-run", action="store_true",
                    help="n'injecte rien, affiche les touches reçues (test)")
    args = ap.parse_args(argv)

    on_windows = sys.platform == "win32"
    on_linux = sys.platform.startswith("linux")
    dry = args.dry_run or not (on_windows or on_linux)
    if on_windows:
        disable_quickedit()
    pin = args.pin or load_or_create_pin(os.path.join(app_dir(), "pin.txt"))
    if dry:
        injector = DryRunInjector()
    elif on_windows:
        injector = WindowsInjector(args.mode)
    else:
        try:
            injector = LinuxInjector()
        except OSError as e:
            print("Impossible de créer le clavier virtuel (%s)." % e)
            print("Lance avec les droits root : sudo python3 receiver.py")
            return 1

    try:
        srv = make_server("0.0.0.0", args.port)
    except OSError as e:
        print("Impossible d'ouvrir le port %d : %s" % (args.port, e))
        input("Appuie sur Entrée pour quitter...") if on_windows else None
        return 1

    print("=" * 52)
    print(" KB Relay - récepteur" + ("  [MODE TEST : rien n'est injecté]" if dry else ""))
    print("=" * 52)
    ips = local_ips()
    print(" Adresse IP de ce PC : " + (", ".join(ips) if ips else "(introuvable)"))
    print(" Port                : %d" % args.port)
    if on_windows and not dry:
        print(" Mode d'injection    : %s" % args.mode)
    print(" Code d'accès        : %s" % pin)
    print(" (à saisir dans l'app Android ; le code est gardé dans pin.txt)")
    print("=" * 52)
    print(" En attente du téléphone... (Ctrl+C pour quitter)\n", flush=True)
    try:
        serve_forever(srv, pin, injector)
    except KeyboardInterrupt:
        pass
    finally:
        if hasattr(injector, "close"):
            injector.close()
        else:
            injector.release_all()
    return 0


if __name__ == "__main__":
    sys.exit(main())
