"""Start eBay's official MCP server for Claude Code, read-only, with the eBay keys from this project's .env.

A development aid for checking eBay API assumptions from Claude Code. watcher.py and app.py
never import it, and the watcher does not need Node.js or the MCP server to run.

What it does, and why:
- Runs one exact, locally installed version of @ebay/npm-public-api-mcp and checks the
  installed package's npm integrity hash first, so a different or changed package is refused.
  It never runs npx, which would fetch whatever versions match at launch time.
- Reads only EBAY_CLIENT_ID and EBAY_CLIENT_SECRET from .env and gives them to the server
  in its environment, never on the command line. Nothing is printed except key names.
- Forces application-token mode with the Browse scope only, and the production
  environment: in version 1.2.0, production allows only REST GET and GraphQL queries,
  while "sandbox" allows every HTTP method. No refresh token is ever passed, so the server
  cannot act as your eBay account.
- Removes every other EBAY_* setting and every other key in .env (DeepSeek, Tradera) from
  the server's environment, and starts it in its install folder, so the server's own
  dotenv loading cannot pick up this project's .env.

Usage (PowerShell, from the project folder):
    python tools/ebay_mcp_launcher.py --install-help   # how to install the pinned version
    python tools/ebay_mcp_launcher.py --check          # check everything, start nothing
    python tools/ebay_mcp_launcher.py                  # start the server (Claude Code does this)

Messages go to stderr; stdout belongs to the MCP protocol.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from dotenv import dotenv_values

PACKAGE = '@ebay/npm-public-api-mcp'
VERSION = '1.2.0'
# npm "dist.integrity" of the reviewed 1.2.0 tarball (checked against the registry on 2026-11-30).
INTEGRITY = 'sha512-5wODVgv0fMqtmtOqlGY1pzHcWXJV7CKW9rMX/l90s7aZTsvOeOZOXY8Psxh90vzm10RmhFqTWMNEpUmzHSQZNw=='
BROWSE_SCOPE = 'https://api.ebay.com/oauth/api_scope'
MIN_NODE_MAJOR = 22  # upstream README: "Node.js 22 or higher"
CREDENTIAL_KEYS = ('EBAY_CLIENT_ID', 'EBAY_CLIENT_SECRET')
# Settings the 1.2.0 server reads besides the keys. EBAY_API_DOC_URL_FILE would replace the
# spec search with tools built from arbitrary OpenAPI files, so it is removed with the rest.
SERVER_SETTINGS = {
    'EBAY_TOKEN_TYPE': 'application',
    'EBAY_REQUIRED_SCOPES': BROWSE_SCOPE,
    'EBAY_API_ENV': 'production',
}
ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / '.env'


class LauncherError(Exception):
    """Something to fix before the server can start. The message never contains a secret."""


def install_dir(environ=None):
    """Where the pinned version is installed: EBAY_MCP_HOME, else a per-user folder outside the project."""
    environ = os.environ if environ is None else environ
    if environ.get('EBAY_MCP_HOME'):
        return Path(environ['EBAY_MCP_HOME'])
    if os.name == 'nt' and environ.get('LOCALAPPDATA'):
        return Path(environ['LOCALAPPDATA']) / 'ebay-mcp' / VERSION
    return Path.home() / '.local' / 'share' / 'ebay-mcp' / VERSION


def read_env_file(path=None):
    """All values in .env, without touching this process's environment."""
    path = Path(path or ENV_FILE)
    if not path.is_file():
        raise LauncherError(f'{path} not found. Copy .env.example to .env and fill in your eBay keys.')
    return {key: value for key, value in dotenv_values(path).items() if key}


def credentials(values):
    missing = [key for key in CREDENTIAL_KEYS if not (values.get(key) or '').strip()]
    if missing:
        raise LauncherError('Fill in ' + ' and '.join(missing) + ' in .env')
    return {key: values[key].strip() for key in CREDENTIAL_KEYS}


def server_environment(base_env, env_file_values):
    """The server's environment: the parent's, minus every eBay setting and .env secret, plus the keys."""
    removed = {key.upper() for key in env_file_values}
    env = {key: value for key, value in base_env.items()
           if not key.upper().startswith('EBAY_') and key.upper() not in removed}
    env.update(credentials(env_file_values))
    env.update(SERVER_SETTINGS)
    return env


