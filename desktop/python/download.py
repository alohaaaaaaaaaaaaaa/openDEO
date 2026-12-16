import concurrent.futures
import hashlib
import json
import pathlib
import subprocess

dst = pathlib.Path("downloads")
dst.mkdir(exist_ok=True)


def fetch(entry):
    n, rec = entry
    dest = dst / n
    if not dest.exists():
        subprocess.run(
            ["curl", "-fLsS", "--retry", "3", "--max-time", "300", "-o", str(dest), rec["url"]], check=True
        )
    digest = hashlib.sha256(dest.read_bytes()).hexdigest()
    if digest != rec["sha256"]:
        raise ValueError(n + " failed SHA-256")
    print("OK", n, flush=True)


with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
    list(pool.map(fetch, json.loads(pathlib.Path("sources.lock.json").read_bytes()).items()))
