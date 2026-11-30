"""Offline tests for tools/ebay_mcp_launcher.py. No Node.js, npm package or network is used:
the install folder and `node` are fakes, so these test the launcher, not eBay's server."""
import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location('ebay_mcp_launcher', ROOT / 'tools' / 'ebay_mcp_launcher.py')
launcher = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(launcher)

CLIENT_ID = 'test-client-id-123'
SECRET = 'test-secret-should-never-leak'
ENV_TEXT = f"""# local settings
EBAY_CLIENT_ID={CLIENT_ID}
EBAY_CLIENT_SECRET={SECRET}
EBAY_MARKETPLACE_ID=EBAY_GB
EBAY_SHIP_TO_COUNTRY=NO
TRADERA_APP_KEY=tradera-secret
DEEPSEEK_API_KEY=deepseek-secret
"""


def fake_install(home, version=launcher.VERSION, integrity=launcher.INTEGRITY, lock=True):
    package = home / 'node_modules' / '@ebay' / 'npm-public-api-mcp'
    (package / 'dist').mkdir(parents=True)
    (package / 'dist' / 'index.js').write_text('// fake', encoding='utf-8')
    (package / 'package.json').write_text(json.dumps({'name': launcher.PACKAGE, 'version': version}), encoding='utf-8')
    if lock:
        (home / 'package-lock.json').write_text(json.dumps({'packages': {
            'node_modules/@ebay/npm-public-api-mcp': {'version': version, 'integrity': integrity}}}), encoding='utf-8')
    return package / 'dist' / 'index.js'


@pytest.fixture
def env_file(tmp_path):
    path = tmp_path / 'project' / '.env'
    path.parent.mkdir()
    path.write_text(ENV_TEXT, encoding='utf-8')
    return path


def test_server_gets_only_the_ebay_keys_and_read_only_settings(env_file):
    parent = {'PATH': '/usr/bin', 'SYSTEMROOT': r'C:\Windows', 'EBAY_API_ENV': 'sandbox',
              'EBAY_TOKEN_TYPE': 'user', 'EBAY_REFRESH_TOKEN': 'refresh-secret',
              'EBAY_API_DOC_URL_FILE': 'specs.txt', 'ebay_required_scopes': 'https://api.ebay.com/oauth/api_scope/sell.inventory',
              'DEEPSEEK_API_KEY': 'deepseek-secret', 'LOG_FILE_PATH': ''}
    env = launcher.server_environment(parent, launcher.read_env_file(env_file))
    assert env['EBAY_CLIENT_ID'] == CLIENT_ID and env['EBAY_CLIENT_SECRET'] == SECRET
    assert env['EBAY_API_ENV'] == 'production'  # sandbox would allow POST/PUT/DELETE in 1.2.0
    assert env['EBAY_TOKEN_TYPE'] == 'application'
    assert env['EBAY_REQUIRED_SCOPES'] == 'https://api.ebay.com/oauth/api_scope'
    assert sorted(k for k in env if k.upper().startswith('EBAY_')) == sorted(
        ['EBAY_CLIENT_ID', 'EBAY_CLIENT_SECRET', 'EBAY_API_ENV', 'EBAY_TOKEN_TYPE', 'EBAY_REQUIRED_SCOPES'])
    assert 'DEEPSEEK_API_KEY' not in env and 'TRADERA_APP_KEY' not in env
    assert env['PATH'] == '/usr/bin' and env['SYSTEMROOT'] == r'C:\Windows'


def test_missing_key_is_named_without_showing_any_value(tmp_path):
    path = tmp_path / '.env'
    path.write_text(f'EBAY_CLIENT_ID=\nEBAY_CLIENT_SECRET={SECRET}\n', encoding='utf-8')
    with pytest.raises(launcher.LauncherError) as error:
        launcher.server_environment({}, launcher.read_env_file(path))
    assert 'EBAY_CLIENT_ID' in str(error.value) and SECRET not in str(error.value)


def test_missing_env_file_is_reported(tmp_path):
    with pytest.raises(launcher.LauncherError, match='not found'):
        launcher.read_env_file(tmp_path / '.env')


def test_reviewed_install_is_accepted(tmp_path):
    entry = fake_install(tmp_path)
    assert launcher.verify_install(tmp_path) == entry


@pytest.mark.parametrize('change, message', [
    ({'version': '1.3.0'}, 'not the reviewed'),
    ({'integrity': 'sha512-somethingelse=='}, 'integrity hash differs'),
    ({'lock': False}, 'No package-lock.json'),
])
def test_other_or_changed_package_is_refused(tmp_path, change, message):
    fake_install(tmp_path, **change)
    with pytest.raises(launcher.LauncherError, match=message):
        launcher.verify_install(tmp_path)