def verify_install(home):
    """Path to the server's entry script, after checking that exactly the reviewed package is installed."""
    home = Path(home)
    hint = ' Run: python tools/ebay_mcp_launcher.py --install-help'
    package_dir = home / 'node_modules' / '@ebay' / 'npm-public-api-mcp'
    try:
        manifest = json.loads((package_dir / 'package.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise LauncherError(f'{PACKAGE} is not installed in {home}.' + hint) from None
    if manifest.get('name') != PACKAGE or manifest.get('version') != VERSION:
        raise LauncherError(f'{home} has {manifest.get("name")}@{manifest.get("version")}, '
                            f'not the reviewed {PACKAGE}@{VERSION}.' + hint)
    try:
        lock = json.loads((home / 'package-lock.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise LauncherError(f'No package-lock.json in {home}, so the installed package cannot be checked.' + hint) from None
    locked = (lock.get('packages') or {}).get('node_modules/@ebay/npm-public-api-mcp') or {}
    if locked.get('integrity') != INTEGRITY:
        raise LauncherError(f'The installed {PACKAGE} does not match the reviewed {VERSION} tarball '
                            '(npm integrity hash differs). Reinstall it.' + hint)
    entry = package_dir / 'dist' / 'index.js'
    if not entry.is_file():
        raise LauncherError(f'{entry} is missing. Reinstall the package.' + hint)
    if (home / '.env').exists():
        raise LauncherError(f'{home / ".env"} exists. The server loads a .env from its working folder, '
                            'so remove that file; the launcher passes the keys itself.')
    return entry


def node_executable():
    node = shutil.which('node')
    if not node:
        raise LauncherError(f'Node.js {MIN_NODE_MAJOR} or newer is needed, and `node` was not found on PATH.')
    return node


def node_major(version_text):
    match = re.match(r'v?(\d+)\.', (version_text or '').strip())
    return int(match.group(1)) if match else None


def check_node(node):
    out = subprocess.run([node, '--version'], capture_output=True, text=True, timeout=30)
    major = node_major(out.stdout)
    if major is None or major < MIN_NODE_MAJOR:
        raise LauncherError(f'Node.js {MIN_NODE_MAJOR} or newer is needed; found {out.stdout.strip() or "unknown"}.')
    return out.stdout.strip()


def install_help(home):
    return '\n'.join([
        f'Install the reviewed {PACKAGE}@{VERSION} outside the project (needs Node.js {MIN_NODE_MAJOR}+ and npm):',
        '',
        '  PowerShell:',
        f'    $dir = "{home}"',
        '    New-Item -ItemType Directory -Force $dir | Out-Null',
        f'    npm install --prefix $dir --ignore-scripts --save-exact {PACKAGE}@{VERSION}',
        '',
        'npm writes package-lock.json there, which pins every dependency from then on;',
        'do not run npm install or npm update in that folder again unless you mean to upgrade.',
        'Then check it:  python tools/ebay_mcp_launcher.py --check',
    ])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--check', action='store_true', help='Check Node.js, the install and .env; start nothing')
    parser.add_argument('--install-help', action='store_true', help='Show how to install the pinned version')
    args = parser.parse_args(argv)
    home = install_dir()
    if args.install_help:
        print(install_help(home), file=sys.stderr)
        return 0
    try:
        node = node_executable()
        node_version = check_node(node)
        entry = verify_install(home)
        env = server_environment(os.environ, read_env_file())
    except (LauncherError, OSError, subprocess.SubprocessError) as exc:
        print(f'ebay-mcp launcher: {exc}', file=sys.stderr)
        return 2
    if args.check:
        print(f'ebay-mcp launcher: OK. Node {node_version}, {PACKAGE}@{VERSION} (integrity checked) in {home}; '
              f'EBAY_CLIENT_ID and EBAY_CLIENT_SECRET found; application token, scope {BROWSE_SCOPE}, '
              'production (GET/query only).', file=sys.stderr)
        return 0
    command = [node, str(entry)]
    # The server loads .env from its working folder, so it must not start in the project folder.
    if os.name != 'nt':
        os.chdir(home)
        os.execve(node, command, env)  # replaces this process; does not return
    return subprocess.run(command, env=env, cwd=home).returncode


if __name__ == '__main__':
    sys.exit(main())
