"""Load a fresh comparison module. VotedSession now owns all three grant scopes."""
import importlib.util
from pathlib import Path
HERE=Path(__file__).resolve().parent

def stream():
    spec=importlib.util.spec_from_file_location("comparison_stream",HERE/"stream.py")
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
