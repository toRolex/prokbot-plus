"""Test the seven policy-checked release ZIPs on Ubuntu. Keep originals in temporary storage."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

PACKAGES = ('host', 'windows', 'mac', 'linux', 'ios', 'android', 'web')


def test_package(root, name):
    print(f'Testing {name}', flush=True)
    if name == 'ios':
        subprocess.run([sys.executable, '-B', '-m', 'unittest', 'discover', '-s', 'ios/tools/hbc98/tests'],
                       cwd=root, check=True)
        for suite in ('release', 'signing', 'pairing-credentials', 'app-intents-source', 'pages-rpc'):
            subprocess.run([sys.executable, '-B', f'ios/tests/ios-{suite}.test.py'], cwd=root, check=True)
        return
    env = os.environ.copy()
    if name == 'host':
        subprocess.run(['npm', 'ci', '--prefix', 'host/server', '--omit=dev', '--ignore-scripts'],
                       cwd=root, check=True)
        env['NODE_OPTIONS'] = '--experimental-sqlite'
    subprocess.run(['node', '--test', f'{name}/tests/*.test.mjs'], cwd=root, check=True, env=env)


def sources(work):
    renderer = json.loads((work / 'android/android/patchers/supported.json').read_text())
    versions = {entry['desktopVersion'] for entry in [renderer, *renderer['fallback']]}
    for platform in ('windows', 'linux'):
        desktop = work / platform / platform / 'patchers/desktop'
        files = [desktop / 'supported.json', *sorted(desktop.glob('*/supported.json'))]
        for file in files:
            pin = json.loads(file.read_text())
            targets = [platform]
            if platform == 'windows' and pin['version'] in versions:
                targets.extend(['android', 'web'])
                versions.remove(pin['version'])
            yield pin, targets
    if versions:
        raise ValueError(f'Missing Windows installers for {versions}')


def verify(work, pin, targets):
    archive = pin['archive']
    url = archive['url']
    if not url.startswith('https://downloads.cursor.com/'):
        raise ValueError('Unexpected installer URL')
    with tempfile.TemporaryDirectory(dir=work) as directory:
        source = Path(directory) / url.rsplit('/', 1)[1]
        subprocess.run(['curl', '--proto', '=https', '--fail', '--silent', '--show-error', '--location',
                        '--retry', '3', '--max-time', '900', '--output', source, url], check=True)
        with source.open('rb') as stream:
            if source.stat().st_size != archive['bytes'] or hashlib.file_digest(stream, 'sha256').hexdigest() != archive['sha256']:
                raise ValueError(f'Wrong original for {url}')
        for name in targets:
            desktop = name in ('windows', 'linux')
            script = 'desktop/patch.mjs' if desktop else 'patch.mjs'
            print(f"Checking {name} {pin['version']} {pin['architecture']}", flush=True)
            output = subprocess.check_output(['node', f'{name}/patchers/{script}', '--source', source,
                                              '--verify-only'], cwd=work / name)
            report = json.loads(output)
            expected = {'verified': True, 'asarSha256': pin['asarSha256']}
            if desktop:
                expected.update(version=pin['version'], architecture=pin['architecture'], recipesVerified=True)
            else:
                expected.update(rendererVersion=pin['version'])
            if any(report.get(key) != value for key, value in expected.items()):
                raise ValueError(f'Unexpected {name} verification result: {report}')


def main(packages):
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in PACKAGES:
            subprocess.run(['unzip', '-q', packages / f'prokbot-plus-{name}.zip', '-d', work / name], check=True)
            test_package(work / name, name)
        with ThreadPoolExecutor(max_workers=3) as pool:
            checks = [pool.submit(verify, work, pin, targets) for pin, targets in sources(work)]
            for check in checks:
                check.result()


if __name__ == '__main__':
    main(Path(sys.argv[1]))
