"""The Windows launcher itself, started by cmd.exe as a double-click does. Skipped on other systems."""
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from kinship.web import Workbench


@unittest.skipUnless(os.name == "nt", "Windows launcher")
class LauncherTests(unittest.TestCase):
    def test_starts_and_opens_the_page_even_when_the_usual_port_is_taken(self):
        blocker = None
        try:
            blocker = Workbench(("127.0.0.1", 8765))
        except OSError:
            pass  # another program has the port already, which is the case to test
        with tempfile.TemporaryDirectory() as folder:
            opened = Path(folder) / "opened.txt"
            browser = Path(folder) / "browser.cmd"  # a stand-in: no real browser window opens
            browser.write_text('@echo off\n>"%~dp0opened.txt" echo %1\n', encoding="ascii")
            system = os.environ["SystemRoot"] + "\\System32"
            env = dict(os.environ, BROWSER=str(browser), PATH=os.pathsep.join([str(Path(sys.executable).parent), system]))
            process = subprocess.Popen([system + "\\cmd.exe", "/d", "/c", str(ROOT / "scripts" / "Launch-Global-Kinship.cmd")],
                                       env=env, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, encoding="utf-8")
            lines = queue.Queue()
            threading.Thread(target=lambda: [lines.put(line) for line in process.stdout], daemon=True).start()
            shown, address = "", None
            try:
                end = time.monotonic() + 60
                while address is None and time.monotonic() < end and (process.poll() is None or not lines.empty()):
                    try:
                        shown += lines.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    address = re.search(r"Local-only workbench: (http://127\.0\.0\.1:\d+)", shown)
                self.assertIsNotNone(address, shown)
                self.assertNotIn(":8765", address[1])
                self.assertIn("Port 8765 is used by another program", shown)
                with urlopen(address[1] + "/api/health", timeout=20) as response:
                    self.assertTrue(json.loads(response.read())["local_only"])
                while not opened.exists() and time.monotonic() < end:
                    time.sleep(0.1)
                time.sleep(0.2)
                self.assertEqual(opened.read_text(encoding="ascii").strip(), address[1])
            finally:
                subprocess.run([system + "\\taskkill.exe", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
                process.wait(timeout=20)
                process.stdout.close()
                if blocker:
                    blocker.server_close()


if __name__ == "__main__":
    unittest.main()
