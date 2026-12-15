"""Offline regression for short-lived downloads and console-only live status."""
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from xeHentai.util.logger import Logger
from xeHentai.worker import TransferMeter


class DownloadStatusTests(unittest.TestCase):
    def test_cancel_during_scan_does_not_wait_for_unstarted_downloaders(self):
        from types import SimpleNamespace
        from xeHentai.worker import Monitor
        task = SimpleNamespace(guid='fixture', meta={'finished':1,'total':4})
        monitor = Monitor(None,None,Logger(console=False),task,exit_check=lambda _:True)
        monitor.set_vote_ns(['down-1','down-2'])
        monitor.set_title=lambda text: None
        with patch('xeHentai.worker.time.sleep', side_effect=AssertionError('reserved worker cannot exit')):
            monitor._monitor_download()

    def test_bursts_survive_worker_idle_and_expire_without_more_callbacks(self):
        # Several threads can empty the queue between two 5 s log samples.
        with patch('xeHentai.worker.time.monotonic', return_value=0) as clock:
            meter = TransferMeter()
            for when in (0.2, 0.4, 0.6, 0.8):
                clock.return_value = when
                meter.add(1024)
            clock.return_value = 5
            self.assertEqual(meter.sample(), (4096 / 5, 4096 / 5, 4.2))
            clock.return_value = 10
            self.assertEqual(meter.sample(), (0, 4096 / 10, 9.2))
            self.assertEqual(TransferMeter().sample(), (0, 0, None))

    def test_short_window_and_long_pause(self):
        with patch('xeHentai.worker.time.monotonic', return_value=0) as clock:
            meter = TransferMeter()
            clock.return_value = 1
            meter.add(500)
            meter.add(500)
            clock.return_value = 2
            self.assertEqual(meter.sample(), (500, 500, 1))
            clock.return_value = 99
            meter.add(200)
            clock.return_value = 100
            self.assertEqual(meter.sample(), (40, 12, 1))

    def test_status_does_not_pollute_files_or_cover_warnings(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()) as out:
            log = Logger()
            path = Path(tmp) / 'log.txt'
            log.set_logfile(str(path))
            self.addCleanup(log.cleanup)
            self.assertFalse(log.show_download('a', 'hidden'))
            log.isatty = True
            with patch('shutil.get_terminal_size', return_value=os.terminal_size((40, 20))):
                self.assertTrue(log.show_download('a', '下载 123/200 ' + '页' * 40))
                log.info('snapshot', _console=False)
                log.warning('warning')
                self.assertTrue(log.show_download('b', 'next'))
                log.clear_download('a')
                self.assertTrue(out.getvalue().endswith('next'))
                log.clear_download('b')
                self.assertTrue(out.getvalue().endswith('\r'))
                log.live_download = False
                self.assertFalse(log.show_download('b', 'hidden'))
            log.cleanup()
            raw = out.getvalue()
            self.assertIn('下载 123/200', raw)
            self.assertNotIn('页' * 16, raw)
            self.assertIn('\rWARN', raw)
            self.assertNotIn('snapshot', raw)
            self.assertNotIn('hidden', raw)
            saved = path.read_text(encoding='utf-8')
            self.assertIn('snapshot', saved)
            self.assertIn('warning', saved)
            self.assertNotIn('下载', saved)
            self.assertNotIn('next', saved)
