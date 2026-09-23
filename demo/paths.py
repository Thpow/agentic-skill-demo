"""Filesystem layout for the demo."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_DIR = ROOT / "example" / "CommonCare"
SKILLS_DIR = ROOT / "skills"
RUNS_DIR = ROOT / "runs"
VENV_DIR = ROOT / "example" / ".venv"
PROMPTS_DIR = ROOT / "prompts"
