"""Exercise the installed CLI contract with disposable homes and fake tools.

Both device sets, the process table, all claims and every lease belong to the
fixture. Advance idle periods by aging the files a prior pass actually wrote.
"""
import fcntl
import json
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".build/sim-janitor"


def setUpModule():
    if SCRIPT == ROOT / ".build/sim-janitor":
        subprocess.run([ROOT / "janitor/build.sh"], check=True)


FAKE_XCRUN = '''#!{python}
import json, os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
fixture_path = os.path.join(here, 'fixture.json')
fixture = json.load(open(fixture_path))
args = sys.argv[1:]
assert args[0] == 'simctl' and os.environ.get('LC_ALL') == 'C', args
args = args[1:]
device_set = 'default'
if args[:2] == ['--set', 'testing']:
    device_set, args = 'testing', args[2:]
with open(os.path.join(here, 'calls.log'), 'a') as log:
    log.write(json.dumps([device_set] + args) + '\\n')
def wait_for_test():
    open(os.path.join(here, 'started'), 'a').close()
    deadline = time.monotonic() + 5
    while not os.path.exists(os.path.join(here, 'continue')):
        assert time.monotonic() < deadline
        time.sleep(0.01)
if args[0] == 'list':
    assert args == ['list', 'devices', '-j']
    with open(os.path.join(here, 'calls.log')) as calls:
        final = sum(json.loads(line)[:2] == [device_set, 'list'] for line in calls) > 1
    if final:
        if fixture.get('wait_on_final') == device_set:
            wait_for_test()
        time.sleep(fixture.get('final_delay', {{}}).get(device_set, 0))
        if fixture.get('final_fail') == device_set:
            sys.exit(4)
        if 'final_sets' in fixture:
            fixture['sets'] = fixture['final_sets']
else:
    assert args[0] == 'shutdown' and len(args) == 2, args
time.sleep(fixture.get('hang', {{}}).get(args[0] + ':' + device_set, 0))
if fixture.get('fail', {{}}).get(args[0] + ':' + device_set):
    sys.stderr.write('simctl failed\\n')
    sys.exit(1)
devices = fixture['sets'][device_set]
if args[0] == 'list':
    if device_set in fixture.get('output', {{}}):
        print(fixture['output'][device_set])
        sys.exit(0)
    print(json.dumps({{'devices': {{'com.apple.CoreSimulator.SimRuntime.iOS-27-2': devices}}}}))
elif args[0] == 'shutdown':
    if args[1] == fixture.get('wait_on_shutdown'):
        wait_for_test()
    if fixture.get('probe_leases'):
        # What a `sim-janitor lease` would find while this shutdown runs.
        import fcntl
        results = []
        for udid in fixture.get('probe_udids') or [args[1]]:
            try:
                with open(os.path.join(fixture['probe_leases'], udid + '.lock'), 'rb') as lease:
                    try:
                        fcntl.flock(lease, fcntl.LOCK_SH | fcntl.LOCK_NB)
                        results.append([udid, 'free'])
                    except OSError:
                        results.append([udid, 'blocked'])
            except OSError:
                results.append([udid, 'missing'])
        with open(os.path.join(here, 'probes.log'), 'a') as out:
            out.write(json.dumps(results) + '\\n')
    time.sleep(fixture.get('hang_device', {{}}).get(args[1], 0))
    for device in devices:
        if device['udid'] == args[1]:
            device['state'] = 'Shutdown'
    json.dump(fixture, open(fixture_path, 'w'))
    if fixture.get('touch_on_shutdown'):
        open(fixture['touch_on_shutdown'], 'a').close()
'''

FAKE_PS = '''#!{python}
import json, os, sys, time
assert sys.argv[1:] == ['-axww', '-o', 'pid=,ppid=,stat=,lstart=,command=']
assert os.environ.get('LC_ALL') == 'C'
here = os.path.dirname(os.path.abspath(__file__))
fixture = json.load(open(os.path.join(here, 'fixture.json')))
counter = os.path.join(here, 'ps.count')
count = int(open(counter).read()) if os.path.exists(counter) else 0
open(counter, 'w').write(str(count + 1))
if count and fixture.get('touch_final'):
    open(fixture['touch_final'], 'a').close()
if count and fixture.get('publish_claim'):
    os.rename(*fixture['publish_claim'])
time.sleep(fixture.get('ps_delay', 0))
if fixture.get('ps_fail'):
    sys.exit(1)
tables = fixture['ps']
table = tables[min(count, len(tables) - 1)]
if table == 'fail':
    sys.exit(1)
for row in table:
    pid, ppid, start, command = row[:4]
    stat = row[4] if len(row) > 4 else 'Ss'
    print('%6d %6d %-4s %s %s' % (pid, ppid, stat, start, command))
'''

DEVICE = '241E5D48-2E1F-4C96-B2F5-01C007E29842'
OTHER = '0191A3D9-5CC4-4E92-AA94-92DA2C59BA5C'
CLONE = 'C85C6A82-E0CB-45BE-92D3-ED82C22C55E7'
HOST = '/Users/test/Library/Developer'


def lstart(epoch):
    return time.strftime('%a %b %d %H:%M:%S %Y', time.localtime(epoch))


def launchd_sim(pid, udid, booted, testing=False):
    where = 'XCTestDevices' if testing else 'CoreSimulator/Devices'
    return [pid, 1, lstart(booted), f'launchd_sim {HOST}/{where}/{udid}/data/var/run/launchd_bootstrap.plist']


