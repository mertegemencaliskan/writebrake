"""Run: python3 tests/test_writebrake.py
Memory figures are invented. Only programs started by these tests are ever paused. The last test writes about 40 MB."""
import importlib.machinery, importlib.util, json, os, signal, subprocess, sys, tempfile, time, unittest
from pathlib import Path

HOME = tempfile.mkdtemp()
os.environ['WRITEBRAKE_HOME'] = HOME
TOOL = str(Path(__file__).resolve().parent.parent / 'writebrake')
sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader('writebrake', TOOL)
wb = importlib.util.module_from_spec(importlib.util.spec_from_loader('writebrake', loader))
loader.exec_module(wb)
GB = wb.GB


def state(p):
    return subprocess.run(['/bin/ps', '-o', 'stat=', '-p', str(p.pid)], capture_output=True, text=True).stdout.strip()[:1]


class Base(unittest.TestCase):
    def setUp(self):
        wb.HOME = Path(tempfile.mkdtemp(dir=HOME))
        self.t, self.room, self.swap, self.said = 1e6, 12.0, 0, []
        self.conf = dict(wb.SETTINGS, pause=True)
        self.p = self.program('import time; time.sleep(120)')
        self.why_not = ''
        self.pauses = wb.Pauses(self.conf, self.said.append, lambda: self.t)

    def program(self, code):
        p = subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.DEVNULL)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        return p

    def log(self):
        f = wb.HOME / 'events.jsonl'
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


class Memory(Base):
    def setUp(self):
        super().setUp()
        self.mem = {self.p.pid: GB}
        self.day = wb.new_day('2026-01-01')
        self.guard = wb.MemoryGuard(self.conf, self.pauses, self.day, lambda: self.t, lambda: (self.room, self.swap), lambda: dict(self.mem), lambda p, c: self.why_not)

    def go(self, n, room=0, grow=0, swap=0):
        for _ in range(n):
            self.t += 1
            self.room += room
            self.mem[self.p.pid] += int(grow * GB)
            self.swap += int(swap * 1e6)
            self.guard.look()

    def test_calm_does_nothing(self):
        self.go(40)
        self.assertEqual(self.log(), [])

    def test_slow_growth_with_room_does_nothing(self):
        self.go(40, -.1, .1)
        self.assertEqual(self.log(), [])

    def test_pauses_before_swap_and_goes_on(self):
        self.go(5)
        self.go(10, -1, 1)
        self.assertEqual([x['what'] for x in self.log()], ['paused'])
        self.assertEqual(state(self.p), 'T')
        self.assertEqual(len(self.said), 1)
        self.room = 9
        self.go(1)
        self.assertEqual(self.log()[-1]['what'], 'goes on')
        self.assertNotEqual(state(self.p), 'T')

    def test_never_paused_for_ever(self):
        self.go(5)
        self.go(10, -1, 1)
        self.go(60 * 16)                                       # memory stays low
        self.assertNotEqual(state(self.p), 'T')

    def test_watch_only(self):
        self.conf['pause'] = False
        self.go(5)
        self.go(10, -1, 1)
        self.assertEqual({x['what'] for x in self.log()}, {'would pause'})
        self.assertNotEqual(state(self.p), 'T')

    def test_protected_is_left_alone(self):
        self.why_not = 'an app with a window'
        self.go(5)
        self.go(10, -1, 1)
        self.assertEqual({x['what'] for x in self.log()}, {'left alone'})
        self.assertNotEqual(state(self.p), 'T')

    def test_your_command_runs_once(self):
        self.conf['when_low'] = "/usr/bin/touch '%s/it ran'" % wb.HOME
        self.go(5)
        self.go(12, -1, 1)
        time.sleep(.5)
        self.assertTrue((wb.HOME / 'it ran').exists())
        self.assertEqual(sum(x['what'] == 'your command' for x in self.log()), 1)

    def test_swap_is_counted(self):
        self.go(5)
        self.go(3, 0, 0, 10)
        self.assertEqual(self.day['swap'], 30e6)

    def test_after_a_crash_everything_goes_on(self):
        self.go(5)
        self.go(10, -1, 1)
        self.assertEqual(state(self.p), 'T')
        wb.Pauses(self.conf, self.said.append).resume()        # a new watcher, only the file knows
        self.assertNotEqual(state(self.p), 'T')

    def test_reused_number_is_not_touched(self):
        wb.save(wb.HOME / 'paused.json', [dict(pid=self.p.pid, start=1, name='x', kind='memory', at=0, until=0)])
        os.kill(self.p.pid, signal.SIGSTOP)
        time.sleep(.1)
        wb.Pauses(self.conf, self.said.append).resume()
        self.assertEqual(state(self.p), 'T')

    def test_external_resume_syncs_running_watcher(self):
        p2 = self.program('import time; time.sleep(120)')
        self.assertTrue(self.pauses.pause(self.p.pid, 'memory', 'low', self.t + 60))
        wb.Pauses(self.conf, self.said.append, lambda: self.t).resume()
        self.assertFalse(self.pauses.has(self.p.pid))
        self.assertTrue(self.pauses.pause(p2.pid, 'memory', 'low', self.t + 60))
        self.assertEqual([x['pid'] for x in wb.load(wb.HOME / 'paused.json', [])], [p2.pid])
        self.pauses.resume()
        self.assertEqual(sum(x['what'] == 'goes on' and x['name'] == wb.name_of(self.p.pid) for x in self.log()), 2)


