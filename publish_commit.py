"""Publish an Actions commit while preserving independent changes on main."""
import subprocess


def push():
    for attempt in range(3):
        result = subprocess.run(['git', 'push', '--porcelain', 'origin', 'HEAD:main'],
                                capture_output=True, text=True)
        if result.returncode == 0:
            return
        rejected = 'fetch first' in result.stdout or 'non-fast-forward' in result.stdout
        if not rejected or attempt == 2:
            raise RuntimeError((result.stdout + result.stderr).strip())
        subprocess.run(['git', 'fetch', 'origin', 'main'], check=True)
        subprocess.run(['git', 'rebase', '--autostash', 'FETCH_HEAD'], check=True)


if __name__ == '__main__':
    push()