def device(udid, name='iPhone gate 0', state='Booted'):
    return dict(udid=udid, name=name, state=state)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='sim-janitor-test-'))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bin = self.tmp / 'bin'
        self.bin.mkdir()
        for name, source in (('xcrun', FAKE_XCRUN), ('ps', FAKE_PS)):
            path = self.bin / name
            path.write_text(source.format(python=sys.executable))
            path.chmod(0o755)
        self.home = self.tmp / 'home'
        self.claims = self.home / '.agent-device/device-claims'
        self.now = int(time.time())
        self.base_ps = [[1, 0, lstart(self.now - 86400), '/sbin/launchd']]
        state = self.home / 'state'
        self.config = SimpleNamespace(
            state_dir=state, lease_dir=state / 'leases', state_file=state / 'state.json',
            lock_file=state / 'janitor.lock', log_file=self.home / 'sim-janitor.log',
            pause_file=self.home / '.agents/sim-janitor.pause',
            grace=1800, session_cap=7200, pass_budget=240, min_step=10,
            list_timeout=5, shutdown_timeout=5, ps_timeout=5,
        )
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200)]])

    # --- helpers -------------------------------------------------------------

    def fixture(self, default=(), testing=(), ps=None, **extra):
        data = dict(sets=dict(default=list(default), testing=list(testing)), ps=ps or [self.base_ps], **extra)
        (self.bin / 'fixture.json').write_text(json.dumps(data))
        (self.bin / 'ps.count').unlink(missing_ok=True)

    def calls(self):
        try:
            lines = (self.bin / 'calls.log').read_text().splitlines()
        except FileNotFoundError:
            return []
        return [json.loads(line) for line in lines]

    def shutdowns(self):
        return [call for call in self.calls() if call[1] == 'shutdown']

    def log_text(self):
        try:
            return self.config.log_file.read_text()
        except FileNotFoundError:
            return ''

    def env(self, **extra):
        c = self.config
        return dict({
            'HOME': str(self.home), 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin',
            'PYTHONDONTWRITEBYTECODE': '1',  # A fake tool must not populate the fixture's home.
            'SIM_JANITOR_HOME': str(self.home),
            'SIM_JANITOR_STATE_DIR': str(c.state_dir),
            'SIM_JANITOR_LOG': str(c.log_file),
            'SIM_JANITOR_PAUSE': str(c.pause_file),
            'SIM_JANITOR_XCRUN': str(self.bin / 'xcrun'),
            'SIM_JANITOR_PS': str(self.bin / 'ps'),
            'SIM_JANITOR_GRACE_MINUTES': str(c.grace / 60),
            'SIM_JANITOR_SESSION_IDLE_MINUTES': str(c.session_cap / 60),
            'SIM_JANITOR_PASS_BUDGET': str(c.pass_budget),
            'SIM_JANITOR_MIN_STEP': str(c.min_step),
            'SIM_JANITOR_LIST_TIMEOUT': str(c.list_timeout),
            'SIM_JANITOR_SHUTDOWN_TIMEOUT': str(c.shutdown_timeout),
            'SIM_JANITOR_PS_TIMEOUT': str(c.ps_timeout),
        }, **extra)

    def cli(self, *args, expected=0, **env):
        result = subprocess.run([str(SCRIPT), *args], env=self.env(**env), text=True,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, expected,
                         (result.stdout, result.stderr, self.log_text()[-2000:]))
        return result

    def run_pass(self, dry_run=False, expected=0):
        args = ['run', '--dry-run'] if dry_run else ['run']
        return self.cli(*args, expected=expected).returncode

    def age_cache(self, seconds):
        state = json.loads(self.config.state_file.read_text())
        for table in ('since', 'unchecked'):
            for key in state.get(table, {}):
                state[table][key] -= seconds
        for attempt in state.get('attempts', {}).values():
            attempt['last'] -= seconds
        self.config.state_file.write_text(json.dumps(state))

    def lease_path(self, udid=DEVICE):
        return self.config.lease_dir / (udid + '.lock')

    def assert_free(self, udid=DEVICE):
        with self.lease_path(udid).open('rb') as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def assert_recent(self, epoch):
        self.assertGreaterEqual(epoch, self.now)
        self.assertLessEqual(epoch, time.time() + 0.01)

    def wait_for_simctl(self):
        deadline = time.monotonic() + 5
        while not (self.bin / 'started').exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue((self.bin / 'started').exists(), self.log_text())

    def seed(self, key, since):
        self.config.state_dir.mkdir(parents=True, exist_ok=True)
        self.config.state_file.write_text(json.dumps({'since': {key: since}}))

    def status(self, *args, **env):
        return self.cli('status', *args, **env).stdout

    def claim(self, udid, pid, start, session='t3-session', **extra):
        self.claims.mkdir(parents=True, exist_ok=True)
        record = dict(schemaVersion=3, deviceKey=f'local:apple:ios:{udid}', session=session,
                      device=dict(id=udid, family='apple', kind='simulator'), ownerPid=pid,
                      ownerStartTime=start, claimOwnerKind='open-session', **extra)
        (self.claims / f'{session.replace(":", "_")}.json').write_text(json.dumps(record))


