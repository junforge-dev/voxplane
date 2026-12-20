"""Optional repository metadata. A source archive has no verified revision."""
import hashlib
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[2]


def _git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True, stderr=subprocess.DEVNULL)


def revision():
    # An extracted source archive can itself be inside an unrelated checkout.
    if not (ROOT / ".git").exists():
        return None
    try:
        return _git("rev-parse", "--verify", "HEAD").strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def working_tree_hashes(commit):
    if not commit:
        return None
    try:
        changed = _git("diff", "--name-only", "-z", commit, "--", "src", "tests")
        untracked = _git("ls-files", "-zo", "--exclude-standard", "--", "src", "tests")
        return {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest()
                for p in sorted(set((changed + untracked).split("\0"))) if p and (ROOT / p).is_file()}
    except (OSError, subprocess.CalledProcessError):
        return None
