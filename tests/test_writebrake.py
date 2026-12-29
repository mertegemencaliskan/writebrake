"""Run: python3 -B tests/test_writebrake.py
Only programs started by these tests are ever paused. The writer sends at most 32 MB."""
import contextlib, importlib.machinery, importlib.util, io, json, os, signal, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest.mock import Mock, patch

scratch = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
HOME = scratch.name
unittest.addModuleCleanup(scratch.cleanup)
os.environ['WRITEBRAKE_HOME'] = HOME
TOOL = str(Path(__file__).resolve().parent.parent / 'writebrake')
sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader('writebrake', TOOL)
wb = importlib.util.module_from_spec(importlib.util.spec_from_loader('writebrake', loader))
loader.exec_module(wb)
GB = wb.GB


def state(p, wait_for=None):
    deadline = time.monotonic() + 1
    while True:
        result = subprocess.run(['/bin/ps', '-o', 'stat=', '-p', str(p.pid)], capture_output=True, text=True).stdout.strip()[:1]
        if not wait_for or result == wait_for or time.monotonic() >= deadline:
            return result
        time.sleep(.01)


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
        popen, children = subprocess.Popen, []
        with patch.object(wb.subprocess, 'Popen', side_effect=lambda *a, **kw: children.append(popen(*a, **kw))) as run:
            self.go(12, -1, 1)
        for child in children:
            child.wait()
        run.assert_called_once()
        self.assertTrue((wb.HOME / 'it ran').exists())
        self.assertEqual(sum(x['what'] == 'your command' for x in self.log()), 1)

    def test_swap_is_counted(self):
        self.go(5)
        self.go(3, 0, 0, 10)
        self.assertEqual(self.guard.room[-1][2] - self.guard.room[0][2], 30e6)
        wb.add(self.day, dict(ssd=50e6, swap=30e6, programs={}, seconds=8))
        self.assertEqual(self.day['swap'], 30e6)

    def test_loaded_programs_that_no_longer_grow(self):
        self.mem[self.p.pid] = 26 * GB
        self.room = 5
        self.go(25)
        self.go(8, swap=300)                                   # under 3 GB of swap: not yet
        self.assertEqual(self.log(), [])
        self.go(8, swap=300)
        self.assertEqual([x['what'] for x in self.log()], ['paused'])
        self.assertIn('keeps swapping', self.log()[0]['why'])

    def test_a_protected_giant_is_named(self):
        self.mem[self.p.pid] = 26 * GB
        self.room, self.why_not = 5, 'an app'
        self.go(25)
        self.go(12, swap=300)
        self.assertEqual(len(self.said), 1)
        self.assertIn('Quit one of these', self.said[0])

    def test_new_or_reused_pid_is_not_growth(self):
        self.go(2)
        self.mem.clear()
        self.guard.look()
        self.mem[self.p.pid] = 4 * GB
        self.room = 1
        self.go(1)
        self.assertEqual(self.log(), [])

    def test_changed_start_is_not_growth(self):
        with patch.object(wb, 'started', return_value=1):
            self.go(3)
        self.room = 1
        self.go(1, grow=4)
        self.assertEqual(self.log(), [])

    def test_pause_clock_change(self):
        self.pauses.pause(self.p.pid, 'memory', 'low', self.t + 60)
        self.t -= 3600
        self.pauses.resume()
        self.assertGreaterEqual(self.log()[-1]['after_s'], 0)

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
        self.assertEqual(sum(x['what'] == 'goes on' for x in self.log()), 2)