class Writes(Base):
    def setUp(self):
        super().setUp()
        self.guard = wb.WriteGuard(self.conf, self.pauses, lambda: self.t, lambda p, c: self.why_not)

    def minutes(self, n, gb, ssd=None, swap=0, external=0, own=None):
        for _ in range(n):
            self.t += 60
            self.guard.minute(dict(ssd=(gb if ssd is None else ssd) * 1e9, swap=swap * 1e9, seconds=60, programs={'job': gb * 1e9}, external={'job': external * 1e9},
                                   by={self.p.pid: ('job', (gb + external if own is None else own) * 1e9)}))

    def test_normal_writes_do_nothing(self):
        self.minutes(30, .1)
        self.assertEqual(self.log(), [])

    def test_runaway_writer_is_paused(self):
        self.minutes(4, 1)
        self.assertEqual([x['what'] for x in self.log()], ['paused'])
        self.assertEqual(state(self.p), 'T')

    def test_drive_counter_must_agree(self):
        self.minutes(10, 1, ssd=.05)                           # for example a mounted disk image on another drive
        self.assertEqual(self.log(), [])

    def test_swap_does_not_blame_a_writer(self):
        self.minutes(10, 1, ssd=1, swap=.95)
        self.assertEqual(self.log(), [])

    def test_external_drive_is_no_proof(self):
        self.minutes(4, 1, external=5, own=5)
        self.assertEqual({x['what'] for x in self.log()}, {'left alone'})

    def test_reused_pid_is_not_paused_for_old_writes(self):
        for _ in range(4):
            self.t += 60
            self.guard.minute(dict(ssd=1e9, swap=0, seconds=60, programs={'job': 1e9}, external={}, by={self.p.pid: ('job', 1e9, 1)}))
        self.assertEqual({x['what'] for x in self.log()}, {'left alone'})
        self.assertNotEqual(state(self.p), 'T')


class Rules(Base):
    def test_who_may_be_paused(self):
        self.assertEqual(wb.verdict(self.p.pid, self.conf), '')
        self.conf['never_pause'] = [wb.name_of(self.p.pid)]
        self.assertIn('never', wb.verdict(self.p.pid, self.conf))

    def test_itself_parents_and_macos(self):
        self.assertTrue(wb.verdict(os.getpid(), self.conf))
        self.assertTrue(wb.verdict(os.getppid(), self.conf))
        self.assertTrue(wb.verdict(1, self.conf))
        sleeper = subprocess.Popen(['/bin/sleep', '20'])
        self.addCleanup(sleeper.wait)
        self.addCleanup(sleeper.kill)
        self.assertEqual(wb.verdict(sleeper.pid, self.conf), 'part of macOS')
        self.conf['may_pause'] = ['sleep']
        self.assertEqual(wb.verdict(sleeper.pid, self.conf), 'part of macOS')

    def test_protected_names(self):
        for n in ('claude', 'codex', 'postgres', 'redis-server', 'restic', 'my_backup.py', 'mcp-server.js', 'git-remote-https'):
            self.assertTrue(wb.NEVER.search(n), n)
        for n in ('train.py', 'python -m mlx_lm.lora', 'convert.py', 'ffmpeg'):
            self.assertFalse(wb.NEVER.search(n), n)

    def test_bad_settings_are_ignored(self):
        wb.save(wb.HOME / 'settings.json', dict(low_gb='much', pause=1, calm_gb=9, extra=1))
        s = wb.settings()
        self.assertEqual((s['low_gb'], s['pause'], s['calm_gb'], 'extra' in s), (3.0, False, 9, False))

    def test_disk_image_on_another_drive_is_not_counted(self):
        w = wb.Writers()
        w.add, w.by, w.base = {1: ['diskimages-helper', 5 * 10**15, 0, 0], 2: ['job', 1000, 0, 0]}, {}, (wb.ssd_bytes() - 10**6, wb.memory()[1], time.time() - 1)
        r = w.take()
        self.assertLessEqual(sum(r['programs'].values()), r['ssd'])
        self.assertEqual(r['programs']['job'], 1000)

    def test_memory_figures_match_vm_stat(self):
        out = subprocess.run(['/usr/bin/vm_stat'], capture_output=True, text=True).stdout
        pages = int(wb.re.search(r'Swapouts:\s+(\d+)', out)[1])
        self.assertLess(abs(wb.memory()[1] / wb.PAGE - pages), 100000)


