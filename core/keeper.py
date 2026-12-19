#!/usr/bin/env python3
"""Model Keeper Core: one independent, bounded Linux catalog maintenance pass."""
import argparse
import concurrent.futures
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

ROOT = Path.home() / '.hermes'
STATE = Path.home() / '.local/state/hermes-model-keeper'
SOURCE = ROOT / 'hermes-agent'
CACHE = 'provider_models_cache.json'
TIMEOUT = 45
WORKERS = 3
AGE = 40 * 60
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*')
# Runs in its own Hermes interpreter before probing. Hermes model discovery reads pool
# tokens without refreshing them, so an expired Anthropic OAuth access token answers 401.
# This is the same credential-pool recovery a chat request performs after a 401.
# Exit 0 refreshed, 3 nothing to do, 1 refresh failed.
TOKEN_REFRESH = """
import sys, time
sys.path.insert(0, sys.argv[1])
import hermes_bootstrap  # noqa: F401
from agent.anthropic_credentials import (
    _is_oauth_token, refresh_anthropic_token_for_failed_key, resolve_anthropic_token)
from agent.credential_pool import load_pool
token = resolve_anthropic_token() or ''
if not token or not _is_oauth_token(token):
    sys.exit(3)
entries, _ = load_pool('anthropic')._available_entries(clear_expired=False, refresh=False)
expires = [e.expires_at_ms for e in entries
           if isinstance(getattr(e, 'expires_at_ms', None), (int, float))]
if not expires or min(expires) / 1000 - time.time() > 300:
    sys.exit(3)
sys.exit(0 if refresh_anthropic_token_for_failed_key(token) else 1)
"""


def homes(root):
    profiles = root / 'profiles'
    children = [] if profiles.is_symlink() else sorted(profiles.glob('*'))
    for home in [root, *children]:
        name = 'default' if home == root else home.name
        if home != root and (name == 'default' or not NAME.fullmatch(name)):
            continue
        cfg = home / 'config.yaml'
        if not home.is_symlink() and not cfg.is_symlink() and cfg.is_file():
            yield name, home


def read_cache(path):
    if path.is_symlink():
        raise ValueError('linked cache')
    try:
        data = json.loads(path.read_bytes())
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError('invalid cache')
    return data


def atomic(path, data):
    fd, filename = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name + '-')
    tmp = Path(filename)
    try:
        with os.fdopen(fd, 'w') as out:
            json.dump(data, out, allow_nan=False, indent=2)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    if read_cache(path) != data:
        raise OSError('write verification failed')


def valid(ids):
    return isinstance(ids, list) and bool(ids) and all(
        isinstance(i, str) and i.strip() and i.isprintable() for i in ids)


def fresh(row, fp, age):
    return (isinstance(row, dict) and not row.get('fallback') and row.get('fp') == fp
            and valid(row.get('models')) and type(row.get('at')) in (int, float)
            and 0 <= time.time() - row['at'] < age)


def recover_anthropic_token(python, env):
    """Best-effort OAuth refresh when the root Anthropic access token is about to expire.

    Runs outside the worker's write guard in a bounded subprocess. Never raises.
    """
    try:
        proc = subprocess.run([python, '-I', '-B', '-c', TOKEN_REFRESH, str(SOURCE)], env=env,
                              cwd=str(SOURCE), stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=TIMEOUT, check=False)
        return proc.returncode == 0
    except Exception:
        return False


def renew(path, slug, models, lock, force=False):
    fp = models._credential_fingerprint(slug)
    if not fp:
        return 'no-identity'
    old = read_cache(path).get(slug)
    if not force and fresh(old, fp, min(AGE, models._PROVIDER_MODELS_CACHE_TTL * .7)):
        return 'fresh'
    # The uncached API returns a tagged list on discovery failure. The cached
    # force API can commit that placeholder before a caller gets to inspect it.
    live = models.provider_model_ids(slug, force_refresh=True)
    if isinstance(live, models.CuratedFallbackModels) or not valid(live):
        return 'unavailable'
    if path.with_name(path.name + '.lock').is_symlink():
        raise ValueError('linked lock')
    with lock(path):
        current = read_cache(path)
        if current.get(slug) != old or models._credential_fingerprint(slug) != fp:
            return 'changed'
        current[slug] = {'fp': fp, 'models': list(live), 'at': time.time()}
        atomic(path, current)
    return 'renewed'