class Budget(Base):
    def test_limits_follow_the_drive(self):
        normal, most = wb.day_limits(994e9, 30e12, 3652)
        self.assertEqual((round(normal / 1e9), round(most / 1e9)), (59, 147))
        self.assertLess(30e12 + most * 3652, 994e9 * 600)      # even the most, every day, stays inside the usual promise
        self.assertLess(wb.day_limits(250e9, 0, 3652)[0], normal)
        self.assertGreater(wb.day_limits(994e9, 900e12, 3652)[0], 0)   # an old drive still gets a limit

    def test_downloads_raise_it_loops_do_not(self):
        got = wb.downloaded({'curl': 9, 'Google Chrome': 5, 'loop.py': 50, 'wiki.py': 7},
                            {'Google Chrome': {'Google Chrome → ~/Downloads': 3, 'Google Chrome → ~/Library/Caches': 2}, 'loop.py': {'loop.py → ~/x': 50}}, ['wiki.py'])
        self.assertEqual(got, 19)

    def test_one_line_a_day_and_never_over_the_most(self):
        wb.save(wb.HOME / 'drives.json', dict(drives=dict(a=dict(internal=True, connected=True, first=int(wb.time.time()), counted=0, life=30 * 10 ** 12, worn=1))))
        day = wb.new_day('2026-01-01')
        day.update(ssd=10 ** 15, programs={'loop.py': 10 ** 15 - 5, 'curl': 5})
        for _ in range(3):
            wb.over_budget(day, self.conf, self.pauses)
        self.assertEqual([x['what'] for x in self.log()], ['over the day limit'])
        self.assertIn('loop.py', self.said[0])
        day['programs'] = {'curl': 10 ** 15}
        b = wb.budget(day, self.conf)
        self.assertEqual(b['limit'], b['most'])


class Writes(Base):
    def setUp(self):
        super().setUp()
        self.guard = wb.WriteGuard(self.conf, self.pauses, lambda: self.t, lambda p, c: self.why_not)

    def minutes(self, n, gb, ssd=None, swap=0, external=0, own=None):
        for _ in range(n):
            self.t += 60
            self.guard.minute(dict(ssd=(gb if ssd is None else ssd) * 1e9, swap=swap * 1e9, seconds=60, programs={'job': gb * 1e9}, external={'job': external * 1e9},
                                   by={self.p.pid: ('job', (gb + external if own is None else own) * 1e9, wb.started(self.p.pid))}))

    def test_normal_writes_do_nothing(self):
        self.minutes(30, .1)
        self.assertEqual(self.log(), [])

    def test_runaway_writer_is_paused(self):
        self.minutes(4, 1)
        self.assertEqual([x['what'] for x in self.log()], ['paused'])
        self.assertEqual(state(self.p), 'T')

    def test_one_pid_must_cross_the_limit(self):
        self.minutes(4, 1, own=.4)
        self.assertNotEqual(state(self.p), 'T')

    def test_two_confirmations_for_same_pid(self):
        self.assertEqual(state(self.p, 'S'), 'S')             # let the child finish starting
        self.minutes(3, 1, own=0)
        self.minutes(1, 3)
        self.assertEqual(self.log(), [])
        self.assertNotEqual(state(self.p), 'T')
        self.minutes(1, 1)
        self.assertEqual([x['what'] for x in self.log()], ['paused'])
        self.assertEqual(state(self.p, 'T'), 'T')

    def test_same_bytes_cannot_confirm_two_processes(self):
        other = self.program('import time; time.sleep(20)')
        for _ in range(4):
            self.t += 60
            self.guard.minute(dict(ssd=1e9, swap=0, seconds=60, programs={'job': 1e9}, external={},
                                   by={p.pid: ('job', 1e9, wb.started(p.pid)) for p in (self.p, other)}))
        self.assertNotEqual(state(self.p), 'T')
        self.assertNotEqual(state(other), 'T')

    def test_sleep_gap(self):
        for _ in range(4):
            self.t += 60
            self.guard.minute(dict(ssd=1e9, swap=0, seconds=60, start=self.t - 3600, at=self.t, programs={'job': 1e9},
                                   external={}, by={self.p.pid: ('job', 1e9, wb.started(self.p.pid))}))
        self.assertNotEqual(state(self.p), 'T')

    def test_missing_pid_start_is_not_proof(self):
        for _ in range(4):
            self.t += 60
            self.guard.minute(dict(ssd=1e9, swap=0, seconds=60, programs={'job': 1e9}, external={}, by={self.p.pid: ('job', 1e9)}))
        self.assertNotEqual(state(self.p), 'T')

    def test_mixed_minutes_are_not_proof(self):
        for _ in range(4):
            self.minutes(1, 1, ssd=.01)
            self.minutes(1, .05, ssd=3, own=0)
        self.assertNotEqual(state(self.p), 'T')

    def test_stale_window_and_clock_jump(self):
        self.minutes(1, 3)
        self.t -= 999
        self.minutes(1, .1)
        self.assertEqual(self.log(), [])
        self.minutes(1, 3)
        self.t += 3600
        self.minutes(1, 3)
        self.assertEqual(self.log(), [])

    def test_recheck_after_verdict(self):
        self.guard.judge = lambda p, c: setattr(wb, 'started', lambda p: 1) or ''
        with patch.object(wb, 'started', wb.started):
            self.minutes(4, 1)
        self.assertNotEqual(state(self.p), 'T')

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

    def test_invalid_thresholds(self):
        wb.save(wb.HOME / 'settings.json', dict(low_gb=float('inf'), write_gb=True, write_minutes=-1))
        self.assertEqual(wb.settings(), wb.SETTINGS)

    def test_decimal_drive_and_binary_memory(self):
        self.assertEqual((wb.size(10**9), wb.size(10**12)), ('1.0 GB', '1.00 TB'))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            wb.main(['status'])
        self.assertIn('GiB', out.getvalue())

    def test_memory_figures_match_vm_stat(self):
        out = subprocess.run(['/usr/bin/vm_stat'], capture_output=True, text=True).stdout
        pages = int(wb.re.search(r'Swapouts:\s+(\d+)', out)[1])
        self.assertLess(abs(wb.memory()[1] / wb.PAGE - pages), 100000)


