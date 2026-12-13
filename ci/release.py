from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

REPO = 'toRolex/prokbot-plus'
CORE = r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}'
NIGHTLY = re.compile(rf'v({CORE})-nightly\.([0-9]{{8}})\.([0-9]+)')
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


def latest_nightly(history):
    return max((tag for tag, r in history.items() if NIGHTLY.fullmatch(tag) and r['prerelease'] and not r.get('draft')),
               key=lambda tag: int(tag.rsplit('.', 1)[1]), default=None)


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
    nightly = latest_nightly(history)
    if event == 'push':
        if not ref.startswith('refs/tags/'):
            raise ValueError('Expected a stable tag')
        channel, tag = 'stable', ref.removeprefix('refs/tags/')
    elif ref != 'refs/heads/main' or event not in ('schedule', 'workflow_dispatch'):
        raise ValueError('Dispatch from main only')
    elif channel == 'stable':
        if not nightly:
            raise ValueError('Publish a nightly first')
        sha = tag_sha(nightly)
        tag = 'v' + (override.removeprefix('v') or NIGHTLY.fullmatch(nightly)[1])
    elif channel in ('nightly', 'preview') and not override:
        if event == 'schedule' and nightly and tag_sha(nightly) == sha:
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
    created = api(f"actions/runs/{env['GITHUB_RUN_ID']}")['created_at']
    history = releases()
    item = select(history, event, env['GITHUB_REF'], env['GITHUB_SHA'],
                  'nightly' if event == 'schedule' else env['CHANNEL'], env['VERSION'],
                  created[:10].replace('-', ''), env['GITHUB_RUN_NUMBER'])
    if not item:
        print('No changes since the last nightly.')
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
    run('git', 'merge-base', '--is-ancestor', item.sha, 'refs/remotes/origin/main')
    runs = api(f'actions/workflows/ci.yml/runs?branch=main&event=push&head_sha={item.sha}')
    if event == 'schedule' and runs['workflow_runs'] and not runs['workflow_runs'][0]['conclusion']:
        print('Main CI is running. The next schedule will retry.')
        return
    if not runs['workflow_runs'] or runs['workflow_runs'][0]['conclusion'] != 'success':
        raise ValueError(f'Main CI has not passed for {item.sha}')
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


def feed():
    history = releases()
    tag = latest_nightly(history)
    current = history.get('update-feed')
    if not tag:
        if current:
            raise ValueError('Nightly feed exists without a published nightly')
        return
    release = api(f'releases/tags/{tag}')
    pointer = {key: release[key] for key in ('tag_name', 'name', 'body')}
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / 'nightly.json'
        path.write_text(json.dumps(pointer, ensure_ascii=False) + '\n')
        if not current:
            current = api('releases', '-f', 'tag_name=update-feed', '-f', 'name=Update feed',
                          '-F', 'prerelease=true', '-F', 'draft=true')
        digest = 'sha256:' + hashlib.sha256(path.read_bytes()).hexdigest()
        if not any(a['name'] == path.name and a['digest'] == digest for a in current['assets']):
            run('gh', 'release', 'upload', 'update-feed', '--repo', REPO, '--clobber', str(path))
        if current['draft']:
            api(f"releases/{current['id']}", '-X', 'PATCH', '-F', 'draft=false',
                '-F', 'prerelease=true', '-f', 'make_latest=false')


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
