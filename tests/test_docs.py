from tools.check_docs import ROOT, check


def test_repository_documentation_links():
    assert check(ROOT) == []


def test_checker_detects_broken_link_and_repository_escape(tmp_path):
    (tmp_path / 'README.md').write_text('[missing](missing.md)\n[escape](../secret.txt)\n')
    errors = check(tmp_path, require_pages=False)
    assert len(errors) == 2
    assert any('missing target' in error for error in errors)
    assert any('escapes repository' in error for error in errors)


def test_checker_accepts_encoded_local_paths_and_ignores_examples(tmp_path):
    (tmp_path / 'file with spaces.md').write_text('example')
    (tmp_path / 'README.md').write_text(
        '[local](file%20with%20spaces.md#heading)\n'
        '[remote](https://example.test/nonexistent)\n'
        '[anchor](#local)\n```markdown\n[example](not-a-real-file.md)\n```\n')
    assert check(tmp_path, require_pages=False) == []
