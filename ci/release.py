from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, unquote
from urllib.request import urlopen

REPO = 'toRolex/prokbot-plus'
CORE = r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}'
NIGHTLY = re.compile(rf'(?:nightly-)?v({CORE})-nightly\.([0-9]{{8}})\.([0-9]+)')
ASSETS = {'SHA256SUMS.txt', *(f'prokbot-plus-{p}.zip' for p in
          ('host', 'windows', 'mac', 'linux', 'android', 'web', 'ios'))}


@dataclass(frozen=True)
class Plan:
    channel: str
    tag: str
    sha: str


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def api(path, *args):
    return json.loads(run('gh', 'api', f'repos/{REPO}/{path}', *args))


def releases():
    pages = api('releases?per_page=100', '--paginate', '--slurp')
    return {r['tag_name']: r for page in pages for r in page}


def nightly_key(tag):
    match = NIGHTLY.fullmatch(tag)
    if not match:
        raise ValueError(f'Invalid Nightly tag {tag}')
    return (*version('v' + match[1]), int(match[2]), int(match[3]))


def published_nightlies(history):
    return {tag: nightly_key(tag) for tag, r in history.items()
            if NIGHTLY.fullmatch(tag) and not r['draft'] and r['published_at']}


def latest_nightly(history):
    keys = published_nightlies(history)
    return max(keys, key=keys.get, default=None)


def scheduled_due(history, sha, now):
    keys = published_nightlies(history)
    if not keys:
        return True
    if any(now - datetime.fromisoformat(history[tag]['published_at']) < timedelta(hours=6) for tag in keys):
        print('A Nightly was published less than six hours ago.')
        return False
    previous = tag_sha(max(keys, key=keys.get))
    if previous == sha or run('git', 'merge-base', previous, sha) != previous:
        print('Candidate is not ahead of the highest published Nightly.')
        return False
    return True


def check_nightly_order(history, tag):
    candidate = nightly_key(tag)
    for published, key in published_nightlies(history).items():
        if candidate < key or candidate[-1] < key[-1]:
            raise ValueError(f'Cannot publish {tag} after {published}')


def version(tag):
    if not re.fullmatch('v' + CORE, tag):
        raise ValueError(f'Invalid stable tag {tag!r}')
    return tuple(map(int, tag[1:].split('.')))


def latest_stable(history):
    return max((version(t) for t, r in history.items()
                if not r.get('draft') and not r['prerelease'] and re.fullmatch('v' + CORE, t)), default=None)


def tag_sha(tag):
    return run('git', 'rev-parse', '--verify', f'refs/tags/{tag}^{{commit}}')


def select(history, event, ref, sha, channel, override, date, number):
    stable = latest_stable(history)
    if event == 'push':
        if not ref.startswith('refs/tags/'):
            raise ValueError('Expected a stable tag')
        channel, tag = 'stable', ref.removeprefix('refs/tags/')
    else:
        if event not in ('schedule', 'workflow_dispatch') or not ref.startswith('refs/heads/'):
            raise ValueError('Expected a branch')
        if channel != 'preview' and ref != 'refs/heads/main':
            raise ValueError('Only Preview can build a feature branch')
        if channel == 'stable':
            nightly = latest_nightly(history)
            if not nightly:
                raise ValueError('Publish a nightly first')
            sha = tag_sha(nightly)
            tag = 'v' + (override.removeprefix('v') or NIGHTLY.fullmatch(nightly)[1])
        elif channel in ('nightly', 'preview') and not override:
            if event == 'schedule' and not scheduled_due(history, sha, datetime.now(timezone.utc)):
                return None
            base = '0.1.0' if not stable else f'{stable[0]}.{stable[1]}.{stable[2]+1}'
            tag = f'v{base}-{channel}.{date}.{number}'
        else:
            raise ValueError('Unsupported channel or version override')
    if channel == 'stable':
        target = version(tag)
        if stable and target <= stable:
            raise ValueError('Stable version must advance')
    return Plan(channel, tag, sha)


def plan():
    env = os.environ
    event = env['GITHUB_EVENT_NAME']
    started = api(f"actions/runs/{env['GITHUB_RUN_ID']}")['run_started_at']
    history = releases()
    item = select(history, event, env['GITHUB_REF'], env['GITHUB_SHA'],
                  'nightly' if event == 'schedule' else env['CHANNEL'], env['VERSION'],
                  started[:10].replace('-', ''), env['GITHUB_RUN_NUMBER'])
    if not item:
        return
    if item.channel == 'stable' and event == 'workflow_dispatch':
        source = history[latest_nightly(history)]
        if source['target_commitish'] != item.sha:
            raise ValueError('Nightly tag moved since publication')
        manifest = next(asset for asset in source['assets'] if asset['name'] == 'SHA256SUMS.txt')
        if not re.fullmatch(r'sha256:[0-9a-f]{64}', manifest['digest']):
            raise ValueError('Missing nightly manifest digest')
        with open(env['GITHUB_OUTPUT'], 'a') as out:
            print('manifest=' + manifest['digest'][7:], file=out)
    branch = env['GITHUB_REF'].removeprefix('refs/heads/') if item.channel == 'preview' else 'main'
    run('git', 'merge-base', '--is-ancestor', item.sha, f'refs/remotes/origin/{branch}')
    query = urlencode(dict(branch=branch, event='push', head_sha=item.sha))
    runs = api(f'actions/workflows/ci.yml/runs?{query}')
    if event == 'schedule' and runs['workflow_runs'] and not runs['workflow_runs'][0]['conclusion']:
        print('Main CI is running. The next schedule will retry.')
        return
    if not runs['workflow_runs'] or runs['workflow_runs'][0]['conclusion'] != 'success':
        raise ValueError(f'{branch} CI has not passed for {item.sha}')
    with open(env['GITHUB_OUTPUT'], 'a') as out:
        print(f'channel={item.channel}\ntag={item.tag}\nsha={item.sha}', file=out)
    print(item)


