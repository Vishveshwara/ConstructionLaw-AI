import argparse
import os
from pathlib import Path
import socket
from subprocess import Popen, TimeoutExpired
import sys
from time import sleep

import httpx


ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"


def check_process(name, process):
    if process.poll() is not None:
        print(f"{name} exited with code {process.returncode}.", file=sys.stderr)
        raise SystemExit(process.returncode or 1)


def main():
    parser = argparse.ArgumentParser(description="Run the local FastAPI and Streamlit pilot")
    parser.add_argument("--api-port", type=int, default=8000)
    parser.add_argument("--ui-port", type=int, default=8501)
    args = parser.parse_args()
    ports = (args.api_port, args.ui_port)
    if len(set(ports)) != 2 or any(not 1 <= port <= 65535 for port in ports):
        parser.error("Use two distinct ports between 1 and 65535.")
    for port in ports:
        with socket.socket() as listener:
            try:
                listener.bind((HOST, port))
            except OSError as error:
                parser.error(f"Cannot listen on {HOST}:{port} ({error}).")

    api = f"http://{HOST}:{args.api_port}"
    env = os.environ | {"CONSTRUCTION_API_URL": api}
    processes = {}
    try:
        processes["API"] = Popen([sys.executable, "-m", "uvicorn", "src.api.main:app", "--host", HOST,
                                 "--port", str(args.api_port)], cwd=ROOT, env=env)
        print("Starting the research API…", flush=True)
        with httpx.Client(timeout=1, trust_env=False) as client:
            while True:
                check_process("API", processes["API"])
                try:
                    if client.get(f"{api}/health").is_success:
                        break
                except httpx.RequestError:
                    pass
                sleep(0.25)
        processes["Streamlit"] = Popen([sys.executable, "-m", "streamlit", "run", "app/streamlit_app.py",
                                       "--server.address", HOST, "--server.port", str(args.ui_port),
                                       "--server.headless", "true", "--browser.gatherUsageStats", "false"],
                                      cwd=ROOT, env=env)
        print(f"Open http://{HOST}:{args.ui_port}. Press Ctrl+C to stop the app.", flush=True)
        while True:
            for name, process in processes.items():
                check_process(name, process)
            sleep(0.25)
    except KeyboardInterrupt:
        pass
    finally:
        for process in processes.values():
            if process.poll() is None:
                process.terminate()
        for process in processes.values():
            try:
                process.wait(timeout=5)
            except TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    main()
