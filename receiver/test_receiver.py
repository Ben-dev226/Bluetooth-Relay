"""Tests du récepteur (sans Windows) : python -m unittest discover -s receiver -v"""
import ctypes
import os
import socket
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import receiver as r  # noqa: E402


class ResolveTests(unittest.TestCase):
    def test_letter_uses_physical_position(self):
        # AZERTY : la touche "A" physique est en position Q -> keycode Android Q (45), scancode 0x10
        self.assertEqual(r.resolve(45, 0x10), ("sc", 0x10, False))

    def test_letter_without_scancode_falls_back_to_table(self):
        self.assertEqual(r.resolve(29, 0), ("sc", 0x1E, False))   # A

    def test_arrow_is_extended(self):
        self.assertEqual(r.resolve(19, 103), ("sc", 0x48, True))  # évdev 103 != 0x48

    def test_altgr_is_extended_alt(self):
        self.assertEqual(r.resolve(58, 100), ("sc", 0x38, True))

    def test_numpad_enter_vs_enter(self):
        self.assertEqual(r.resolve(66, 28), ("sc", 0x1C, False))
        self.assertEqual(r.resolve(160, 96), ("sc", 0x1C, True))

    def test_iso_key_via_scancode(self):
        self.assertEqual(r.resolve(0, 86), ("sc", 0x56, False))

    def test_print_screen_and_pause_use_vk(self):
        self.assertEqual(r.resolve(120, 99), ("vk", 0x2C, False))
        self.assertEqual(r.resolve(121, 119), ("vk", 0x13, False))

    def test_unknown_key(self):
        self.assertIsNone(r.resolve(999, 0))

    def test_keymap_scancodes_are_valid_and_complete(self):
        for code, (sc, ext) in r.KEYMAP.items():
            self.assertTrue(0 < sc < 0x80, code)
        for kc in list(range(29, 55)) + list(range(7, 17)) + list(range(131, 143)):
            self.assertIn(kc, r.KEYMAP)
        # chaque lettre / chiffre / F-key a un scancode distinct
        sc = [r.KEYMAP[k][0] for k in list(range(29, 55)) + list(range(7, 17)) + list(range(131, 143))]
        self.assertEqual(len(sc), len(set(sc)))


class BuildInputTests(unittest.TestCase):
    FLAGS_UP, EXT, SCAN = r.KEYEVENTF_KEYUP, r.KEYEVENTF_EXTENDEDKEY, r.KEYEVENTF_SCANCODE

    @staticmethod
    def fake_map(sc):
        # AZERTY simulé : 0x10 -> 'A' (0x41) ; flèche haut étendue -> VK_UP ; 0x1D -> VK_LCONTROL
        return {0x10: 0x41, 0xE048: 0x26, 0x2A: 0xA0}.get(sc, 0)

    def test_scan_mode_unchanged(self):
        self.assertEqual(r.build_key_input(("sc", 0x10, False), True, "scan", self.fake_map),
                         (0, 0x10, self.SCAN))
        self.assertEqual(r.build_key_input(("sc", 0x48, True), False, "scan", self.fake_map),
                         (0, 0x48, self.SCAN | self.EXT | self.FLAGS_UP))

    def test_both_mode_sends_vk_and_scan_without_scancode_flag(self):
        self.assertEqual(r.build_key_input(("sc", 0x10, False), True, "both", self.fake_map),
                         (0x41, 0x10, 0))
        self.assertEqual(r.build_key_input(("sc", 0x10, False), False, "both", self.fake_map),
                         (0x41, 0x10, self.FLAGS_UP))
        self.assertEqual(r.build_key_input(("sc", 0x2A, False), True, "both", self.fake_map),
                         (0xA0, 0x2A, 0))

    def test_both_mode_extended_key_uses_e0_prefix(self):
        self.assertEqual(r.build_key_input(("sc", 0x48, True), True, "both", self.fake_map),
                         (0x26, 0x48, self.EXT))

    def test_both_mode_numpad_keeps_scancode_path(self):
        self.assertEqual(r.build_key_input(("sc", 0x4F, False), True, "both", self.fake_map),
                         (0, 0x4F, self.SCAN))

    def test_both_mode_unknown_vk_falls_back_to_scan(self):
        self.assertEqual(r.build_key_input(("sc", 0x56, False), True, "both", self.fake_map),
                         (0, 0x56, self.SCAN))

    def test_vk_keys(self):
        self.assertEqual(r.build_key_input(("vk", 0x2C, False), True, "both", self.fake_map),
                         (0x2C, 0, 0))


