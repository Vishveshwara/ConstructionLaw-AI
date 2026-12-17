"""Streamlit Community Cloud entry point."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.streamlit_app import main

main(hosted=True)