class Accounting(unittest.TestCase):
    def setUp(self):
        wb.HOME = Path(tempfile.mkdtemp(dir=HOME))

    def take(self, claims, ssd=100, swap=10, files=70, image=0):
        samples = [(100, {'disk3s5': 200}, {'disk4': 0}),
                   (None if ssd is None else 100 + ssd, {} if files is None else {'disk3s5': 200 + files}, {'disk4': image})]
        with patch.object(wb, '_ssd', side_effect=samples, create=True), patch.object(wb, 'ssd_bytes', side_effect=[100, samples[1][0]]), \
             patch.object(wb, 'memory', side_effect=[(10, 40), (10, 40 + swap)]), patch.object(wb.Writers, 'look'):
            w = wb.Writers()
            w.add = claims
            r = w.take()
        self.assertEqual(r['ssd'], max(0, ssd or 0))
        self.assertEqual(r['swap'] + sum(r['programs'].values()) + r['unnamed'], r['ssd'])
        self.assertGreaterEqual(min(r['unnamed'], r['swap'], *r['programs'].values()), 0)
        return r

    def test_kernel_not_sent(self):
        r = self.take({1: [wb.KERNEL, 700, 300, 9000], 2: ['job', 55, 4, 0]})
        self.assertEqual((r['programs'], r['unnamed'], r['external']['job']), ({wb.KERNEL: 20, 'job': 55}, 15, 4))
        self.assertEqual(self.take({})['programs'], {wb.KERNEL: 20})

    def test_disk_image_on_another_drive_is_not_counted(self):
        r = self.take({1: ['diskimages-helper', 5 * 10**15, 0, 0], 2: ['job', 1000, 0, 0]}, 10**6, 0, 1000)
        self.assertEqual(r['programs']['job'], 1000)
        r = self.take({2: ['ordinary', 60, 0, 0]}, image=60)
        self.assertNotIn('ordinary', r['programs'])

    def test_disputed_bytes_are_unnamed(self):
        r = self.take({2: ['real', 60, 0, 0], 3: ['ram', 30, 0, 0]})
        self.assertEqual(r['programs'], {wb.KERNEL: 20, 'real': 40, 'ram': 10})
        self.assertEqual(r['unnamed'], 20)
        self.assertEqual(self.take({2: ['short service', 70, 0, 0]})['unnamed'], 70)

    def test_bad_samples(self):
        claims = {3: ['job', 70, 0, 0]}
        for k in (dict(ssd=-1), dict(ssd=None), dict(swap=101), dict(swap=-1), dict(files=-1), dict(files=None)):
            with self.subTest(**k):
                self.assertEqual(self.take(claims, **k)['programs'], {})
        self.assertEqual(self.take(claims, swap=101)['swap'], 100)

    def test_ssd_dip_does_not_replay_writes(self):
        samples = [(n, {'data': n} if n is not None else {}, {}) for n in (100, 10, 105, 106, None, 500, 510)]
        with patch.object(wb, '_ssd', side_effect=samples), patch.object(wb, 'memory', return_value=(10, 0)), patch.object(wb.Writers, 'look'):
            w = wb.Writers()
            self.assertEqual([w.take()['ssd'] for _ in range(6)], [0, 5, 1, 0, 0, 10])

    def test_overlapping_swap_cannot_pause(self):
        with patch.object(wb, '_ssd', side_effect=[(0, {'data': 0}, {}), (100, {'data': 90}, {})]), \
             patch.object(wb, 'memory', side_effect=[(10, 0), (5, 80)]), patch.object(wb.Writers, 'look'):
            w = wb.Writers()
            w.add, w.by, w.fam, w.names, w.start = {2: ['job', 20, 0, 0]}, {10: 20}, {10: 2}, {2: 'job'}, {10: 1}
            r = w.take()
            self.assertEqual((r['swap'], r['programs'].get(wb.KERNEL, 0), r['by']), (80, 0, {}))

    def test_a_tiny_mismatch_keeps_the_evidence(self):
        with patch.object(wb, '_ssd', side_effect=[(0, {'data': 0}, {}), (10**9, {'data': 10**9 - 5}, {})]), \
             patch.object(wb, 'memory', return_value=(10, 0)), patch.object(wb.Writers, 'look'):
            w = wb.Writers()
            w.add, w.by, w.fam, w.names, w.start = {2: ['job', 10**9, 0, 0]}, {10: 10**9}, {10: 2}, {2: 'job'}, {10: 1}
            self.assertEqual(w.take()['by'], {10: ('job', 10**9 - 5, 1)})

    def test_only_data_container(self):
        def volume(disk, b):
            return ('    +-o name  <class AppleAPFSVolume, id 0x123>\n'
                    '      "BSD Name" = "%s"\n      "Statistics" = {"Bytes written to block device"=%d}\n' % (disk, b))
        text = ('+-o SSD  <class IOEmbeddedNVMeBlockDevice, id 0x1>\n'
                '  "Protocol Characteristics" = {"Physical Interconnect Location"="Internal"}\n'
                '  +-o IOBlockStorageDriver  <class IOBlockStorageDriver, id 0x2>\n'
                '    "Statistics" = {"Bytes (Write)"=500}\n' +
                volume('disk3s1', 5) + volume('disk3s6', 333) + '      "Role" = ("VM")\n' + volume('disk3s5', 70) + volume('disk30s1', 999) +
                '+-o USB  <class IOBlockStorageServices, id 0x3>\n' + volume('disk4s1', 12345) +
                '+-o Image  <class IODiskImageBlockStorageDevice, id 0x4>\n  "Virtual Interface"\n' + volume('disk8s1', 200))
        def run(args, **kw):
            return subprocess.CompletedProcess(args, 0, 'Filesystem\n/dev/disk3s5 0\n' if args[0] == '/bin/df' else text)
        with patch.object(wb.subprocess, 'run', run):
            ssd, data, _ = wb._ssd()
            self.assertEqual((ssd, sum(data.values())), (500, 75))
            text = text.replace('Bytes (Write)', 'Missing').replace('Bytes written to block device', 'Bytes (Write)')
            self.assertIsNone(wb._ssd()[0])
            text = text.replace('Bytes (Write)', 'Bytes written to block device').replace('Missing', 'Bytes (Write)')
            text = text.replace('disk3s5', 'disk5s5')
            self.assertFalse(wb._ssd()[1])

    def test_missing_then_old_counters(self):
        with patch.object(wb, 'pids', return_value=[9]), patch.object(wb, 'info', side_effect=[None, (42, 8000, 1), (42, 8100, 1)]), \
             patch.object(wb, 'family_of', return_value=2), patch.object(wb, 'name_of', return_value='job'), \
             patch.object(wb, 'family_usage', side_effect=lambda c: (amount, 0, 0) if c == 2 and amount else None):
            amount = 0
            w = wb.Writers()
            amount = 8000
            w.look()
            amount += 100
            w.look()
            self.assertEqual((w.by[9], w.add[2][1]), (100, 100))

    def test_midnight_writers_and_swap(self):
        midnight = time.mktime((2026, 1, 2, 0, 0, 0, 0, 0, -1))
        d = wb.new_day('2026-01-01')
        r = dict(ssd=100, swap=20, programs={'job': 60}, seconds=60, at=midnight + 15, start=midnight - 45)
        wb.add(d, r)
        yesterday = wb.new_day('2026-01-01')
        self.assertEqual((yesterday['ssd'], yesterday['swap'], yesterday['seconds']), (75, 15, 45))
        self.assertEqual((d['day'], d['ssd'], d['swap'], d['programs'], d['seconds']), ('2026-01-02', 25, 5, {'job': 15}, 15))

    def test_midnight_whole_bytes(self):
        midnight = time.mktime((2026, 1, 2, 0, 0, 0, 0, 0, -1))
        d = wb.new_day('2026-01-01')
        wb.add(d, dict(ssd=4, swap=1, programs={'a': 1, 'b': 1}, seconds=60, at=midnight + 30, start=midnight - 30))
        for day in (d, wb.new_day('2026-01-01')):
            self.assertEqual(day['ssd'], 2)
            self.assertEqual(day['swap'] + day['unnamed'] + sum(day['programs'].values()), 2)

    def test_previous_day_format(self):
        date = '2026-01-01'
        wb.save(wb.HOME / 'days' / (date + '.json'), dict(day=date, ssd=50, swap=70, programs={wb.KERNEL: 300, 'job': 20}))
        d = wb.new_day(date)
        self.assertEqual((d['swap'], d['programs'], d['unnamed']), (50, {}, 0))

    def test_top_rows_and_rounding(self):
        date = time.strftime('%Y-%m-%d')
        d = dict(day=date, ssd=101500000, swap=1500000, least_room=5, seconds=10, programs={str(i): 1500000 for i in range(50)})
        wb.keep(d)
        saved = wb.new_day(date)
        self.assertEqual(sum(saved['programs'].values()) + saved['swap'] + saved['unnamed'], saved['ssd'])
        for args in (['today'], ['now', '2']):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), patch.object(wb, 'Writers') as writer, patch.object(wb.time, 'sleep'), \
                 patch.object(wb.time, 'monotonic', side_effect=[0, 3]), patch.object(wb.time, 'time', side_effect=[0, 3]):
                writer.return_value.take.return_value = d
                wb.main(args)
            self.assertIn('without a name', out.getvalue())
            total, *parts = [float(n) for n in wb.re.findall(r'([\d.]+) MB', out.getvalue())]
            self.assertAlmostEqual(total, sum(parts))