WATCHER = '''
import importlib.machinery as m, importlib.util as u
l = m.SourceFileLoader('w', %r); w = u.module_from_spec(u.spec_from_loader('w', l)); l.exec_module(w)
w.watch(45, minute=3, judge=lambda pid, conf: '' if pid == %d else 'not part of this test')
'''
WRITER = '''
import os, time
time.sleep(4); f = open(%r, 'wb')
for i in range(56): f.seek(0); f.write(os.urandom(2000000)); f.flush(); os.fsync(f.fileno()); time.sleep(.5)
time.sleep(60)
'''


class Real(unittest.TestCase):
    def test_real_writer_is_seen_paused_and_goes_on(self):
        """the whole watcher against one real writer; its judge refuses every other program on this Mac"""
        home = Path(tempfile.mkdtemp(dir=HOME))
        wb.save(home / 'settings.json', dict(pause=True, write_gb=.01, write_minutes=1, notify=False))
        folder = Path(tempfile.mkdtemp(prefix='writebrake_test_', dir=str(Path.home() / 'Library/Caches')))      # surely the internal SSD
        writer = subprocess.Popen([sys.executable, '-c', WRITER % str(folder / 'x')])
        watcher = subprocess.Popen([sys.executable, '-B', '-c', WATCHER % (TOOL, writer.pid)], env=dict(os.environ, WRITEBRAKE_HOME=str(home)))
        try:
            end = time.time() + 30
            while state(writer) != 'T' and time.time() < end:
                time.sleep(.3)
            self.assertEqual(state(writer), 'T')
            watcher.terminate()                                # a watcher that ends leaves nobody paused
            self.assertEqual(watcher.wait(15), 0)
            self.assertNotEqual(state(writer), 'T')
            self.assertEqual(json.loads((home / 'paused.json').read_text()), [])
        finally:
            for x in (writer, watcher):
                x.kill()
                x.wait()
            if (folder / 'x').exists():
                (folder / 'x').unlink()
            folder.rmdir()


class DriveLog(unittest.TestCase):
    def setUp(self):
        wb.HOME = Path(tempfile.mkdtemp(dir=HOME))
        self.t = time.mktime((2026, 1, 1, 12, 0, 0, 0, 0, -1))
        self.d = dict(id='a', disk='disk9', model='Test', internal=False, since=100, wrote=int(9e9))
        self.total = (int(5e12), 1)

    def look(self, wrote=None, minutes=1, drives=None, **k):
        self.t += 60 * minutes
        self.d.update(k, wrote=int(wrote if wrote is not None else self.d['wrote']))
        return wb.log_drives(lambda: [dict(self.d)] if drives is None else drives, lambda d: 'Backup', lambda d: self.total, lambda: self.t)['drives']['a']

    def test_counts_growth_not_the_past(self):
        e = self.look()
        self.assertEqual((e['today'], e['name'], e['life'], e['worn']), (0, 'Backup', 5e12, 1))
        e = self.look(12e9)
        self.assertEqual((e['today'], e['counted'], e['life']), (3e9, 3e9, 5.003e12))

    def test_plugged_in_again_starts_at_zero(self):
        self.look()
        self.assertEqual(self.look(2e9, since=5000)['today'], 2e9)
        self.assertEqual(self.look(1e9)['today'], 3e9)

    def test_a_new_day_starts_at_zero_and_the_total_stays(self):
        self.look()
        self.look(10e9)
        e = self.look(12e9, minutes=24 * 60)
        self.assertEqual((e['today'], e['counted']), (2e9, 3e9))

    def test_unplugged_stays_in_the_log(self):
        self.look()
        e = self.look(drives=[])
        self.assertFalse(e['connected'])
        self.assertTrue(self.look()['connected'])

    def test_no_lifetime_when_the_drive_does_not_answer(self):
        self.total = (None, None)
        self.assertNotIn('life', self.look())

    def test_quiet_drives_do_not_write_the_log(self):
        self.look()
        f = wb.HOME / 'drives.json'
        before = f.stat().st_ino
        self.look(9.01e9)
        self.assertEqual(f.stat().st_ino, before)
        self.assertEqual(self.look(9.06e9)['today'], 6e7)
        self.assertNotEqual(f.stat().st_ino, before)

    def test_the_real_internal_drive(self):
        d = [x for x in wb.plugged() if x['internal']]
        self.assertEqual(len(d), 1)
        self.assertLess(abs(d[0]['wrote'] - wb.ssd_bytes()), 2e9)


if __name__ == '__main__':
    unittest.main()
