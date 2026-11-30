"""Check repository documentation links offline; does not fetch external URLs."""
import argparse
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = ('README.md', 'docs/README.md', 'docs/ARCHITECTURE.md', 'docs/DECISIONS.md',
            'docs/CONTRACTS.md', 'docs/REQUIREMENTS.md', 'docs/OPERATIONS.md',
            'docs/TESTING.md', 'docs/SOURCES.md', 'docs/CONTRIBUTING.md', 'docs/evidence/README.md')
LINK = re.compile(r'!?\[[^\]\n]*\]\((<[^>]+>|[^\s)]+)(?:\s+"[^"\n]*")?\)')


def check(root=ROOT, *, require_pages=True):
    root = Path(root).resolve()
    errors = []
    if require_pages:
        errors.extend(f'Missing page: {name}' for name in REQUIRED if not (root / name).is_file())
    pages = [root / 'README.md', *sorted((root / 'docs').rglob('*.md'))]
    for page in pages:
        if not page.is_file():
            continue
        # Ignore fenced examples, which can deliberately demonstrate invalid syntax.
        in_fence = False
        for number, line in enumerate(page.read_text(encoding='utf-8').splitlines(), 1):
            if line.lstrip().startswith(('```', '~~~')):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            for match in LINK.finditer(line):
                url = urlsplit(match.group(1).strip('<>'))
                if url.scheme or url.netloc or not url.path:
                    continue
                path = (page.parent / unquote(url.path)).resolve()
                location = f'{page.relative_to(root)}:{number}'
                if not path.is_relative_to(root):
                    errors.append(f'{location}: link escapes repository: {url.path}')
                elif not path.exists():
                    errors.append(f'{location}: missing target: {url.path}')
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    args = parser.parse_args()
    errors = check(args.root)
    for error in errors:
        print(error)
    print(f'Documentation check: {len(errors)} error(s). External URLs and anchors are not checked.')
    return bool(errors)


if __name__ == '__main__':
    raise SystemExit(main())
