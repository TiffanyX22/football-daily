"""Publish an Actions commit while preserving independent changes on main."""
import re
import subprocess


def push():
    for attempt in range(3):
        result = subprocess.run(['git', 'push', '--porcelain', 'origin', 'HEAD:main'],
                                capture_output=True, text=True)
        if result.returncode == 0:
            return
        output = result.stdout + result.stderr
        # GitHub can also reject simultaneous updates after negotiating the ref.
        changed_ref = re.search(r"cannot lock ref 'refs/heads/main': is at [0-9a-f]+ but expected [0-9a-f]+", output)
        rejected = 'fetch first' in output or 'non-fast-forward' in output or changed_ref
        if not rejected or attempt == 2:
            raise RuntimeError(output.strip())
        subprocess.run(['git', 'fetch', 'origin', 'main'], check=True)
        subprocess.run(['git', 'rebase', '--autostash', 'FETCH_HEAD'], check=True)


if __name__ == '__main__':
    push()
