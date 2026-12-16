"""Tell which floating image tags a release may move, as GitHub Actions outputs.

``latest`` belongs to the newest release and ``X`` to the newest release of
major X. A patch release of an older line, or a re-run of an old release, must
leave them where they are. Release candidates and branches never move them.

The versions are the git tags, so the checkout needs all of them
(``fetch-depth: 0``).

Usage: floating-tags.py <ref name>
"""
import re
import subprocess
import sys


def floating_tags(ref: str, tags: list[str]) -> dict[str, bool]:
    def version(tag: str) -> tuple[int, ...] | None:
        match = re.fullmatch(r'v(\d+)\.(\d+)\.(\d+)', tag)
        return tuple(map(int, match.groups())) if match else None

    this = version(ref)
    if this is None:
        return {'LATEST': False, 'MAJOR': False}
    releases = [v for v in map(version, tags) if v]
    return {
        'LATEST': all(v <= this for v in releases),
        'MAJOR': all(v <= this for v in releases if v[0] == this[0]),
    }


def self_check() -> None:
    tags = ['v4.9.0', 'v4.10.0', 'v5.0.1', 'v5.1.0', 'v5.2.0-rc.1', 'other']
    for ref, latest, major in [
        ('v5.1.0', True, True),  # the candidate of 5.2.0 does not count
        ('v5.0.1', False, False),
        ('v4.10.0', False, True),  # compared as numbers: 4.10 is after 4.9
        ('v4.9.0', False, False),
        ('v5.2.0-rc.1', False, False),
        ('main', False, False),
    ]:
        assert floating_tags(ref, tags) == {'LATEST': latest, 'MAJOR': major}, ref


if __name__ == '__main__':
    if len(sys.argv) != 2:
        print('Usage: floating-tags.py <ref name>', file=sys.stderr)
        sys.exit(1)
    self_check()
    git_tags = subprocess.run(
        ['git', 'tag', '--list'], capture_output=True, text=True, check=True,
    ).stdout.split()
    for name, value in floating_tags(sys.argv[1], git_tags).items():
        print(f'{name}={str(value).lower()}')