WATCHER = '''
import importlib.machinery as m, importlib.util as u
l = m.SourceFileLoader('w', %r); w = u.module_from_spec(u.spec_from_loader('w', l)); l.exec_module(w)
pid = %d
if %r:  # On external test volumes only, replay the child's real byte count as an isolated internal drive.
    w.pids = lambda: [pid]
    family = w.family_of(pid)
    w.family_usage = lambda c: (w.info(pid)[1], 0, 0) if c == family else None
    def sample():
        b = w.info(pid)[1]
        return b, {'data': b}, {}
    w._ssd = sample
    w.memory = lambda: (10, 0)
w.watch(45, minute=3, judge=lambda p, conf: '' if p == pid else 'not part of this test')
'''
WRITER = '''
import os, time
time.sleep(4); f = open(%r, 'wb')
for i in range(32): f.seek(0); f.write(os.urandom(1000000)); f.flush(); os.fsync(f.fileno()); time.sleep(.5)
time.sleep(60)
'''


class Real(unittest.TestCase):
    def test_real_writer_is_seen_paused_and_goes_on(self):
        """the whole watcher against one real writer; its judge refuses every other program on this Mac"""
        home = Path(tempfile.mkdtemp(dir=HOME))
        wb.save(home / 'settings.json', dict(pause=True, write_gb=.004, write_minutes=1, notify=False))
        folder = Path(tempfile.mkdtemp(dir=HOME))
        external = folder.stat().st_dev != os.stat('/System/Volumes/Data').st_dev
        writer = subprocess.Popen([sys.executable, '-c', WRITER % str(folder / 'x')])
        watcher = subprocess.Popen([sys.executable, '-B', '-c', WATCHER % (TOOL, writer.pid, external)], env=dict(os.environ, WRITEBRAKE_HOME=str(home)))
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