class JanitorTest(Fixture):
    # --- grace ---------------------------------------------------------------

    def release(self, when):
        path = self.config.lease_dir / f'{DEVICE}.released'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        os.utime(path, (when, when))
        return path

    def test_quick_release_only_shortens_the_released_devices_grace(self):
        self.fixture(default=[device(DEVICE), device(OTHER)],
                     ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200), launchd_sim(101, OTHER, self.now - 7200)]])
        self.release(self.now - 90)
        self.assertIn('quick release', self.status())
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])
        self.age_cache(60)
        self.release(self.now - 150)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])

    def test_quick_release_still_rechecks_ownership_and_a_new_owner_resets_grace(self):
        quiet = self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200)]
        busy = quiet + [[600, 400, lstart(self.now), f'xcodebuild -destination id={DEVICE}']]
        self.release(self.now - 300)
        self.fixture(default=[device(DEVICE)], ps=[quiet, busy])
        self.run_pass()
        self.assertIn('an owner arrived', self.log_text())
        self.fixture(default=[device(DEVICE)], ps=[quiet])
        self.age_cache(300)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])

    def test_new_boot_or_app_invalidates_quick_release(self):
        self.release(self.now - 600)
        for boot, apps in [(self.now - 300, []), (self.now - 7200, [self.app(110, self.now - 300)])]:
            self.seed(f'default:{DEVICE}', self.now - 3600)
            self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, boot)] + apps])
            self.run_pass()
            self.assertEqual(self.shutdowns(), [])

    def test_only_a_successful_opted_in_lease_marks_release(self):
        env = self.env()
        marker = self.config.lease_dir / f'{DEVICE}.released'
        # Each negative case must clear an existing release marker.
        for quick, status, marked in [('1', 0, True), ('1', 7, False),
                                      ('1', 0, True), ('0', 0, False)]:
            result = subprocess.run([str(SCRIPT), 'lease', DEVICE.lower(), '--',
                                     'sh', '-c', 'test -z "$SIM_JANITOR_QUICK_RELEASE" || exit 99; exit ' + str(status)],
                                    env=dict(env, SIM_JANITOR_QUICK_RELEASE=quick), timeout=10)
            self.assertEqual(result.returncode, status)
            self.assertEqual(marker.exists(), marked)

    def test_grace_expiry(self):
        self.assertEqual(self.run_pass(), 0)
        self.assertEqual(self.shutdowns(), [], 'a device first seen now is idle from now')
        self.age_cache(29 * 60)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])
        self.age_cache(2 * 60)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])
        self.assertIn(f'shut down iPhone gate 0 ({DEVICE}, default set) after 31m idle', self.log_text())
        self.assertNotIn(f'default:{DEVICE}', json.loads(self.config.state_file.read_text())['since'])

    def test_grace_override(self):
        self.config.grace = 5 * 60
        self.run_pass()
        self.age_cache(6 * 60)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])

    def test_grace_from_environment_and_flag(self):
        self.config.grace = 12 * 60
        self.assertIn('grace 12m;', self.status())
        self.assertIn('grace 7m;', self.status('--grace-minutes', '7'))
        self.seed(f'default:{DEVICE}', self.now - 8 * 60)
        self.cli('run', '--grace-minutes=7.5')
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])

    def test_reboot_restarts_the_idle_clock(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 60)]])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [], 'booted a minute ago, so idle for a minute')

    def test_never_touches_a_device_that_is_not_booted(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        self.fixture(default=[device(DEVICE, state='Shutdown'), device(OTHER, 'x', state='Shutting Down')])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])

    # --- owners --------------------------------------------------------------

    def test_lease_protects_device(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        self.config.lease_dir.mkdir(parents=True)
        with open(self.config.lease_dir / f'{DEVICE}.lock', 'a') as lease:
            fcntl.flock(lease, fcntl.LOCK_SH)
            self.run_pass()
            self.assertIn('owner: lease', self.status())
        self.assertEqual(self.shutdowns(), [])
        self.assert_recent(json.loads(self.config.state_file.read_text())['since'][f'default:{DEVICE}'])

    def test_released_lease_does_not_protect(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        self.config.lease_dir.mkdir(parents=True)
        (self.config.lease_dir / f'{DEVICE}.lock').touch()
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])

    def test_lease_command_holds_the_lock_while_the_command_runs(self):
        probe = textwrap.dedent(f'''
            import fcntl, sys
            with open({str(self.config.lease_dir / (DEVICE + ".lock"))!r}, "rb") as f:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    print("free")
                except OSError:
                    print("held")
            sys.exit(7)
        ''')
        env = self.env()
        result = subprocess.run([str(SCRIPT), 'lease', DEVICE.lower(), '--', sys.executable, '-c', probe],
                                capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(result.stdout.strip(), 'held')
        self.assertEqual(result.returncode, 7, 'the command\'s exit status passes through')
        self.assert_free()

    def test_lease_forwards_term_and_hup_without_dropping_the_lock(self):
        command = textwrap.dedent('''
            import signal, sys
            def received(number, frame):
                print(number, flush=True)
            for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
                signal.signal(sig, received)
            print("ready", flush=True)
            sys.exit(12 if sys.stdin.readline().strip() == "finish" else 2)
        ''')
        with subprocess.Popen([str(SCRIPT), 'lease', DEVICE, '--', sys.executable, '-c', command],
                              env=self.env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, start_new_session=True) as wrapper:
            try:
                self.assertTrue(select.select([wrapper.stdout], [], [], 5)[0])
                self.assertEqual(wrapper.stdout.readline().strip(), 'ready')
                # INT goes to the whole foreground group already. The wrapper
                # must stay alive and avoid sending it to the child twice.
                wrapper.send_signal(signal.SIGINT)
                for sig in (signal.SIGTERM, signal.SIGHUP):
                    wrapper.send_signal(sig)
                    self.assertTrue(select.select([wrapper.stdout], [], [], 5)[0], sig)
                    self.assertEqual(wrapper.stdout.readline().strip(), str(int(sig)))
                    with self.assertRaises(BlockingIOError):
                        self.assert_free()
            finally:
                out, err = wrapper.communicate('finish\n', timeout=10)
        self.assertEqual((out, err, wrapper.returncode), ('', '', 12))
        self.assert_free()

    def test_command_failures_clear_old_quick_release_and_return_shell_status(self):
        for args, code in ((['/bin/sh', '-c', 'kill -TERM $$'], 143),
                           ([str(self.tmp / 'missing')], 127)):
            with self.subTest(code=code):
                marker = self.release(self.now - 130)
                self.cli('lease', DEVICE, '--', *args, SIM_JANITOR_QUICK_RELEASE='1', expected=code)
                self.assertFalse(marker.exists())
                self.assert_free()

    def test_shared_lease_preserves_command_arguments_and_environment(self):
        self.config.lease_dir.mkdir(parents=True)
        with self.lease_path().open('a') as other:
            fcntl.flock(other, fcntl.LOCK_SH)
            result = self.cli('lease', DEVICE.lower(), '--', '/bin/sh', '-c',
                              'printf "%s|%s|%s|%s" "$1" "$2" "$LC_ALL" "$SIM_JANITOR_QUICK_RELEASE"',
                              'caller', '--dry-run', 'two words', LC_ALL='POSIX', SIM_JANITOR_QUICK_RELEASE='1')
            self.assertEqual(result.stdout, '--dry-run|two words|POSIX|')
            with self.assertRaises(BlockingIOError):
                self.assert_free()
        self.assert_free()

    def test_timeout_targets_only_the_direct_child(self):
        # The grandchild is in the same process group. Its stdin sees EOF
        # when the timed out tool exits, unless a group kill got it too.
        done = self.tmp / 'descendant-survived'
        grandchild = 'import sys; sys.stdin.read(); open(sys.argv[1], "w").close()'
        (self.bin / 'xcrun').write_text(textwrap.dedent(f'''\
            #!{sys.executable}
            import subprocess, sys, time
            child = subprocess.Popen([sys.executable, "-c", {grandchild!r}, {str(done)!r}],
                                     stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
            time.sleep(12)
        '''))
        self.config.list_timeout = 1
        self.run_pass(expected=1)
        self.assertIn('timed out', self.log_text())
        deadline = time.monotonic() + 3
        while not done.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(done.exists(), 'a timeout must never signal the tool’s descendants')

    def test_lease_rejects_bad_udid(self):
        self.cli('lease', 'not-a-udid', '--', 'true', expected=64)
        self.cli('lease', DEVICE, 'true', expected=64)
        self.cli('lease', DEVICE, '--', expected=64)
        self.assertFalse(self.config.state_dir.exists())

    def test_argv_owner_protects_device(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        xcodebuild = [500, 400, lstart(self.now - 60), f'/usr/bin/xcodebuild test -scheme App -destination id={DEVICE}']
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200), xcodebuild]])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])
        self.assertIn('owner: process 500: /usr/bin/xcodebuild', self.status())
        self.assert_recent(json.loads(self.config.state_file.read_text())['since'][f'default:{DEVICE}'])

    def test_lowercase_udid_in_argv_counts(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        maestro = [501, 400, lstart(self.now), f'maestro --device {DEVICE.lower()} test flow.yaml']
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [maestro]])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])

    def test_simulator_runtime_tree_is_not_an_owner(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        inside = [
            launchd_sim(100, DEVICE, self.now - 7200),
            [101, 100, lstart(self.now - 7000), f'/usr/libexec/diagnosticd --device {DEVICE}'],
            [102, 101, lstart(self.now - 7000), f'{HOST}/CoreSimulator/Devices/{DEVICE}/data/Containers/App.app/App'],
            [103, 400, lstart(self.now - 10), f'tail -f {HOST}/CoreSimulator/Devices/{DEVICE}/data/log.txt'],
        ]
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + inside])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])

    def test_owner_arriving_before_shutdown_keeps_device(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        quiet = self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200)]
        busy = quiet + [[600, 400, lstart(self.now), f'xcrun simctl launch {DEVICE} com.example.app']]
        self.fixture(default=[device(DEVICE)], ps=[quiet, busy])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])
        self.assertIn('an owner arrived', self.log_text())

    # --- agent-device --------------------------------------------------------

    def runner(self, pid=700, ppid=1):
        return [pid, ppid, lstart(self.now - 3600),
                '/Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild test-without-building '
                '-only-testing AgentDeviceRunnerUITests/RunnerTests/testCommand -xctestrun '
                f'/Users/test/.agent-device/apple-runner/derived/AgentDeviceRunner.env.session-{DEVICE}-owner-1.xctestrun']

    def test_abandoned_agent_device_runner_does_not_protect(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        self.claim(DEVICE, 4242, lstart(self.now - 9000))
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200), self.runner()]])
        status = self.status()
        self.assertIn('not an owner: agent-device runner 700', status)
        self.assertIn('daemon 4242 is gone', status)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])

    def test_live_agent_device_session_protects(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        daemon = [4242, 1, lstart(self.now - 9000), '/opt/homebrew/bin/node /x/agent-device/dist/src/internal/daemon.js']
        self.claim(DEVICE, 4242, lstart(self.now - 9000))
        self.fixture(default=[device(DEVICE)],
                     ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200), daemon, self.runner(ppid=4242)]])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])
        self.assertIn('owner: agent-device session t3-session (daemon 4242)', self.status())
        self.assertNotIn('owners: none found', self.status())

    def test_reused_daemon_pid_does_not_protect(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        stranger = [4242, 1, lstart(self.now - 60), '/usr/bin/some-other-thing']
        self.claim(DEVICE, 4242, lstart(self.now - 9000))
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200), stranger]])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])

    def test_half_written_claim_protects_only_while_fresh(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        self.claims.mkdir(parents=True)
        path = self.claims / 'partial.json'
        path.write_text('{"device": {"id": "%s"' % DEVICE)
        os.utime(path, (self.now - 10, self.now - 10))
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])
        self.age_cache(31 * 60)
        os.utime(path, (self.now - 1900, self.now - 1900))
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])

    # --- the testing set -----------------------------------------------------

    def test_testing_set_clone_is_shut_down_there(self):
        self.seed(f'testing:{CLONE}', self.now - 3 * 3600)
        self.fixture(default=[device(DEVICE, 'Gate', state='Shutdown')],
                     testing=[device(CLONE, 'Clone 1 of Gate')],
                     ps=[self.base_ps + [launchd_sim(100, CLONE, self.now - 7200, testing=True)]])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['testing', 'shutdown', CLONE]])

    def test_clone_is_owned_through_its_source(self):
        self.seed(f'testing:{CLONE}', self.now - 3 * 3600)
        xcodebuild = [500, 400, lstart(self.now - 60), f'xcodebuild test -parallel-testing-enabled YES -destination id={DEVICE}']
        self.fixture(default=[device(DEVICE, 'Gate', state='Shutdown')],
                     testing=[device(CLONE, 'Clone 1 of Gate')],
                     ps=[self.base_ps + [launchd_sim(100, CLONE, self.now - 7200, testing=True), xcodebuild]])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])
        self.assertIn(f'(via source {DEVICE})', self.status())

    # --- robustness ----------------------------------------------------------

    def test_cli_usage_errors_do_not_start_a_pass(self):
        self.assertIn('usage: sim-janitor', self.cli(expected=64).stdout)
        self.assertIn('lease', self.cli('--help').stdout)
        self.assertIn('--dry-run', self.cli('run', '--help').stdout)
        self.assertIn('--session-idle-minutes', self.cli('status', '-h').stdout)
        for args in (['unknown'], ['run', '--unknown'], ['status', '--dry-run'],
                     ['status', '--grace-minutes'], ['run', '--session-idle-minutes=oops']):
            with self.subTest(args=args):
                self.assertIn('error:', self.cli(*args, expected=2).stderr)
        self.assertFalse(self.home.exists())
        self.assertEqual(self.calls(), [])

    def test_dry_run_reports_backoff_without_mutating_any_state_table(self):
        key = f'default:{DEVICE}'
        self.seed(key, self.now - 5400)
        original = json.dumps(dict(since={key: self.now - 5400, f'testing:{CLONE}': 10},
                                   attempts={key: dict(last=self.now - 60, failures=3)},
                                   unchecked={key: self.now - 5}))
        self.config.state_file.write_text(original)
        self.cli('run', '--session-idle-minutes=90', '--dry-run', '--grace-minutes', '10')
        self.assertIn('[dry-run] would shut down', self.log_text())
        self.assertIn('after a back-off', self.log_text())
        self.assertFalse(self.config.lease_dir.exists())
        self.assertEqual(self.shutdowns(), [])
        self.assertEqual(self.config.state_file.read_text(), original)

    def test_unusable_default_inventory_leaves_cache_untouched(self):
        self.seed(f'default:{DEVICE}', self.now - 7200)
        before = self.config.state_file.read_bytes()
        for output in ('{', '{"devices":[]}', json.dumps({'devices': {
                'runtime': [device(DEVICE), device('../outside')]}})):
            with self.subTest(output=output):
                self.fixture(output={'default': output})
                self.run_pass(expected=1)
                self.assertIn('nothing judged', self.log_text())
                self.assertEqual(self.shutdowns(), [])
                self.assertEqual(self.config.state_file.read_bytes(), before)

    def test_testing_listing_failure_keeps_its_history_and_only_prunes_default(self):
        key = f'testing:{CLONE}'
        state = dict(since={key: 100}, attempts={key: dict(failures=2, last=160)}, unchecked={key: 110})
        self.config.state_dir.mkdir(parents=True)
        self.config.state_file.write_text(json.dumps(dict(state, since={key: 100, f'default:{DEVICE}': 50})))
        self.fixture(fail={'list:testing': True})
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])
        self.assertIn('testing set unlisted', self.log_text())
        self.assertEqual(json.loads(self.config.state_file.read_text()), state)

    def test_lost_testing_listing_at_final_check_defers_without_counting_a_failure(self):
        key = f'testing:{CLONE}'
        self.seed(key, self.now - 9000)
        self.config.lease_dir.mkdir()
        self.lease_path(CLONE).touch()
        self.lease_path(DEVICE).touch()
        self.fixture(default=[device(DEVICE, 'Gate', 'Shutdown')],
                     testing=[device(CLONE, 'Clone 1 of Gate')],
                     ps=[self.base_ps + [launchd_sim(100, CLONE, self.now - 7200, testing=True)]],
                     final_fail='testing')
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])
        state = json.loads(self.config.state_file.read_text())
        self.assert_recent(state['unchecked'][key])
        self.assertEqual(state['attempts'], {})
        self.assert_free(CLONE)
        self.assert_free(DEVICE)

    def test_device_leaving_booted_state_before_a_final_check_is_skipped(self):
        self.seed(f'default:{DEVICE}', self.now - 9000)
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200)]],
                     final_sets=dict(default=[device(DEVICE, state='Shutting Down')], testing=[]))
        self.run_pass()
        self.assertEqual([c[1] for c in self.calls()], ['list', 'list', 'list'])
        self.assertEqual(json.loads(self.config.state_file.read_text())['attempts'], {})

    def test_pause_inside_final_process_probe_prevents_the_first_shutdown(self):
        key = f'default:{DEVICE}'
        self.seed(key, self.now - 9000)
        self.config.pause_file.parent.mkdir()
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200)]],
                     touch_final=str(self.config.pause_file))
        self.run_pass()
        self.assertIn('stopped: paused', self.log_text())
        self.assertIn('shut down (once unpaused)', self.status())
        self.assertEqual(self.shutdowns(), [])
        self.assert_free()

    def test_a_claim_created_in_the_final_probe_is_honored(self):
        key = f'default:{DEVICE}'
        self.seed(key, self.now - 9000)
        start = lstart(self.now - 7200)
        self.claim(DEVICE, 4100, start)
        pending = self.claims / 'pending'
        live = self.claims / 't3-session.json'
        live.rename(pending)
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [
            launchd_sim(100, DEVICE, self.now - 7600), [4100, 1, start, 'node daemon.js']]],
            publish_claim=[str(pending), str(live)])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])
        self.assertIn('an owner arrived (agent-device session t3-session', self.log_text())
        self.assert_recent(json.loads(self.config.state_file.read_text())['since'][key])
        self.assert_free()

    def test_extra_claims_directory_supplements_the_default_and_errors_keep_all(self):
        self.seed(f'default:{DEVICE}', self.now - 8000)
        self.claim(DEVICE, 1, self.base_ps[0][2], session='default')
        extra = self.tmp / 'other-claims'
        self.claims.rename(extra)
        self.claim(DEVICE, 1, self.base_ps[0][2], session='primary')
        options = dict(AGENT_DEVICE_CLAIMS_DIR=str(extra))
        out = self.status(**options)
        self.assertIn('owner: agent-device session primary', out)
        self.assertIn('owner: agent-device session default', out)
        (self.claims / 'primary.json').unlink()
        self.cli('run', **options)
        self.assertEqual(self.shutdowns(), [])
        self.seed(f'default:{DEVICE}', self.now - 8000)
        extra.rename(self.tmp / 'moved')
        extra.touch()
        self.cli('run', **options)
        self.assertIn('keeping every device', self.log_text())
        self.assertEqual(self.shutdowns(), [])

    def test_clone_locks_every_same_named_source_even_if_neither_is_booted(self):
        self.seed(f'testing:{CLONE}', self.now - 9000)
        self.fixture(default=[device(DEVICE, 'Gate', 'Shutdown'), device(OTHER, 'Gate', 'Shutdown')],
                     testing=[device(CLONE, 'Clone 2 of Gate')],
                     ps=[self.base_ps + [launchd_sim(100, CLONE, self.now - 7200, testing=True)]],
                     probe_leases=str(self.config.lease_dir), probe_udids=[CLONE, DEVICE, OTHER])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['testing', 'shutdown', CLONE]])
        self.assertEqual(self.probes(), [[[CLONE, 'blocked'], [DEVICE, 'blocked'], [OTHER, 'blocked']]])
        for udid in (CLONE, DEVICE, OTHER):
            self.assert_free(udid)
            record = json.loads(self.lease_path(udid).read_text())
            self.assertEqual(record['result'], 'shut down')
            self.assert_recent(record['at'])

    def test_failure_writes_outcome_and_preserves_diagnostic_for_a_waiter(self):
        self.seed(f'default:{DEVICE}', self.now - 8000)
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200)]],
                     fail={'shutdown:default': True})
        self.run_pass(expected=1)
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])
        self.assert_free()
        record = json.loads(self.lease_path().read_text())
        self.assert_recent(record['at'])
        self.assertEqual(record['result'], 'failed')
        self.assertIn('simctl failed', record['error'])
        self.assertEqual(json.loads(self.config.state_file.read_text())['attempts'][f'default:{DEVICE}']['failures'], 1)

    def test_status_reads_a_pristine_home_without_creating_files(self):
        self.assertIn('keep: shut down in', self.status())
        self.assertFalse(self.home.exists())
        self.assertEqual(self.shutdowns(), [])

    def test_kill_switch(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        self.config.pause_file.parent.mkdir(parents=True)
        self.config.pause_file.touch()
        self.assertEqual(self.run_pass(), 0)
        self.assertEqual(self.calls(), [])
        self.assertIn('paused', self.log_text())

    def test_simctl_list_timeout_does_not_wedge_the_pass(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        self.config.list_timeout = 1
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200)]],
                     hang={'list:testing': 30})
        started = time.monotonic()
        self.run_pass()
        self.assertLess(time.monotonic() - started, 15)
        self.assertIn('timed out after 1s', self.log_text())
        self.assertIn('testing set unlisted', self.log_text())
        self.assertIn(['default', 'shutdown', DEVICE], self.shutdowns(), 'the default set is still served')

    def test_simctl_default_list_timeout_ends_the_pass(self):
        self.config.list_timeout = 1
        self.fixture(default=[device(DEVICE)], hang={'list:default': 30})
        started = time.monotonic()
        self.assertEqual(self.run_pass(expected=1), 1)
        self.assertLess(time.monotonic() - started, 15)
        self.assertIn('nothing judged', self.log_text())

    def test_simctl_shutdown_timeout_does_not_wedge_the_pass(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        self.config.shutdown_timeout = 1
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200)]],
                     hang={'shutdown:default': 30})
        started = time.monotonic()
        self.assertEqual(self.run_pass(expected=1), 1)
        self.assertLess(time.monotonic() - started, 15)
        self.assertIn('could not shut down', self.log_text())
        self.assertIn('pass done', self.log_text())

    def test_unreadable_process_table_keeps_everything(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        self.fixture(default=[device(DEVICE)], ps_fail=True)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])
        self.assertIn('keeping every device', self.log_text())

    def test_single_instance_lock(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        with open(self.config.lock_file, 'a') as other:
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(self.run_pass(), 0)
        self.assertEqual(self.calls(), [])
        self.assertIn('another pass is running', self.log_text())
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]], 'runs once the lock is free')

    def test_dry_run_does_nothing(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        before = self.config.state_file.read_text()
        self.assertEqual(self.run_pass(dry_run=True), 0)
        self.assertEqual(self.shutdowns(), [])
        self.assertEqual(self.config.state_file.read_text(), before)
        self.assertIn('[dry-run] would shut down iPhone gate 0', self.log_text())

    def test_every_pass_logs_a_line(self):
        self.fixture(default=[])
        self.run_pass()
        self.assertIn('pass done: 0 booted', self.log_text())

    def test_status_reports_without_side_effects(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        before = self.config.state_file.read_text()
        out = self.status()
        self.assertIn(f'iPhone gate 0 ({DEVICE}, default set)', out)
        self.assertIn('idle 2h00m -> shut down', out)
        self.assertEqual(self.shutdowns(), [])
        self.assertEqual(self.config.state_file.read_text(), before)
        self.assertEqual(self.log_text(), '')

    def test_log_rotates(self):
        self.config.log_file.parent.mkdir(parents=True, exist_ok=True)
        self.config.log_file.write_text('x' * ((1 << 20) + 1))
        self.run_pass()
        self.assertTrue(self.config.log_file.with_name('sim-janitor.log.1').exists())
        self.assertIn('pass done:', self.log_text())
        self.assertLess(len(self.log_text()), 1024)

    # --- A: each shutdown is judged afresh ----------------------------------

    def two_idle_devices(self, *extra_tables):
        """DEVICE, idle longer, goes before OTHER. `extra_tables` are what
        ps shows at each final check, in order."""
        self.config.state_dir.mkdir(parents=True, exist_ok=True)
        self.config.state_file.write_text(json.dumps({'since': {
            f'default:{DEVICE}': self.now - 5 * 3600, f'default:{OTHER}': self.now - 5 * 3600}}))
        quiet = self.base_ps + [launchd_sim(100, DEVICE, self.now - 4 * 3600), launchd_sim(200, OTHER, self.now - 3 * 3600)]
        return quiet, dict(default=[device(DEVICE), device(OTHER, 'iPhone gate 1')], ps=[quiet, quiet, *extra_tables] if extra_tables else [quiet])

    def test_device_whose_launchd_sim_exits_during_the_final_check_is_left_alone(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        busy = self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200)]
        self.fixture(default=[device(DEVICE)], ps=[busy, self.base_ps])
        self.assertEqual(self.run_pass(), 0)
        self.assertEqual(self.shutdowns(), [], 'something else already shut it down')
        self.assertIn(f'left iPhone gate 0 ({DEVICE}, default set) alone: its launchd_sim exited', self.log_text())

    def test_a_final_check_that_cannot_finish_goes_behind_the_others(self):
        quiet, fixture = self.two_idle_devices()
        fixture['ps'] = [quiet, 'fail', quiet]
        self.fixture(**fixture)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', OTHER]])
        self.assertIn(f'kept iPhone gate 0 ({DEVICE}, default set) this pass: process table unreadable',
                      self.log_text())
        state = json.loads(self.config.state_file.read_text())
        self.assertEqual(list(state['unchecked']), [f'default:{DEVICE}'])
        self.assert_recent(state['unchecked'][f'default:{DEVICE}'])

    def test_unchecked_devices_rotate_behind_devices_that_were_checked(self):
        quiet, fixture = self.two_idle_devices()
        state = json.loads(self.config.state_file.read_text())
        state['unchecked'] = {f'default:{DEVICE}': self.now - 300}
        self.config.state_file.write_text(json.dumps(state))
        self.fixture(**fixture)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', OTHER], ['default', 'shutdown', DEVICE]],
                         'the device whose last check could not finish waits behind the other')
        self.assertEqual(json.loads(self.config.state_file.read_text())['unchecked'], {})

    def test_a_once_failed_device_is_not_starved_by_slow_checks(self):
        quiet, fixture = self.two_idle_devices()
        state = json.loads(self.config.state_file.read_text())
        # DEVICE's shutdown failed once, before OTHER's check last ran out of time.
        state['attempts'] = {f'default:{DEVICE}': dict(last=self.now - 600, failures=1)}
        state['unchecked'] = {f'default:{OTHER}': self.now - 300}
        self.config.state_file.write_text(json.dumps(state))
        self.fixture(**fixture)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE], ['default', 'shutdown', OTHER]],
                         'the least recent unsuccessful visit goes first, whatever its kind')

    def test_each_final_listing_gets_only_the_time_left(self):
        self.config.list_timeout = 30
        self.config.pass_budget = 2
        self.config.min_step = 0.1
        self.seed(f'testing:{CLONE}', self.now - 3 * 3600)
        self.fixture(default=[device(DEVICE, 'Gate', state='Shutdown')],
                     testing=[device(CLONE, 'Clone 1 of Gate')],
                     ps=[self.base_ps + [launchd_sim(100, CLONE, self.now - 7200, testing=True)]],
                     final_delay={'default': 0.4, 'testing': 30})
        started = time.monotonic()
        self.run_pass()
        self.assertLess(time.monotonic() - started, 6)
        self.assertEqual([c[0] for c in self.calls()], ['default', 'testing', 'default', 'testing'])
        self.assertIn('cannot list devices', self.log_text())
        self.assertIn(f'testing:{CLONE}', json.loads(self.config.state_file.read_text())['unchecked'])

    def test_owner_arriving_during_an_earlier_shutdown_keeps_the_next_device(self):
        quiet, fixture = self.two_idle_devices()
        test_run = [800, 400, lstart(self.now), f'/usr/bin/xcodebuild test -destination id={OTHER}']
        fixture['ps'] = [quiet, quiet, quiet + [test_run]]
        self.fixture(**fixture)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])
        self.assertIn(f'kept iPhone gate 1 ({OTHER}, default set): an owner arrived (process 800', self.log_text())

    def test_reboot_during_an_earlier_shutdown_resets_the_next_devices_idle_time(self):
        quiet, fixture = self.two_idle_devices()
        rebooted = self.base_ps + [launchd_sim(100, DEVICE, self.now - 4 * 3600), launchd_sim(201, OTHER, self.now - 30)]
        fixture['ps'] = [quiet, quiet, rebooted]
        self.fixture(**fixture)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])
        self.assertRegex(self.log_text(), rf'kept iPhone gate 1 \({OTHER}, default set\): idle only 3[0-9]s now')

    def test_each_device_gets_its_own_final_look(self):
        quiet, fixture = self.two_idle_devices()
        self.fixture(**fixture)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE], ['default', 'shutdown', OTHER]])
        lists = [call for call in self.calls() if call[1] == 'list']
        self.assertEqual(len(lists), 4, 'one pass listing of both sets, then the default set before each shutdown')
        self.assertEqual(int((self.bin / 'ps.count').read_text()), 3, 'one ps for the pass, one per device')

    # --- B: the lease file is locked through the shutdown -------------------

    def probes(self):
        try:
            return [json.loads(line) for line in (self.bin / 'probes.log').read_text().splitlines()]
        except FileNotFoundError:
            return []

    def test_lease_is_locked_while_simctl_shutdown_runs(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200)]],
                     probe_leases=str(self.config.lease_dir))
        self.run_pass()
        self.assertEqual(self.probes(), [[[DEVICE, 'blocked']]], 'a lease started now waits for the janitor')
        self.assert_free()
        outcome = json.loads(self.lease_path().read_text())
        self.assertEqual(outcome['result'], 'shut down')

    def test_clone_shutdown_locks_the_source_lease_too(self):
        self.seed(f'testing:{CLONE}', self.now - 3 * 3600)
        self.fixture(default=[device(DEVICE, 'Gate', state='Shutdown')],
                     testing=[device(CLONE, 'Clone 1 of Gate')],
                     ps=[self.base_ps + [launchd_sim(100, CLONE, self.now - 7200, testing=True)]],
                     probe_leases=str(self.config.lease_dir), probe_udids=[CLONE, DEVICE])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['testing', 'shutdown', CLONE]])
        self.assertEqual(self.probes(), [[[CLONE, 'blocked'], [DEVICE, 'blocked']]])

    def test_lease_taken_before_the_lock_keeps_the_device(self):
        self.config.lease_dir.mkdir(parents=True)
        self.config.state_file.write_text(json.dumps({'since': {
            f'default:{DEVICE}': self.now - 7200, f'testing:{CLONE}': self.now - 3600}}))
        self.fixture(default=[device(DEVICE, 'Gate')], testing=[device(CLONE, 'Clone 1 of Gate')],
                     ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 9000),
                                    launchd_sim(200, CLONE, self.now - 9000, testing=True)]],
                     wait_on_shutdown=DEVICE)
        with subprocess.Popen([str(SCRIPT), 'run'], env=self.env()) as janitor:
            self.wait_for_simctl()
            with self.lease_path(CLONE).open('a') as lease:
                fcntl.flock(lease, fcntl.LOCK_SH)
                (self.bin / 'continue').touch()
                self.assertEqual(janitor.wait(timeout=10), 0)
                self.assert_free(DEVICE)
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])
        self.assertIn(f'an owner arrived (lease on {CLONE})', self.log_text())
        self.assert_recent(json.loads(self.config.state_file.read_text())['since'][f'testing:{CLONE}'])

    def test_lease_waits_for_the_janitor_and_says_it_shut_the_device_down(self):
        self.config.lease_dir.mkdir(parents=True)
        path = self.lease_path()
        env = self.env()
        with open(path, 'a+') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            wrapper = subprocess.Popen([str(SCRIPT), 'lease', DEVICE, '--',
                                        sys.executable, '-c', 'print("ran")'],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
            self.assertTrue(select.select([wrapper.stderr], [], [], 5)[0], 'missing wait notice')
            self.assertIsNone(wrapper.poll(), 'the lease blocks rather than failing')
            held.truncate(0)
            held.write(json.dumps(dict(result='shut down', at=time.time(), pid=1)) + '\n')
            held.flush()
        out, err = wrapper.communicate(timeout=30)
        self.assertEqual(wrapper.returncode, 0)
        self.assertEqual(out.strip(), 'ran', 'the command still runs')
        self.assertIn('waiting for sim-janitor', err)
        self.assertIn(f'sim-janitor shut {DEVICE} down while this lease waited', err)

    def test_lease_that_did_not_wait_says_nothing(self):
        self.config.lease_dir.mkdir(parents=True)
        self.lease_path().write_text(
            json.dumps(dict(result='shut down', at=time.time(), pid=1)) + '\n')
        env = self.env()
        result = subprocess.run([str(SCRIPT), 'lease', DEVICE, '--', 'true'],
                                capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, '')

    # --- C: budget and retry order ------------------------------------------

    def test_shutdown_timeout_is_capped_at_the_pass_budget(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        self.config.pass_budget = 3
        self.config.shutdown_timeout = 60
        self.config.min_step = 0.5
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200)]],
                     hang={'shutdown:default': 30})
        started = time.monotonic()
        self.assertEqual(self.run_pass(expected=1), 1)
        self.assertLess(time.monotonic() - started, 10)
        self.assertRegex(self.log_text(), r'could not shut down .* timed out after [23]s')

    def test_a_device_that_times_out_does_not_starve_the_next(self):
        quiet, fixture = self.two_idle_devices()
        self.fixture(hang_device={DEVICE: 30}, **fixture)
        self.config.pass_budget = 3
        self.config.shutdown_timeout = 2.5
        self.config.min_step = 1
        self.run_pass(expected=1)
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])
        self.assertIn('pass budget spent, 1 device(s) wait for the next pass', self.log_text())
        attempts = json.loads(self.config.state_file.read_text())['attempts']
        self.assertEqual(attempts[f'default:{DEVICE}']['failures'], 1)
        self.age_cache(300)
        self.fixture(hang_device={DEVICE: 30}, **fixture)
        self.run_pass(expected=1)
        self.assertEqual(self.shutdowns()[1], ['default', 'shutdown', OTHER],
                         'the device that never failed goes first')

    def test_repeated_shutdown_failures_back_off(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        self.config.shutdown_timeout = 1
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200)]],
                     hang_device={DEVICE: 30})
        self.run_pass(expected=1)
        self.age_cache(300)
        self.run_pass(expected=1)
        self.assertEqual(len(self.shutdowns()), 2)
        self.age_cache(290)
        self.run_pass()
        self.assertEqual(len(self.shutdowns()), 2, 'two failures in a row wait 10 minutes')
        self.assertIn('failed to shut down 2 times in a row, next try in 5m', self.log_text())
        self.assertIn('2 failed shutdown(s) in a row, next try in 5m', self.status())
        self.age_cache(320)
        self.run_pass(expected=1)
        self.assertEqual(len(self.shutdowns()), 3)

    def test_success_clears_the_failure_count(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        state = json.loads(self.config.state_file.read_text())
        state['attempts'] = {f'default:{DEVICE}': dict(last=self.now - 3600, failures=3)}
        self.config.state_file.write_text(json.dumps(state))
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])
        self.assertEqual(json.loads(self.config.state_file.read_text())['attempts'], {})

    # --- D: the pause switch between shutdowns ------------------------------

    def test_pause_appearing_mid_pass_stops_before_the_next_shutdown(self):
        quiet, fixture = self.two_idle_devices()
        self.config.pause_file.parent.mkdir(parents=True)
        self.fixture(touch_on_shutdown=str(self.config.pause_file), **fixture)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])
        self.assertIn(f'paused: {self.config.pause_file} appeared, 1 device(s) left booted', self.log_text())
        self.assertIn('stopped: paused', self.log_text())

    # --- E: agent-device session activity -----------------------------------

    def live_session(self, updated, events=None, session='t3-session', events_dir='t3-session', **extra):
        """A claim whose daemon runs, with its events file touched at `events`."""
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        state_dir = self.home / 'agent-device-state'
        daemon = [4242, 1, lstart(self.now - 9000), '/opt/homebrew/bin/node /x/agent-device/dist/src/internal/daemon.js']
        self.claim(DEVICE, 4242, lstart(self.now - 9000), session=session, stateDir=str(state_dir),
                   updatedAtMs=int(updated * 1000), **extra)
        if events is not None:
            folder = state_dir / 'sessions' / events_dir
            folder.mkdir(parents=True)
            (folder / 'events.ndjson').write_text('{}\n')
            os.utime(folder / 'events.ndjson', (events, events))
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200), daemon]])

    def test_session_quiet_past_the_cap_does_not_own_the_device(self):
        self.live_session(updated=self.now - 3 * 3600, events=self.now - 2.5 * 3600)
        status = self.status()
        self.assertIn('not an owner: agent-device session t3-session (daemon 4242): '
                      'last activity 2h30m ago, past the 2h00m session cap', status)
        self.assertIn('owners: none found', status)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])

    def test_recent_session_events_keep_the_device(self):
        self.live_session(updated=self.now - 3 * 3600, events=self.now - 300, session='t3:odd name',
                          events_dir='t3_odd_name')
        self.assertIn('owner: agent-device session t3:odd name (daemon 4242), last activity 5m ago', self.status())
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])

    def test_recent_claim_update_keeps_the_device(self):
        self.live_session(updated=self.now - 60, events=self.now - 3 * 3600)
        self.assertIn('last activity 1m ago', self.status())
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])

    def test_unreadable_session_activity_counts_as_in_use(self):
        self.live_session(updated=self.now - 3 * 3600, events=None)
        self.assertIn('last activity unknown', self.status())
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])

    def test_abandoned_claim_does_not_own_the_device(self):
        self.live_session(updated=self.now - 60, events=self.now - 60, abandonedAtMs=int((self.now - 60) * 1000))
        self.assertIn('not an owner: agent-device session t3-session: closed 1m ago (claim abandoned)', self.status())
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])

    def test_transient_command_claim_owns_while_its_daemon_runs(self):
        self.live_session(updated=self.now - 3 * 3600, session='transient:install',
                          **{'transientCommand': 'install'})
        record = json.loads((self.claims / 'transient_install.json').read_text())
        record['claimOwnerKind'] = 'transient-command'
        (self.claims / 'transient_install.json').write_text(json.dumps(record))
        self.assertIn('running one command', self.status())
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])

    def test_session_cap_from_environment_and_flag(self):
        self.config.session_cap = 45 * 60
        self.live_session(updated=self.now - 3 * 3600, events=self.now - 3600)
        self.assertIn('past the 45m session cap', self.status())
        self.assertIn('past the 30m session cap', self.status('--session-idle-minutes', '30'))
        self.assertIn('owner: agent-device session', self.status('--session-idle-minutes=90'))

    # --- F: devices a test names some other way -----------------------------

    def app(self, pid, started, path='Containers/Bundle/Application', parent=100, stat='Ss'):
        bundle = f'{HOST}/CoreSimulator/Devices/{DEVICE}/data/{path}/6F1D2C3B-4A5E-4F60-8A7B-9C0D1E2F3A4B'
        return [pid, parent, lstart(started), f'{bundle}/Some App.app/SomeApp -AppleLanguages (en)', stat]

    def test_recent_app_start_in_the_device_tree_keeps_it(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        self.fixture(default=[device(DEVICE)],
                     ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200), self.app(110, self.now - 10 * 60)]])
        self.assertIn('last app or test start: 10m ago, process 110', self.status())
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200)]])
        self.age_cache(15 * 60)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [], 'idle from the app start, even after the app exits')
        self.age_cache(6 * 60)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])

    def test_long_running_app_does_not_pin_the_device(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        self.fixture(default=[device(DEVICE)],
                     ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200), self.app(110, self.now - 7000)]])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])

    def test_extensions_and_system_daemons_are_not_activity(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        widget = [111, 100, lstart(self.now - 60), f'{HOST}/CoreSimulator/Devices/{DEVICE}/data/Containers/Bundle/'
                  'Application/6F1D2C3B-4A5E-4F60-8A7B-9C0D1E2F3A4B/App.app/PlugIns/Widgets.appex/Widgets']
        daemon = [112, 100, lstart(self.now - 60), '/Library/Developer/CoreSimulator/Volumes/iOS/usr/libexec/diagnosticd']
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200), widget, daemon]])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])

    def test_test_runner_and_xctest_starts_are_activity(self):
        for command in (f'{HOST}/CoreSimulator/Devices/{DEVICE}/data/Containers/Bundle/Application/'
                        '6F1D2C3B-4A5E-4F60-8A7B-9C0D1E2F3A4B/AppUITests-Runner.app/AppUITests-Runner',
                        '/Applications/Xcode.app/Contents/Developer/Platforms/iPhoneSimulator.platform/'
                        'Developer/Library/Xcode/Agents/xctest'):
            self.seed(f'default:{DEVICE}', self.now - 7200)
            self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [
                launchd_sim(100, DEVICE, self.now - 7200), [110, 100, lstart(self.now - 300), command]]])
            self.assertIn('last app or test start: 5m ago, process 110', self.status())
            self.run_pass()
            self.assertEqual(self.shutdowns(), [])

    def test_destination_by_name_owns_every_booted_device_with_that_name(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        xcodebuild = [500, 400, lstart(self.now - 60), '/usr/bin/xcodebuild test -scheme App '
                      '-destination platform=iOS Simulator,name=iPhone gate 0,OS=latest -quiet']
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200), xcodebuild]])
        self.assertIn("owner: process 500 names it 'iPhone gate 0' in -destination", self.status())
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])

    def test_destination_with_another_name_does_not_own(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        xcodebuild = [500, 400, lstart(self.now - 60),
                      "/bin/zsh -c xcodebuild test -destination 'platform=iOS Simulator,name=iPhone gate 01' | xcbeautify"]
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200), xcodebuild]])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])

    def test_destination_names_parsing(self):
        commands = [
            'xcodebuild -destination platform=iOS Simulator,name=iPhone 17 Pro,OS=27.2 -scheme A',
            "sh -c xcodebuild -destination 'platform=iOS Simulator,name=iPhone 17' | xcbeautify",
            'xcodebuild -destination id=' + DEVICE,
            'maestro test flow.yaml',
        ]
        self.fixture(default=[device(DEVICE, 'iPhone 17'), device(OTHER, 'iPhone 17 Pro')],
                     ps=[self.base_ps + [[pid, 1, lstart(self.now), cmd] for pid, cmd in enumerate(commands, 800)]])
        out = self.status()
        self.assertIn("process 800 names it 'iPhone 17 Pro'", out)
        self.assertIn("process 801 names it 'iPhone 17'", out)
        self.assertEqual(out.count('names it'), 2)

    def test_clone_is_owned_through_its_source_name(self):
        self.seed(f'testing:{CLONE}', self.now - 3 * 3600)
        xcodebuild = [500, 400, lstart(self.now - 60), 'xcodebuild test -destination platform=iOS Simulator,name=Gate']
        self.fixture(default=[device(DEVICE, 'Gate', state='Shutdown')],
                     testing=[device(CLONE, 'Clone 1 of Gate')],
                     ps=[self.base_ps + [launchd_sim(100, CLONE, self.now - 7200, testing=True), xcodebuild]])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])

    def test_debugger_attached_in_the_device_tree_owns_it(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        self.fixture(default=[device(DEVICE)],
                     ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200), self.app(110, self.now - 7000, stat='SXs')]])
        self.assertIn('owner: process 110 is being debugged', self.status())
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])

    def test_traced_process_outside_the_device_tree_does_not_own_it(self):
        self.seed(f'default:{DEVICE}', self.now - 3 * 3600)
        other = [300, 1, lstart(self.now - 60), '/usr/bin/some-tool', 'SX']
        self.fixture(default=[device(DEVICE)], ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200), other]])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [['default', 'shutdown', DEVICE]])


