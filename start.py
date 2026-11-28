"""A teljes rendszer helyi indítása: backend, frontend és karbantartó állapotellenőrzés.

Használat (aktivált virtuális környezetben, a projekt gyökeréből)::

    python start.py                # backend + frontend + időzített ellenőrzés
    python start.py --no-maintenance

Leállítás: Ctrl+C – mindhárom folyamat leáll.
A karbantartó itt CSAK ellenőriz (``run`` --auto-replace nélkül): az indítószkript
önmagában nem engedélyez adatbázistörlést vagy -cserét.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def venv_python() -> Path | None:
    """A projekt virtuális környezetének Python-értelmezője, ha létezik."""
    for candidate in (ROOT / "venv" / "Scripts" / "python.exe", ROOT / "venv" / "bin" / "python"):
        if candidate.exists():
            return candidate
    return None


def ensure_venv() -> None:
    """Ha nem a projekt venv-jével indult (pl. ``python3`` Windows alatt), átvált rá."""
    target = venv_python()
    if target is None or Path(sys.prefix).resolve() == (ROOT / "venv").resolve():
        return
    print(f"[start] Nem a projekt venv-je fut ({sys.executable}) – újraindítás: {target}")
    sys.exit(subprocess.call([str(target), str(Path(__file__).resolve()), *sys.argv[1:]]))


def main() -> int:
    ensure_venv()
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--backend-port", type=int, default=8000)
    parser.add_argument("--frontend-port", type=int, default=8501)
    parser.add_argument("--no-maintenance", action="store_true")
    args = parser.parse_args()

    env = {**os.environ, "BACKEND_URL": f"http://127.0.0.1:{args.backend_port}"}
    py = sys.executable
    subprocess.run([py, "-m", "backend.seed"], cwd=ROOT, env=env, check=True)

    commands = {
        "backend": [py, "-m", "uvicorn", "backend.main:app", "--port", str(args.backend_port)],
        "frontend": [py, "-m", "streamlit", "run", "frontend/app.py",
                     "--server.port", str(args.frontend_port), "--server.headless", "true"],
    }
    if not args.no_maintenance:
        commands["maintenance"] = [py, "-m", "maintenance", "run"]

    procs: dict[str, subprocess.Popen] = {}
    try:
        for name, cmd in commands.items():
            procs[name] = subprocess.Popen(cmd, cwd=ROOT, env=env)
            print(f"[start] {name} elindítva (pid {procs[name].pid})")
        print(f"[start] API: http://127.0.0.1:{args.backend_port}/docs  "
              f"Felület: http://127.0.0.1:{args.frontend_port}  – leállítás: Ctrl+C")
        while True:
            for name, proc in procs.items():
                if proc.poll() is not None:
                    print(f"[start] {name} kilépett (kód {proc.returncode}) – leállítás")
                    return proc.returncode or 1
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n[start] Leállítás...")
        return 0
    finally:
        for proc in procs.values():
            if proc.poll() is None:
                proc.terminate()
        for proc in procs.values():
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    sys.exit(main())
