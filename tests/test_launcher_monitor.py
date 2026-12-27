import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from launcher_monitor import container_memory, host_rows, rates


class MonitorTests(unittest.TestCase):
    def test_filters_by_executable_and_keeps_third_party_daemons(self):
        rows = host_rows(f"""1 0 0 3 123 /sbin/launchd
2 1 501 14 512 /System/Applications/Mail.app/Contents/MacOS/Mail
3 1 0 7 1024 /Library/PrivilegedHelperTools/com.vendor.helper
4 1 501 12 4000 /Applications/Example App.app/Contents/MacOS/Example Helper
5 {os.getpid()} 501 12 300 /usr/local/bin/docker
6 1 501 120 42 /opt/homebrew/bin/docker""")
        self.assertEqual([row['name'] for row in rows], ['com.vendor.helper','Example Helper','docker'])
        self.assertEqual(rows[1]['ram'], 4000*1024)
        self.assertIn('Example App',rows[1]['detail'])
        self.assertEqual(rows[2]['cpu'],120)

    def test_deltas_and_container_units(self):
        self.assertEqual(rates((2,(100,20),1000),(4,(140,30),1040)),(75,20))
        self.assertEqual(rates((2,(100,20),1000),(4,(5,1),10)),(None,None))
        self.assertEqual(container_memory('256MiB / 8GiB'),256*1024**2)
        self.assertEqual(container_memory('1.5GB / 4GB'),1500000000)