def publish(item, directory):
    if {p.name for p in directory.iterdir()} != ASSETS:
        raise ValueError('Expected exactly seven tool packages and SHA256SUMS.txt')
    if item.sha != run('git', 'rev-parse', 'HEAD'):
        raise ValueError('Release checkout changed')
    tag = item.tag
    history = releases()
    if item.channel == 'nightly':
        check_nightly_order(history, tag)
    draft = history.get(tag)
    if draft and not draft['draft']:
        if tag_sha(tag) != item.sha:
            raise ValueError('Published tag has a different commit')
        return
    if run('git', 'tag', '--list', tag) and tag_sha(tag) != item.sha:
        raise ValueError('Tag already points elsewhere')
    stable_version = latest_stable(history)
    if item.channel == 'stable' and stable_version and version(tag) <= stable_version:
        raise ValueError('Stable version changed since planning')
    if draft:
        if draft['target_commitish'] != item.sha or any(a['name'] not in ASSETS for a in draft['assets']):
            raise ValueError('Unexpected draft contents or commit')
    else:
        notes = api('releases/generate-notes', '-f', f'tag_name={tag}', '-f', f'target_commitish={item.sha}')
        body = (f'工具包 / Tool packages · {item.sha}\n\n'
                '请使用 SHA256SUMS.txt 校验下载文件。Verify downloads with SHA256SUMS.txt.\n\n'
                + notes['body'])
        draft = api('releases', '-f', f'tag_name={tag}', '-f', f'target_commitish={item.sha}',
                    '-f', f'name=ProkBot Plus {tag}', '-f', f'body={body}',
                    '-F', 'draft=true', '-F', f'prerelease={str(item.channel != "stable").lower()}')
    run('gh', 'release', 'upload', tag, '--repo', REPO, '--clobber',
        *(str(directory / name) for name in sorted(ASSETS)))
    path = f"releases/{draft['id']}"
    uploaded = {a['name']: a['digest'] for a in api(path)['assets']}
    if uploaded.keys() != ASSETS:
        raise ValueError('Unexpected remote assets')
    for name in ASSETS:
        with (directory / name).open('rb') as file:
            if uploaded.get(name) != 'sha256:' + hashlib.file_digest(file, 'sha256').hexdigest():
                raise ValueError(f'Upload digest mismatch for {name}')
    if item.channel != 'preview':
        stable = item.channel == 'stable'
        api(path, '-X', 'PATCH', '-F', 'draft=false', '-F', f'prerelease={str(not stable).lower()}',
            '-f', f'make_latest={str(stable).lower()}')


def read_pointer(expected=None):
    url = f'https://github.com/{REPO}/releases/download/update-feed/nightly.json'
    for attempt in range(3):
        try:
            try:
                with urlopen(url, timeout=30) as response:
                    pointer = json.load(response)
                    tag = pointer.get('tag_name') if isinstance(pointer, dict) else None
            except HTTPError as error:
                if error.code != 404:
                    raise
                tag = None
            except ValueError:
                tag = None
            if expected and tag != expected:
                raise ValueError(f'Expected {expected} in public nightly.json, got {tag}')
            return tag
        except (OSError, ValueError):
            if attempt == 2:
                raise
            time.sleep(10)


def check_atom(expected):
    try:
        with urlopen(f'https://github.com/{REPO}/releases.atom', timeout=30) as response:
            links = re.findall(r'href="[^"]*/releases/tag/([^"]+)"', response.read().decode())
    except (OSError, UnicodeError):
        print('::warning::Could not read releases.atom')
        return
    first = next((unquote(t) for t in links if NIGHTLY.fullmatch(unquote(t))), None)
    if first != expected:
        print(f'::warning::First Nightly in releases.atom differs from {expected}')


def feed():
    history = releases()
    tag = latest_nightly(history)
    current = history.get('update-feed')
    if not tag:
        if current:
            raise ValueError('Nightly feed exists without a published nightly')
        return
    check_atom(tag)
    if read_pointer() == tag:
        return
    release = api(f'releases/tags/{tag}')
    pointer = {key: release[key] for key in ('tag_name', 'name', 'body')}
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / 'nightly.json'
        path.write_text(json.dumps(pointer, ensure_ascii=False) + '\n')
        if not current:
            current = api('releases', '-f', 'tag_name=update-feed', '-f', 'name=Update feed',
                          '-F', 'prerelease=true', '-F', 'draft=true')
        run('gh', 'release', 'upload', 'update-feed', '--repo', REPO, '--clobber', str(path))
        if current['draft']:
            api(f"releases/{current['id']}", '-X', 'PATCH', '-F', 'draft=false',
                '-F', 'prerelease=true', '-f', 'make_latest=false')
        read_pointer(tag)


if __name__ == '__main__':
    if os.environ['GITHUB_REPOSITORY'] != REPO:
        raise SystemExit('Wrong repository')
    if sys.argv[1] == 'plan':
        plan()
    elif sys.argv[1] == 'publish':
        publish(Plan(os.environ['CHANNEL'], os.environ['TAG'], os.environ['SHA']), Path(sys.argv[2]))
    elif sys.argv[1] == 'feed':
        feed()
    else:
        raise SystemExit('Expected plan, publish or feed')
