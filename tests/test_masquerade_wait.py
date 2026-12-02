#!/usr/bin/env python3
"""Test NAT rule transitions without accessing the host firewall."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'overlay/usr/local/sbin/openvpn-masquerade'

class MasqueradeWait(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.state = self.dir / 'state'
        self.log = self.dir / 'calls'
        self.config = self.dir / 'server.conf'
        self.config.write_text('server 10.8.0.0 255.255.255.0\n')
        ip = self.dir / 'ip'
        ip.write_text('#!/bin/sh\necho "default via 10.0.0.1 dev lo"\n')
        ip.chmod(0o755)
        firewall = self.dir / 'iptables'
        firewall.write_text('''#!/bin/bash
printf '%s\\n' "$*" >> "$CALLS"
[[ $1 == -w && $2 == 10 ]] || exit 99
case " $* " in
  *" -C "*) exit "$CHECK_STATUS" ;;
  *" -A "*) exit "$ADD_STATUS" ;;
  *" -D "*) exit "$DELETE_STATUS" ;;
esac
exit 98
''')
        firewall.chmod(0o755)
        script = SCRIPT.read_text().replace('/run/openvpn-masquerade.interface', str(self.state)).replace('/etc/openvpn/server.conf', str(self.config)).replace('/usr/sbin/ip ', str(ip) + ' ').replace('/usr/sbin/iptables ', str(firewall) + ' ')
        self.script = self.dir / 'masquerade'
        self.script.write_text(script)
        self.script.chmod(0o755)

    def run_rule(self, action, check=0, add=0, delete=0):
        env = dict(os.environ, CALLS=str(self.log), CHECK_STATUS=str(check), ADD_STATUS=str(add), DELETE_STATUS=str(delete))
        return subprocess.run([str(self.script), action], env=env, capture_output=True, text=True)

    def calls(self):
        return self.log.read_text().splitlines()

    def test_start_adds_missing_rule_and_repeat_is_idempotent(self):
        self.assertEqual(self.run_rule('start', check=1).returncode, 0)
        self.assertEqual(self.run_rule('start', check=0).returncode, 0)
        self.assertTrue(self.state.exists())
        calls = self.calls()
        self.assertEqual(len(calls), 3)
        self.assertIn(' -C ', ' ' + calls[0] + ' ')
        self.assertIn(' -A ', ' ' + calls[1] + ' ')
        self.assertIn(' -C ', ' ' + calls[2] + ' ')
        self.assertTrue(all(c.startswith('-w 10 ') for c in calls))

    def test_stop_deletes_existing_rule_and_repeat_is_idempotent(self):
        self.state.write_text('lo 10.8.0.0/255.255.255.0\n')
        self.assertEqual(self.run_rule('stop', check=0).returncode, 0)
        self.assertEqual(self.run_rule('stop', check=0).returncode, 0)
        self.assertFalse(self.state.exists())
        calls = self.calls()
        self.assertEqual(len(calls), 2)
        self.assertIn(' -C ', ' ' + calls[0] + ' ')
        self.assertIn(' -D ', ' ' + calls[1] + ' ')
        self.assertTrue(all(c.startswith('-w 10 ') for c in calls))

    def test_failed_add_preserves_failure_and_subsequent_start_can_retry(self):
        self.assertEqual(self.run_rule('start', check=1, add=4).returncode, 4)
        self.assertFalse(self.state.exists())
        self.assertEqual(self.run_rule('start', check=1, add=0).returncode, 0)
        self.assertTrue(self.state.exists())

    def test_failed_delete_preserves_state_for_retry(self):
        self.state.write_text('lo 10.8.0.0/255.255.255.0\n')
        self.assertEqual(self.run_rule('stop', delete=4).returncode, 4)
        self.assertTrue(self.state.exists())
        self.assertEqual(self.run_rule('stop', delete=0).returncode, 0)
        self.assertFalse(self.state.exists())

if __name__ == '__main__':
    unittest.main()