class NativeSafetyTest(Fixture):
    """Conservative behavior for incomplete evidence and interrupted checks."""

    def test_concurrent_pass_and_source_lease_waiting_during_final_clone_check(self):
        self.seed(f'testing:{CLONE}', self.now - 9000)
        self.fixture(default=[device(DEVICE, 'Gate', 'Shutdown')], testing=[device(CLONE, 'Clone 1 of Gate')],
                     ps=[self.base_ps + [launchd_sim(100, CLONE, self.now - 7200, testing=True)]],
                     wait_on_final='testing')
        env = self.env()
        with subprocess.Popen([SCRIPT, 'run'], env=env) as janitor:
            self.wait_for_simctl()
            with self.assertRaises(BlockingIOError):
                self.assert_free(CLONE)
            with self.assertRaises(BlockingIOError):
                self.assert_free(DEVICE)
            before = self.calls()
            self.run_pass()
            self.assertIn(f'another pass is running (pid {janitor.pid})', self.log_text())
            self.assertEqual(self.calls(), before)
            with subprocess.Popen([SCRIPT, 'lease', DEVICE, '--', '/bin/echo', 'ran'], env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as lease:
                try:
                    self.assertTrue(select.select([lease.stderr], [], [], 3)[0], 'missing wait notice')
                    self.assertIsNone(lease.poll())
                finally:
                    (self.bin / 'continue').touch()
                out, err = lease.communicate(timeout=10)
                self.assertEqual((lease.returncode, out), (0, 'ran\n'))
                self.assertIn(f'shut {DEVICE} down while this lease waited', err)
            self.assertEqual(janitor.wait(timeout=10), 0)
        self.assertEqual(self.shutdowns(), [['testing', 'shutdown', CLONE]])
        self.assert_free(CLONE)
        self.assert_free(DEVICE)

    def test_clone_changing_sources_during_the_locked_check_waits_for_a_new_pass(self):
        key = f'testing:{CLONE}'
        self.seed(key, self.now - 9000)
        default = [device(DEVICE, 'Gate', 'Shutdown'), device(OTHER, 'Other Gate', 'Shutdown')]
        self.fixture(default=default, testing=[device(CLONE, 'Clone 1 of Gate')],
                     final_sets=dict(default=default, testing=[device(CLONE, 'Clone 1 of Other Gate')]),
                     ps=[self.base_ps + [launchd_sim(100, CLONE, self.now - 7200, testing=True)]])
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])
        self.assertIn('source devices changed', self.log_text())
        self.assert_recent(json.loads(self.config.state_file.read_text())['unchecked'][key])
        self.assert_free(CLONE)
        self.assert_free(DEVICE)
        self.assertFalse(self.lease_path(OTHER).exists())

    def test_invalid_or_duplicate_process_rows_cannot_authorize_shutdown(self):
        self.seed(f'default:{DEVICE}', self.now - 9000)
        for row in ('4100 1 Sr', '1 0 Ss Wed Dec 30 12:34:56 2026 duplicate'):
            with self.subTest(row=row):
                (self.bin / 'ps').write_text(
                    f"#!/bin/sh\necho '1 0 Ss Wed Dec 30 00:00:00 2026 launchd'\n"
                    f"echo '43 1 Ss {lstart(self.now - 8000)} launchd_sim /Devices/{DEVICE}/data'\n"
                    f"echo '{row}'\n")
                self.assertIn('keep: cannot judge (process table unreadable', self.status())
                self.run_pass()
                self.assertEqual(self.shutdowns(), [])

    def test_duplicate_device_identity_aborts_the_entire_listing(self):
        self.fixture(default=[device(DEVICE), device(DEVICE.lower(), 'duplicate')],
                     ps=[self.base_ps + [launchd_sim(100, DEVICE, self.now - 7200)]])
        self.seed(f'default:{DEVICE}', self.now - 8000)
        self.run_pass(expected=1)
        self.assertIn('duplicate UDID', self.log_text())
        self.assertEqual(self.shutdowns(), [])

    def test_unreadable_claim_entry_does_not_mean_no_owner(self):
        self.seed(f'default:{DEVICE}', self.now - 8000)
        (self.claims / 'partial.json').mkdir(parents=True)
        self.assertIn('keep: cannot judge (agent-device claims', self.status())
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])

    def test_incoming_lease_cannot_redirect_or_overwrite_an_unrelated_file(self):
        other = self.tmp / 'untouched'
        other.write_text('unchanged')
        self.config.lease_dir.mkdir(parents=True)
        self.lease_path().symlink_to(other)
        self.cli('lease', DEVICE, '--', 'true', expected=1)
        self.seed(f'default:{DEVICE}', self.now - 9000)
        self.run_pass()
        self.assertEqual(self.shutdowns(), [])
        self.assertEqual(other.read_text(), 'unchanged')

    def test_pass_budget_applies_even_to_first_listing(self):
        self.config.pass_budget = 1
        self.config.list_timeout = 10
        self.fixture(hang={'list:default': 12})
        started = time.monotonic()
        self.run_pass(expected=1)
        self.assertLess(time.monotonic() - started, 5)
        self.assertIn('timed out', self.log_text())
        self.assertFalse(self.config.state_file.exists())

    def test_nonfinite_options_are_rejected_before_inventory(self):
        for option in ('--grace-minutes=inf', '--grace-minutes=NaN', '--session-idle-minutes=-inf'):
            self.cli('run', option, expected=2)
        self.assertEqual(self.calls(), [])

if __name__ == '__main__':
    unittest.main()
