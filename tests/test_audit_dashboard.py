import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
class AuditDashboard(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.html=(ROOT/'dashboard.html').read_text()
    def test_no_external_fonts(self):
        self.assertNotIn('fonts.googleapis.com',self.html)
        self.assertNotIn('fonts.gstatic.com',self.html)
    def test_css_brace_fixed(self):
        self.assertNotIn('font:inherit}min-height',self.html)
    def test_counts_escaped(self):
        self.assertIn('esc(num(c.total)||0)',self.html)
    def test_drive_command_validated(self):
        self.assertIn('/^[A-Z]:$/i',self.html)
    def test_version_stamp(self):
        self.assertIn('id="buildStamp"',self.html)
        self.assertIn('emb.version',self.html)
    def test_bridge_restores_disabled(self):
        self.assertIn('priorDisabled',self.html)
    def test_ack_checked_in_handler(self):
        self.assertIn('if(!appUpdatesAck)',self.html)
    def test_history_sanitised(self):
        self.assertIn('function safeScore',self.html)
        self.assertIn('function safeGrade',self.html)