def protect_profile(home):
    # Defense in depth against incidental Python writes by Hermes helpers. Not
    # a sandbox: use only with a trusted local installation and trusted profiles.
    def check(file):
        if not isinstance(file, (bytes, str)):
            return
        p = Path(os.fsdecode(file)).resolve()
        if not p.is_relative_to(ROOT.resolve()):
            if p.is_relative_to(Path.home()) and not p.is_relative_to(home / 'cache/scratch'):
                raise PermissionError('external home write rejected')
            return
        if p.is_relative_to(ROOT / 'runtime/provider-plugins') or p.is_relative_to(home / 'cache/scratch'):
            return
        if p.name.endswith('.lock') or p.name.endswith('.lockfile'):
            return
        if p.parent == home and (p.name in (CACHE, 'models_dev_cache.json') or
                                 p.name.startswith(('.' + CACHE + '-', '.models_dev_cache.'))):
            return
        if p.parent == home / 'cache' and p.name.lstrip('.').startswith(
                ('model_catalog.', 'nous_recommended_cache.', 'openrouter_curated_catalog.')):
            return
        raise PermissionError('non-catalog write rejected')

    def guard(event, args):
        if event == 'open' and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
            check(args[0])
        elif event in ('os.remove', 'os.truncate', 'os.chmod', 'os.rename'):
            check(args[0])
            if event == 'os.rename':
                check(args[1])
    sys.addaudithook(guard)


def worker(force):
    home = Path(os.environ['HERMES_HOME'])
    if home not in dict(homes(ROOT)).values():
        raise ValueError('unexpected home')
    sys.path.insert(0, str(SOURCE))
    import hermes_bootstrap  # noqa: F401
    protect_profile(home)
    from hermes_constants import get_hermes_home
    from hermes_cli.env_loader import load_hermes_dotenv
    if get_hermes_home() != home:
        raise ValueError('wrong home')
    load_hermes_dotenv(hermes_home=home, load_external_secrets=False)
    from agent.models_dev import fetch_models_dev
    from hermes_cli import models, model_switch_providers as providers
    from hermes_cli.config import is_provider_enabled
    from hermes_cli.inventory import load_picker_context
    from hermes_cli.models_cache_lock import provider_models_cache_lock
    path = home / CACHE
    if models._provider_models_cache_path() != path:
        raise ValueError('wrong cache')
    read_cache(path)
    ctx = load_picker_context()
    excluded = {str(s).strip().lower() for s in ctx.excluded_providers or []}
    excluded.update(k.lower() for k, v in ctx.user_providers.items()
                    if isinstance(v, dict) and not is_provider_enabled(v))
    # Hermes's prefetch inventory does not start the picker's asynchronous
    # revalidation threads. No patching, credential parsing or cross-profile reuse.
    slugs = set(providers._collect_authed_provider_slugs(fetch_models_dev(), {}, list(excluded)))
    if 'nous' not in excluded and (providers._auth_store_has_provider('nous') or
                                   providers._pool_usable('nous')):
        slugs.add('nous')
    results = {}
    for slug in sorted(slugs - excluded, key=lambda s: (s != 'openai-codex', s)):
        if not NAME.fullmatch(slug) or slug in ('custom', 'ollama', 'lmstudio'):
            continue
        try:
            if slug in ('nous', 'openrouter'):
                from hermes_cli.model_catalog import get_catalog
                # These pickers use separate curated manifests, not CACHE.
                manifest = get_catalog(force_refresh=force)
                if slug == 'openrouter':
                    available = models.fetch_openrouter_models(force_refresh=force)
                else:
                    available = manifest.get('providers', {}).get('nous')
                    if available:
                        models.fetch_nous_recommended_models(models._resolve_nous_portal_url(),
                                                            force_refresh=force)
                results[slug] = 'manifest' if available else 'unavailable'
            else:
                results[slug] = renew(path, slug, models, provider_models_cache_lock, force)
        except Exception as exc:
            results[slug] = type(exc).__name__
    return results


def unit_state(unit):
    try:
        proc = subprocess.run(['systemctl', '--user', 'show', '-p', 'ActiveState',
                               '-p', 'UnitFileState', '-p', 'NextElapseUSecRealtime', unit],
                              capture_output=True, timeout=5, text=True, env={**os.environ, 'LC_ALL': 'C'})
    except FileNotFoundError:
        proc = None
    if proc is None or proc.returncode:
        if (Path.home() / '.config/systemd/user' / unit).exists():
            raise RuntimeError('cannot confirm scheduler state')
        return {}
    return dict(line.split('=', 1) for line in proc.stdout.splitlines() if '=' in line)


