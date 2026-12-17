"""Launch Streamlit with ``python -m bash_trainer.presentation.streamlit``."""

from pathlib import Path
import subprocess
import sys


def main() -> None:
    app = Path(__file__).with_name("app.py")
    raise SystemExit(subprocess.call([
        sys.executable, "-m", "streamlit", "run", str(app),
        "--server.address=127.0.0.1", "--server.port=8501",
    ]))


if __name__ == "__main__":
    main()
