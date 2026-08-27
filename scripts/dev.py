#!/usr/bin/env python
"""Development server with hot reload and initialization."""

import os
import sys
import subprocess
from pathlib import Path


def run_command(cmd: list[str], cwd: Path | None = None) -> int:
    """Run a command and return exit code."""
    print(f"Running: {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=cwd)
    return result.returncode


def main():
    """Main entry point for development script."""
    project_root = Path(__file__).parent.parent

    # Check if .env exists
    env_file = project_root / ".env"
    if not env_file.exists():
        print("No .env file found. Copying from .env.example...")
        example_file = project_root / ".env.example"
        if example_file.exists():
            import shutil
            shutil.copy(example_file, env_file)
            print("Created .env from .env.example. Please edit it with your credentials.")
        else:
            print("Warning: .env.example not found")

    # Install Playwright browsers if needed
    if os.environ.get("ENABLE_PLAYWRIGHT", "true").lower() == "true":
        print("Installing Playwright browsers...")
        run_command([sys.executable, "-m", "playwright", "install", "chromium"])

    # Run database migrations (if any)
    # run_command([sys.executable, "-m", "alembic", "upgrade", "head"])

    # Start development server
    print("Starting development server...")
    os.chdir(project_root)
    run_command([
        sys.executable, "-m", "uvicorn",
        "app.main:app",
        "--host", "0.0.0.0",
        "--port", "8000",
        "--reload",
        "--reload-dir", "app",
        "--reload-dir", "selectors",
    ])


if __name__ == "__main__":
    main()