def test_missing_package_is_refused(tmp_path):
    with pytest.raises(launcher.LauncherError, match='not installed'):
        launcher.verify_install(tmp_path)


def test_env_file_in_the_server_folder_is_refused(tmp_path):
    fake_install(tmp_path)
    (tmp_path / '.env').write_text('EBAY_API_ENV=sandbox\n', encoding='utf-8')
    with pytest.raises(launcher.LauncherError, match='remove that file'):
        launcher.verify_install(tmp_path)


@pytest.mark.parametrize('text, major', [('v22.11.0\n', 22), ('v20.18.1', 20), ('24.0.0', 24), ('', None), ('node', None)])
def test_node_version_parsing(text, major):
    assert launcher.node_major(text) == major


def test_old_node_is_refused(monkeypatch):
    monkeypatch.setattr(launcher.subprocess, 'run',
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout='v20.18.1\n', stderr=''))
    with pytest.raises(launcher.LauncherError, match='22 or newer'):
        launcher.check_node('node')


def _prepare_start(monkeypatch, tmp_path, env_file):
    home = tmp_path / 'install'
    entry = fake_install(home)
    monkeypatch.setenv('EBAY_MCP_HOME', str(home))
    monkeypatch.setenv('EBAY_API_ENV', 'sandbox')
    monkeypatch.setattr(launcher, 'ENV_FILE', env_file)
    monkeypatch.setattr(launcher, 'node_executable', lambda: '/fake/node')
    monkeypatch.setattr(launcher, 'check_node', lambda node: 'v22.11.0')
    return home, entry


def test_start_passes_secrets_only_in_the_environment(monkeypatch, tmp_path, env_file):
    home, entry = _prepare_start(monkeypatch, tmp_path, env_file)
    started = {}

    def fake_execve(path, argv, env):
        started.update(path=path, argv=argv, env=env, cwd=Path.cwd())
        raise SystemExit(0)

    def fake_run(argv, env=None, cwd=None):
        started.update(path=argv[0], argv=argv, env=env, cwd=Path(cwd))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(launcher.os, 'execve', fake_execve)
    monkeypatch.setattr(launcher.subprocess, 'run', fake_run)
    monkeypatch.chdir(env_file.parent)  # Claude Code starts servers in the project folder
    with pytest.raises(SystemExit) if launcher.os.name != 'nt' else _nothing():
        launcher.main([])
    assert started['argv'] == ['/fake/node', str(entry)]
    assert not any(SECRET in part or CLIENT_ID in part for part in started['argv'])
    assert started['env']['EBAY_CLIENT_SECRET'] == SECRET and started['env']['EBAY_API_ENV'] == 'production'
    assert started['cwd'].resolve() == home.resolve()  # not the project folder with its .env


def test_check_starts_nothing_and_prints_no_secret(monkeypatch, tmp_path, env_file, capsys):
    _prepare_start(monkeypatch, tmp_path, env_file)
    monkeypatch.setattr(launcher.os, 'execve', lambda *a: pytest.fail('server started'))
    monkeypatch.setattr(launcher.subprocess, 'run', lambda *a, **k: pytest.fail('server started'))
    assert launcher.main(['--check']) == 0
    captured = capsys.readouterr()
    assert captured.out == ''  # stdout is the MCP channel
    assert 'OK' in captured.err and SECRET not in captured.err and CLIENT_ID not in captured.err


def test_problems_exit_without_starting(monkeypatch, tmp_path, env_file, capsys):
    monkeypatch.setenv('EBAY_MCP_HOME', str(tmp_path / 'empty'))
    monkeypatch.setattr(launcher, 'ENV_FILE', env_file)
    monkeypatch.setattr(launcher, 'node_executable', lambda: '/fake/node')
    monkeypatch.setattr(launcher, 'check_node', lambda node: 'v22.11.0')
    assert launcher.main([]) == 2
    assert 'not installed' in capsys.readouterr().err


@pytest.mark.skipif(shutil.which('git') is None, reason='git not installed')
@pytest.mark.parametrize('path', ['.env', '.env.local', '.claude/settings.local.json', 'ebay_raw/search.json'])
def test_local_secrets_and_raw_responses_are_git_ignored(path):
    result = subprocess.run(['git', 'check-ignore', '-q', '--no-index', path], cwd=ROOT)
    if result.returncode == 128:
        pytest.skip('not a git checkout')
    assert result.returncode == 0, f'{path} is not ignored by .gitignore'


class _nothing:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False
