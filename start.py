from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


def run(command: list[str], cwd: Path) -> None:
    subprocess.run(command, cwd=str(cwd), check=True)


def ensure_venv(project_dir: Path) -> Path:
    local_app_data = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".local")))
    local_root = local_app_data / "SharedProjects" / "local_ai_mail_digest"
    local_root.mkdir(parents=True, exist_ok=True)
    env_path = local_root / ".env"
    if not env_path.exists():
        source_env = project_dir / ".env"
        if not source_env.exists():
            source_env = project_dir / ".env.example"
        shutil.copy2(source_env, env_path)
    os.environ["LOCAL_AI_MAIL_DIGEST_ENV"] = str(env_path)
    os.environ["LOCAL_AI_MAIL_DIGEST_DATA_ROOT"] = str(local_root / "data")

    venv_dir = local_root / ".venv"
    if not venv_dir.exists():
        run([sys.executable, "-m", "venv", str(venv_dir)], project_dir)
    if sys.platform.startswith("win"):
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def install_requirements(python_bin: Path, project_dir: Path) -> None:
    run(
        [
            str(python_bin),
            "-m",
            "pip",
            "install",
            "--trusted-host",
            "pypi.org",
            "--trusted-host",
            "files.pythonhosted.org",
            "-r",
            "requirements.txt",
        ],
        project_dir,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="本地 AI 邮件分级项目一键启动器")
    parser.add_argument("--skip-setup", action="store_true", help="跳过首次配置向导")
    parser.add_argument("--init-only", action="store_true", help="只安装依赖并初始化数据库，不启动 Web")
    args = parser.parse_args()

    project_dir = Path(__file__).resolve().parent
    python_bin = ensure_venv(project_dir)
    install_requirements(python_bin, project_dir)

    if not args.skip_setup:
        run([str(python_bin), "setup_wizard.py"], project_dir)

    run([str(python_bin), "main.py", "init-db"], project_dir)

    if not args.init_only:
        run([str(python_bin), "main.py", "web"], project_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