class LinuxTests(unittest.TestCase):
    def test_evdev_code_prefers_scancode(self):
        self.assertEqual(r.evdev_code(19, 103), 103)        # Haut
        self.assertEqual(r.evdev_code(45, 16), 16)          # touche physique Q

    def test_evdev_code_fallback_table(self):
        self.assertEqual(r.evdev_code(29, 0), 0x1E)          # A
        self.assertEqual(r.evdev_code(19, 0), 103)           # Haut (étendue)
        self.assertEqual(r.evdev_code(160, 0), 96)           # Entrée du pavé num
        self.assertIsNone(r.evdev_code(999, 0))

    def test_uinput_events_written(self):
        import struct as st
        rd, wr = os.pipe()
        inj = r.LinuxInjector(fd=wr)
        inj.key(59, 42, True)
        inj.key(29, 30, True)
        inj.release_all()
        os.close(wr)
        data = os.read(rd, 4096)
        size = st.calcsize("llHHi")
        evs = [st.unpack("llHHi", data[i:i + size])[2:] for i in range(0, len(data), size)]
        self.assertEqual(evs[:4], [(1, 42, 1), (0, 0, 0), (1, 30, 1), (0, 0, 0)])
        released = {e[1] for e in evs[4:] if e[0] == 1 and e[2] == 0}
        self.assertEqual(released, {42, 30})

    def test_uinput_struct_sizes(self):
        import struct as st
        self.assertEqual(st.calcsize("HHHH80sI"), 92)         # 0x5C dans UI_DEV_SETUP
        self.assertEqual(st.calcsize("llHHi"), 24 if st.calcsize("l") == 8 else 16)


class StructTests(unittest.TestCase):
    def test_input_struct_size_matches_windows(self):
        expected = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
        self.assertEqual(ctypes.sizeof(r.INPUT), expected)
        self.assertEqual(ctypes.sizeof(r.KEYBDINPUT), 24 if expected == 40 else 16)


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.pin = "12345678"
        self.inj = r.DryRunInjector(quiet=True)
        self.srv = r.make_server("127.0.0.1", 0)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=r.serve_forever,
                         args=(self.srv, self.pin, self.inj, False), daemon=True).start()

    def tearDown(self):
        self.srv.close()
        time.sleep(0.1)

    def connect(self, auth):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        f = s.makefile("rb")
        s.sendall(("AUTH %s\n" % auth).encode())
        return s, f, f.readline().strip()

    def wait_events(self, n):
        for _ in range(100):
            if len(self.inj.events) >= n:
                break
            time.sleep(0.02)

    def test_wrong_pin_is_rejected(self):
        s, f, reply = self.connect("00000000")
        self.assertEqual(reply, b"NO")
        s.close()
        self.assertEqual(self.inj.events, [])

    def test_keys_are_injected(self):
        s, f, reply = self.connect(self.pin)
        self.assertEqual(reply, b"OK")
        s.sendall(b"D 29 30\nU 29 30\nP\n")
        self.assertEqual(f.readline().strip(), b"P")
        self.wait_events(2)
        self.assertEqual(self.inj.events,
                         [(("sc", 30, False), True), (("sc", 30, False), False)])
        s.close()

    def test_keys_released_when_phone_disconnects(self):
        s, f, reply = self.connect(self.pin)
        self.assertEqual(reply, b"OK")
        s.sendall(b"D 59 42\nD 29 30\n")      # Maj + A maintenues
        self.wait_events(2)
        f.close()                              # makefile() garde la socket ouverte
        s.close()
        self.wait_events(4)
        ups = [e for e in self.inj.events if e[1] is False]
        self.assertEqual({e[0] for e in ups}, {("sc", 42, False), ("sc", 30, False)})

    def test_second_phone_gets_busy_and_garbage_is_ignored(self):
        s1, f1, reply1 = self.connect(self.pin)
        self.assertEqual(reply1, b"OK")
        s1.sendall(b"hello\nD x y\nD\n\n")
        s2, f2, reply2 = self.connect(self.pin)
        self.assertEqual(reply2, b"BUSY")
        s1.sendall(b"D 66 28\n")
        self.wait_events(1)
        self.assertEqual(self.inj.events, [(("sc", 28, False), True)])
        s1.close()
        s2.close()


if __name__ == "__main__":
    unittest.main()
