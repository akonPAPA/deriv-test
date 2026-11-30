"""Record actual offline validation, versions and input hashes without collecting secrets."""
import argparse
from datetime import datetime, timezone
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_hashes():
    names = {'main.py', 'validate.py', 'requirements.txt', 'requirements.in', 'Dockerfile',
             'compose.yaml', 'pytest.ini', '.dockerignore', 'tickets.json', 'kb_articles.json',
             'results.json', 'debug_report.json', '.env.example'}
    for folder in ('ticket_service', 'tests', 'tools', 'templates', 'static', 'infra'):
        for path in (ROOT / folder).rglob('*'):
            if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc':
                names.add(path.relative_to(ROOT).as_posix())
    return {name: sha256(ROOT / name) for name in sorted(names) if (ROOT / name).is_file()}


def record(output):
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    junit = output / 'pytest.xml'
    junit.unlink(missing_ok=True)  # Never mistake an earlier report for this invocation.
    report = {'started_utc': datetime.now(timezone.utc).isoformat(),
              'python': platform.python_version(), 'platform': platform.platform(),
              'model_provider_called': False, 'generation_mode': 'offline',
              'scope': 'Offline CLI, artifact validator and regression suite; no live IdP/browser/model checks.',
              'source_sha256': source_hashes(),
              'dependencies': {d.metadata['Name']: d.version for d in sorted(metadata.distributions(), key=lambda d: d.metadata['Name'].lower())},
              'commands': []}
    env = {**os.environ, 'SUPPORT_LLM_MODEL': '', 'PYTEST_ADDOPTS': '--junitxml=' + str(junit)}
    started = time.monotonic()
    chunks = []
    with tempfile.TemporaryDirectory(prefix='support-validation-') as temporary:
        temp = Path(temporary)
        commands = [[sys.executable, 'tools/check_docs.py'],
                    [sys.executable, 'main.py', '--mode', 'offline', '--output-dir', str(temp / 'results'), '--cache', str(temp / 'cache.sqlite3')],
                    [sys.executable, 'validate.py']]
        for command in commands:
            completed = subprocess.run(command, cwd=ROOT, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            chunks.append('$ ' + ' '.join(command) + '\n' + completed.stdout)
            report['commands'].append({'argv': command, 'exit_code': completed.returncode})
            if completed.returncode:
                break
        artifact_dir = temp / 'results'
        if (artifact_dir / 'results.json').exists():
            report['generated_artifact_sha256'] = {p.name: sha256(p) for p in sorted(artifact_dir.glob('*.json'))}
            report['sample_outcomes'] = [{k: row[k] for k in ('ticket_id', 'intent', 'retrieved_articles', 'grounded', 'confidence', 'needs_human_escalation', 'safety_flags')}
                                         for row in json.loads((artifact_dir / 'results.json').read_text())]
    report['duration_seconds'] = round(time.monotonic() - started, 3)
    report['passed'] = len(report['commands']) == 3 and all(c['exit_code'] == 0 for c in report['commands'])
    if junit.is_file():
        suites = ET.parse(junit).getroot().findall('testsuite')
        report['pytest'] = {key: sum(int(s.get(key, '0')) for s in suites) for key in ('tests', 'failures', 'errors', 'skipped')}
        report['test_cases'] = [case.get('classname') + '.' + case.get('name') for s in suites for case in s.findall('testcase')]
    log = '\n'.join(chunks)
    (output / 'run.log').write_text(log, encoding='utf-8')
    report['warning_lines'] = [line.strip() for line in log.splitlines() if 'Warning' in line or 'warning' in line]
    (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'passed': report['passed'], 'pytest': report.get('pytest'), 'report': str(output / 'report.json')}, ensure_ascii=False))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'docs/evidence/native')
    raise SystemExit(record(parser.parse_args().output_dir))
