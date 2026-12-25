#!/usr/bin/env python3
"""Targeted public-repo hygiene checks, not a substitute for full security review."""
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
SENSITIVE_SUFFIXES = {'.pdf', '.docx', '.xlsx', '.p12', '.pfx', '.pem', '.key'}
PATTERNS = {
    'private_key': re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----'),
    'github_token': re.compile(rb'gh[pousr]_[A-Za-z0-9]{36,255}'),
    'openai_key': re.compile(rb'sk-(?:proj-)?[A-Za-z0-9_-]{40,}'),
}


def check_symlink(path: Path, rel: str, root: Path) -> str | None:
    try:
        target = path.readlink()
    except OSError:
        return f'{rel}: unreadable symlink'
    if target.is_absolute() or target.as_posix().startswith('/'):
        return f'{rel}: symlink target must not be an absolute path'
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError):
        return f'{rel}: broken or unresolvable symlink'
    if not resolved.is_relative_to(root):
        return f'{rel}: symlink resolves outside repository root'
    return None


def main() -> None:
    raw = subprocess.check_output(
        ['git', '-C', str(ROOT), 'ls-files', '--cached', '--others', '--exclude-standard', '-z']
    )
    paths = [ROOT / p.decode() for p in raw.split(b'\0') if p]
    errors: list[str] = []
    for path in paths:
        rel = path.relative_to(ROOT).as_posix()
        if path.is_symlink():
            symlink_error = check_symlink(path, rel, ROOT)
            if symlink_error is not None:
                errors.append(symlink_error)
                continue
        if not path.is_file():
            continue
        if path.suffix.lower() in SENSITIVE_SUFFIXES:
            errors.append(f'{rel}: unreviewed sensitive/binary artifact type')
        if path.name == '.env':
            errors.append(f'{rel}: runtime environment file')
        data = path.read_bytes()
        for name, pattern in PATTERNS.items():
            if pattern.search(data):
                errors.append(f'{rel}: potential {name}')
    if errors:
        raise SystemExit('\n'.join(errors))
    print(
        f'PASS targeted public-repository checks: {len(paths)} files; '
        'no claim of comprehensive secret/PII scanning'
    )


if __name__ == '__main__':
    main()