def available(trial, scheduled, count):
    old = unit_state('hermes-catalog.timer')
    service = unit_state('hermes-catalog.service')
    if service.get('ActiveState', 'inactive') not in ('inactive', 'failed'):
        return False
    if not (scheduled and os.getenv('MODEL_KEEPER_SYSTEMD') == '1') and unit_state(
            'hermes-model-keeper.timer').get('ActiveState') == 'active':
        return False
    if old.get('ActiveState', 'inactive') in ('inactive', 'failed') and not old.get(
            'UnitFileState', '').startswith('enabled'):
        return True
    if not trial or scheduled or old.get('ActiveState') != 'active':
        return False
    # Explicit migration trial only, well between legacy runs. Never stop it here.
    stamp = old.get('NextElapseUSecRealtime', '')
    if not stamp:
        return False
    deadline = subprocess.check_output(['date', '-d', stamp, '+%s'], timeout=5,
                                       env={**os.environ, 'LC_ALL': 'C'})
    return float(deadline) - time.time() > TIMEOUT * ((count + WORKERS - 1) // WORKERS) + 60


def run(args):
    selected = dict(homes(ROOT))
    if args.profile:
        selected = {name: selected[name] for name in args.profile}
    if not selected or (SOURCE / '.git/hermes-update-pull').exists():
        raise RuntimeError('no profiles or update in progress')
    if not available(args.trial, args.scheduled, len(selected)):
        print('Scheduler conflict or insufficient time for migration trial.', file=sys.stderr)
        return 75
    STATE.mkdir(parents=True, mode=0o700, exist_ok=True)
    status = STATE / ('selection.json' if args.profile else 'status.json')
    if args.scheduled and status.exists() and 0 <= time.time() - status.stat().st_mtime < 600:
        print('Recent full pass; skipping duplicate trigger.')
        return 0
    env = {'HOME': str(Path.home()), 'PATH': str(Path.home() / '.local/bin') + ':/usr/local/bin:/usr/bin:/bin',
           'LANG': 'C.UTF-8', 'HERMES_HOME': str(ROOT)}
    if os.getenv('TMPDIR'):
        env['TMPDIR'] = os.environ['TMPDIR']
    python = json.loads(subprocess.check_output(['hermes', '--print-runtime-command'],
                                                 env=env, timeout=20))[0]
    # A freshly expired Anthropic OAuth token would otherwise 401 in every worker at once.
    recover_anthropic_token(python, env)
    cmd = [python, '-I', '-B', str(Path(__file__).resolve()), '--worker']
    if args.force:
        cmd.append('--force')

    def check(item):
        name, home = item
        try:
            proc = subprocess.run(cmd, env={**env, 'HERMES_HOME': str(home)}, cwd=SOURCE,
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=TIMEOUT, check=True)
            result = json.loads(proc.stdout.splitlines()[-1])
            if not isinstance(result, dict):
                raise ValueError('invalid result')
        except Exception as exc:
            result = {'_worker': type(exc).__name__}
        return name, result

    started = time.time()
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        reports = dict(pool.map(check, selected.items()))
    # Failed rows keep their original timestamps: eligible again on the next tick.
    errors = sum(s not in ('renewed', 'fresh', 'manifest') for r in reports.values() for s in r.values())
    renewed = sum(s == 'renewed' for r in reports.values() for s in r.values())
    atomic(status, {'started': started, 'finished': time.time(), 'profiles': reports,
                    'renewed': renewed, 'errors': errors})
    print(f'profiles={len(reports)} renewed={renewed} errors={errors}')
    return int(bool(errors))


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', action='append', help='local profile (repeatable); default: all')
    parser.add_argument('--force', action='store_true', help='probe even fresh rows; never clear')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--trial', action='store_true', help='manual pass between legacy timer runs')
    mode.add_argument('--scheduled', action='store_true', help='timer invocation with duplicate suppression')
    mode.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        try:
            data = worker(args.force)
        except Exception as exc:
            data = {'_worker': type(exc).__name__}
        print(json.dumps(data))
        return 0
    if args.scheduled and (args.profile or args.force):
        parser.error('scheduled pass must use all profiles and normal freshness checks')
    with os.fdopen(os.open(ROOT / '.model-keeper.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), 'r+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('Another pass owns the lock.', file=sys.stderr)
            return 75
        return run(args)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:
        print('Core stopped:', type(exc).__name__, file=sys.stderr)
        sys.exit(2)