class Culprit(Base):
    def test_family_is_named_after_who_started_it(self):
        up = {30: 20, 20: 10, 10: 1}
        with patch.object(wb, 'parent', up.get), patch.object(wb, 'family_of', lambda p: 5):
            self.assertEqual(wb.leader(30, 5), 10)
        with patch.object(wb, 'parent', up.get), patch.object(wb, 'family_of', lambda p: 5 if p > 10 else 4):
            self.assertEqual(wb.leader(30, 5), 20)

    def test_folder_of_a_real_writer(self):
        internal = Path(tempfile.mkdtemp(dir='/private/tmp'))
        self.addCleanup(lambda: [(internal / 'x').unlink(missing_ok=True), internal.rmdir()])
        p = self.program('import time; a = open(%r); f = open(%r, "wb"); f.write(b"x" * 9999); f.flush(); time.sleep(60)' % (TOOL, str(internal / 'x')))
        end = time.time() + 10
        while not wb.writing_to(p.pid) and time.time() < end:
            time.sleep(.1)
        self.assertEqual(wb.writing_to(p.pid), str(internal))
        with patch.object(wb.os, 'stat', return_value=Mock(st_dev=-1)):      # the same file, on another drive
            self.assertEqual(wb.writing_to(p.pid), '')
            os.truncate(internal / 'x', 20_000_000)
            self.assertIsNone(wb.writing_to(p.pid))
        self.assertEqual(wb.writing_to(self.p.pid), '')

    def test_day_and_table_name_the_culprit(self):
        day = wb.new_day('2026-01-01')
        r = dict(ssd=6 * GB, swap=0, seconds=60, programs={'backup.py': 6 * GB}, where={'backup.py': {'cp → ~/Cloud': 5 * GB}})
        wb.add(day, r)
        wb.add(day, r)
        wb.keep(day)
        day = wb.new_day('2026-01-01') | wb.load(wb.HOME / 'days/2026-01-01.json', {})
        self.assertEqual(day['where'], {'backup.py': {'cp → ~/Cloud': 10 * GB}})
        with patch('sys.stdout', new_callable=io.StringIO) as out:
            wb.table(day, 'today', '')
        self.assertIn('about 10.0 GB  cp → ~/Cloud', out.getvalue())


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
        self.assertEqual(self.look(1e9, since=5001)['today'], 3e9)

    def test_counter_dip_and_recovery(self):
        self.look()
        self.assertEqual(self.look(8.9e9)['today'], 0)
        self.assertEqual(self.look(9.1e9)['counted'], 1e8)

    def test_restart_and_short_replug(self):
        self.look()
        self.look(10e9)
        self.look(drives=[])
        self.assertEqual(self.look(11e9, since=102)['today'], 12e9)
        self.t += 86400
        self.assertEqual(self.look(2e9, since=int(self.t) - 300)['today'], 2e9)

    def test_new_attachment_at_sample_time(self):
        self.look()
        self.t += 86400
        self.assertEqual(self.look(1e8, minutes=0, since=int(self.t))['today'], 1e8)

    def test_a_new_day_starts_at_zero_and_the_total_stays(self):
        self.look()
        self.look(10e9)
        e = self.look(12e9, minutes=24 * 60)
        self.assertEqual((e['today'], e['counted']), (round(2e9 * 722 / 1440), 3e9))

    def test_midnight_and_disconnected(self):
        self.t = time.mktime((2026, 1, 1, 23, 57, 30, 0, 0, -1))
        self.look()
        self.look(10e9)
        e = self.look(12e9)
        self.assertEqual((e['today'], e['counted']), (1e9, 3e9))
        e = self.look(drives=[], minutes=1440)
        self.assertEqual((e['day'], e['today']), ('2026-01-03', 0))

    def test_missing_across_midnight(self):
        self.t = time.mktime((2026, 1, 1, 23, 57, 0, 0, 0, -1))
        self.look()
        self.look(drives=[], minutes=3)
        e = self.look(11e9)
        self.assertEqual((e['today'], e['counted']), (1e9, 2e9))

    def test_dst_and_wall_clock(self):
        try:
            with patch.dict(os.environ, TZ='America/New_York'):
                time.tzset()
                self.t = time.mktime((2026, 3, 7, 23, 59, 0, 0, 0, -1))
                self.look(minutes=0)
                e = self.look(13e9, minutes=181)  # 04:00 after the skipped hour
                self.assertEqual(e['today'], round(4e9 * 180 / 181))
                e = self.look(13.01e9, minutes=-20)
                self.assertEqual(e['counted'], 4.01e9)
                self.assertEqual(wb.load(wb.HOME / 'drives.json', {})['at'], self.t)
        finally:
            time.tzset()

    def test_at_is_sample_time(self):
        def read():
            self.t += 7
            return [self.d]
        def life(d):
            self.t += 50
            return self.total
        t = self.t
        result = wb.log_drives(read, lambda d: 'B', life, lambda: self.t)
        self.assertEqual(result['at'], t + 7)
        self.assertEqual(result['drives']['a']['first'], t + 7)

    def test_watch_endpoints(self):
        def advance(seconds):
            self.t += seconds
        samples = []
        with patch.object(wb.time, 'time', lambda: self.t), patch.object(wb.time, 'monotonic', lambda: self.t), \
             patch.object(wb.time, 'sleep', advance), patch.object(wb.signal, 'signal'), patch.object(wb, 'MemoryGuard'), \
             patch.object(wb, 'Writers') as writer, patch.object(wb, 'log_drives', lambda: samples.append(self.t)):
            writer.return_value.take.return_value = dict(ssd=0, swap=0, seconds=2, programs={})
            wb.watch(seconds=2)
        self.assertEqual(samples, [self.t - 2, self.t])

    def test_smart_failed_refresh_and_zero(self):
        self.look()
        self.look(10e9)
        self.total = (None, None)
        self.assertEqual(self.look(11e9, minutes=61)['life'], 5.002e12)
        self.total = (int(5.004e12), 2)
        self.assertEqual(self.look(12e9, minutes=61)['life'], 5.004e12)
        self.assertEqual(self.look(12.4e9)['life'], 5.0044e12)
        self.total = (0, 0)
        self.look(drives=[self.d, dict(self.d, id='b')])
        self.assertEqual(wb.load(wb.HOME / 'drives.json', {})['drives']['b']['life'], 0)

    def test_corrupt_log_preserves_valid_neighbors(self):
        path = wb.HOME / 'drives.json'
        path.write_text('{')
        self.assertEqual(self.look()['counted'], 0)
        data = wb.load(path, {})
        data['other'] = 7
        data['drives'].update(b=None, c={'since': 'broken'})
        wb.save(path, data)
        self.assertEqual(self.look(10e9)['counted'], 1e9)
        self.assertEqual(wb.load(path, {})['other'], 7)
        wb.save(path, dict(at='bad', drives=[]))
        self.assertEqual(self.look()['counted'], 0)
        data = wb.load(path, {})
        data['drives']['a']['life'] = None
        wb.save(path, data)
        self.assertEqual(self.look(11e9)['counted'], 1e9)

    def test_drive_labels_use_sample_date(self):
        e = self.look()
        a = dict(e, life=0, today=10**9, counted=10**9)
        b = dict(e, today=2 * 10**9, counted=2 * 10**9)
        out = io.StringIO()
        with patch.object(wb, 'log_drives', return_value=dict(at=self.t, drives={'a': a, 'b': b})), contextlib.redirect_stdout(out):
            wb.main(['drives'])
        self.assertIn('1.0 GB today', out.getvalue())
        self.assertIn('0 MB in its life', out.getvalue())
        self.assertIn('Backup (a)', out.getvalue())

    def test_same_model_no_serial(self):
        def device(n, serial=''):
            return ('+-o Disk  <class IOBlockStorageDevice, id 0x%d>\n'
                    '  "Device Characteristics" = {"Product Name"="Twin","Serial Number"="%s"}\n'
                    '  "Statistics" = {"Bytes (Write)"=100}\n  "BSD Name" = "disk%d"\n' % (n, serial, n))
        devices = [device(1), device(2), device(3, 'a'), device(4, 'b'), device(5, 'same'), device(6, 'same')]
        with patch.object(wb.subprocess, 'run') as run, patch.object(wb.os, 'stat') as stat:
            stat.return_value.st_mtime = 10
            run.return_value.stdout = ''.join(devices)
            ids = [d['id'] for d in wb.plugged()]
            self.assertEqual(len(set(ids)), 6)
            run.return_value.stdout = ''.join(reversed(devices))
            self.assertEqual(ids[::-1], [d['id'] for d in wb.plugged()])
            run.return_value.stdout = device(1)
            alone = wb.plugged()[0]['id']
            run.return_value.stdout = device(7)
            self.assertEqual(alone, wb.plugged()[0]['id'], 'one drive without a serial keeps its history after a replug')

    def test_concurrent_loggers(self):
        self.look()
        code = """
import runpy
w = runpy.run_path(%r)
def read():
    prev = w['load'](w['HOME'] / 'drives.json', {})['drives']['a']
    return [dict(%r, wrote=prev['counter'] + 100000000)]
w['log_drives'](read, life=lambda d: (None, None), now=lambda: %r)
""" % (TOOL, self.d, self.t + 1)
        procs = [subprocess.Popen([sys.executable, '-B', '-c', code], env=dict(os.environ, WRITEBRAKE_HOME=str(wb.HOME))) for _ in range(5)]
        self.assertEqual([p.wait() for p in procs], [0] * 5)
        self.assertEqual(wb.load(wb.HOME / 'drives.json', {})['drives']['a']['counted'], 5e8)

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
