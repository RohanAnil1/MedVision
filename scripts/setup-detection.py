"""Install the optional MedVision detection pack.

Creates a separate Python environment and downloads pinned model weights, each checked
against a recorded SHA-256. This is the only step that needs the internet; detection
itself runs with networking blocked.

  python scripts/setup-detection.py              everything
  python scripts/setup-detection.py --weights    only (missing) weights
  python scripts/setup-detection.py --check      verify what is installed, download nothing
"""
import argparse
import concurrent.futures
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "backend" / "medvision" / "detect" / "weights.json"
REQUIREMENTS = ROOT / "backend" / "requirements-detect.txt"


def python_in(environment):
    return environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def find_base_python():
    """nnU-Net needs Python 3.11 or 3.12."""
    if sys.version_info[:2] in ((3, 11), (3, 12)):
        return [sys.executable]
    candidates = [["py", "-3.12"], ["py", "-3.11"]] if os.name == "nt" else [["python3.12"], ["python3.11"]]
    for command in candidates:
        try:
            if subprocess.run([*command, "-c", "pass"], capture_output=True).returncode == 0:
                return command
        except FileNotFoundError:
            pass
    raise SystemExit("The detection pack needs Python 3.11 or 3.12. Install one of them and run this again.")


def has_nvidia():
    return shutil.which("nvidia-smi") is not None and subprocess.run(["nvidia-smi", "-L"], capture_output=True).returncode == 0


def install_environment(environment, manifest, cpu):
    torch = manifest["torch"]
    if not python_in(environment).exists():
        subprocess.run([*find_base_python(), "-m", "venv", str(environment)], check=True)
    pip = [str(python_in(environment)), "-m", "pip", "install", "--disable-pip-version-check", "--progress-bar", "off"]
    packages = [f"torch=={torch['version']}", f"torchvision=={torch['torchvision']}"]
    index = [] if sys.platform == "darwin" else ["--index-url", torch["cpu_index"] if cpu or not has_nvidia() else torch["cuda_index"]]
    print("Installing PyTorch", torch["version"], "(CPU)" if cpu else "", flush=True)
    subprocess.run([*pip, *packages, *index], check=True)
    print("Installing detection libraries", flush=True)
    subprocess.run([*pip, "-r", str(REQUIREMENTS)], check=True)


def installed(item, models):
    if item["kind"] == "file":
        return (models / item["target"]).is_file()
    return (models / item["target"] / item["creates"] / ".medvision-verified").is_file()


def safe_extract(archive, destination, expected):
    with zipfile.ZipFile(archive) as bundle:
        base = destination.resolve()
        # Archives made on a Mac carry a __MACOSX folder of Finder metadata. It is never extracted.
        names = [n for n in bundle.namelist() if not n.startswith("__MACOSX/")]
        for name in names:
            target = (destination / name).resolve()
            if not target.is_relative_to(base) or Path(name).parts[0] != expected:
                raise SystemExit(f"Unexpected path in model archive: {name}")
        bundle.extractall(destination, names)


def fetch(item, models, record):
    if installed(item, models):
        marker = models / item["target"] / (item["creates"] or "") / ".medvision-verified" if item["kind"] != "file" else None
        return item["id"], "already installed", marker.read_text() if marker else hashlib.sha256((models / item["target"]).read_bytes()).hexdigest()
    downloads = models / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    partial = downloads / (item["id"] + ".partial")
    digest = hashlib.sha256()
    with urllib.request.urlopen(item["url"], timeout=60) as response, partial.open("wb") as out:
        while chunk := response.read(1024 * 1024):
            digest.update(chunk)
            out.write(chunk)
    checksum = digest.hexdigest()
    if item["sha256"] != checksum and not (record and item["sha256"] is None):
        partial.unlink()
        raise SystemExit(f"{item['id']}: checksum mismatch. The file was discarded. Expected {item['sha256']}, received {checksum}.")
    size = partial.stat().st_size
    target = models / item["target"]
    if item["kind"] == "file":
        target.parent.mkdir(parents=True, exist_ok=True)
        partial.replace(target)
    else:
        target.mkdir(parents=True, exist_ok=True)
        safe_extract(partial, target, item["creates"])
        (target / item["creates"] / ".medvision-verified").write_text(checksum)
        partial.unlink()
    print(f"  {item['id']}: {size / 1e6:.0f} MB verified", flush=True)
    return item["id"], size, checksum


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--home", type=Path, default=Path(os.environ.get("MEDVISION_DETECT_HOME", ROOT / ".detection")))
    parser.add_argument("--weights", action="store_true", help="only download missing weights")
    parser.add_argument("--check", action="store_true", help="report what is installed")
    parser.add_argument("--cpu", action="store_true", help="install CPU-only PyTorch")
    parser.add_argument("--record", action="store_true", help=argparse.SUPPRESS)  # Maintainers: pin checksums for new weights.
    options = parser.parse_args()
    manifest = json.loads(MANIFEST.read_text())
    environment, models = options.home / "venv", options.home / "models"
    if options.check:
        print("environment:", "installed" if python_in(environment).exists() else "missing")
        for item in manifest["weights"]:
            print(f"{item['id']}:", "installed" if installed(item, models) else "missing")
        return
    models.mkdir(parents=True, exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        tasks = [pool.submit(fetch, item, models, options.record) for item in manifest["weights"]]
        if not options.weights:
            install_environment(environment, manifest, options.cpu)
        results = {name: (size, checksum) for name, size, checksum in (task.result() for task in tasks)}
    if options.record:
        for item in manifest["weights"]:
            size, checksum = results[item["id"]]
            item["sha256"] = checksum
            if isinstance(size, int):
                item["size"] = size
        MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n")
    print("Detection pack ready:", options.home)


if __name__ == "__main__":
    main()
