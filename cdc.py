from pathlib import Path
from urllib.parse import urlsplit

import argparse
import importlib
import json
import os
import runpy
import shutil
import socket
import subprocess
import sys


ROOT = Path(__file__).resolve().parent

ENVIRONMENTS = ("dev", "test", "prod")
PROFILES = ("tiny", "dev", "demo", "stress")

# ----------------------------------------------------------------------------- helpers


def sh(cmd, **kw):
    """Run an external command from the repository root; return its exit code."""
    print("+", " ".join(str(c) for c in cmd), flush=True)
    try:
        return subprocess.call([str(c) for c in cmd], cwd=ROOT, **kw)
    except FileNotFoundError:
        print(f"error: '{cmd[0]}' was not found. Install it and try again.")
        return 127


def apply_options(args):
    """Turn command line options into the CLINIC_* variables the settings loader reads."""
    env = {
        "environment": ("CLINIC_ENVIRONMENT", lambda v: v),
        "profile": ("CLINIC_SCALE_PROFILE", lambda v: v),
        "days": ("CLINIC_DAYS_TO_SIMULATE", str),
        "replay": ("CLINIC_RUN_DATE", lambda v: v),
        "approve": ("CLINIC_APPROVE_DRIFT", lambda v: json.dumps(v)),
    }
    for attr, (name, conv) in env.items():
        value = getattr(args, attr, None)
        if value:
            os.environ[name] = conv(value)
    if getattr(args, "no_defects", False):
        os.environ["CLINIC_INJECT_DEFECTS"] = "false"


def find_script(token):
    """'5', '05', 'build_silver', '05_build_silver' or '05_build_silver.py' -> scripts/05_build_silver.py"""
    token = token.removesuffix(".py")
    scripts = sorted((ROOT / "scripts").glob("[0-9][0-9]_*.py"))
    for p in scripts:
        number, name = p.stem[:2], p.stem[3:]
        if token in (p.stem, number, name) or (token.isdigit() and int(token) == int(number)):
            return p
    names = ", ".join(p.stem for p in scripts)
    raise SystemExit(f"error: no stage matches '{token}'. Available: {names}")


def run_file(path):
    """Execute a script file in-process, the way `python3 path` would, and return its exit code."""
    try:
        runpy.run_path(str(path), run_name="__main__")
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    return 0


def need_terraform():
    if shutil.which("terraform") is None:
        raise SystemExit(
            "error: terraform is not installed (https://developer.hashicorp.com/terraform/install).")


# ----------------------------------------------------------------------------- commands
def cmd_install(args):
    if sys.prefix == sys.base_prefix:
        print("note: no virtual environment is active. Recommended first:\n"
              "      python3 -m venv .venv && source .venv/bin/activate   (Windows: .venv\\Scripts\\activate)\n")
    return sh([sys.executable, "-m", "pip", "install", "-r", "requirements.txt"])


def cmd_up(args):
    code = sh(["docker", "compose", "up", "-d"] +
              ([] if args.no_wait else ["--wait"]))
    if code == 0:
        print("\nFloci http://localhost:4566 | OLTP localhost:5433 | OLAP localhost:5434 | pgAdmin http://localhost:5050")
    return code


def cmd_down(args):
    return sh(["docker", "compose", "down"] + (["-v"] if args.volumes else []))


def cmd_status(args):
    return sh(["docker", "compose", "ps"])


def cmd_logs(args):
    return sh(["docker", "compose", "logs", "-f", "--tail", str(args.tail)] + ([args.service] if args.service else []))


def cmd_run(args):
    apply_options(args)
    from src.cli import run_all
    return run_all()


def cmd_stage(args):
    apply_options(args)
    return run_file(find_script(args.stage))


def cmd_reset(args):
    apply_options(args)
    from src.settings import get_settings
    s = get_settings()
    if not args.yes:
        answer = input(
            f"This deletes ALL data of environment '{s.environment}' (buckets, databases, ledger). Type 'yes' to continue: ")
        if answer.strip().lower() != "yes":
            print("Cancelled.")
            return 1
    from src.cli import reset_everything
    return reset_everything()


def cmd_vocab(args):
    """Spike S0: freeze generator vocabularies into config/reference/. Overwrites those CSV files."""
    return run_file(ROOT / "scripts" / "s0_freeze_vocab.py")


def cmd_docs(args):
    """Regenerate terraform/modules/catalog/tables.json and docs/data-model.md from src/schemas.py."""
    for name in ("gen_catalog.py", "gen_docs.py"):
        code = run_file(ROOT / "scripts" / name)
        if code:
            return code
    return 0


def cmd_tf(args):
    need_terraform()
    base = ["terraform", "-chdir=terraform"]
    var_file = ROOT / "terraform" / "envs" / f"{args.environment}.tfvars"
    var = [
        f"-var-file=envs/{args.environment}.tfvars"] if var_file.exists() else []
    action = args.action
    if action == "init":
        return sh(base + ["init", "-input=false"])
    if action == "fmt":
        return sh(base + ["fmt", "-recursive"])
    if action == "validate":
        return sh(base + ["fmt", "-check", "-recursive"]) or sh(base + ["validate"])
    if action == "plan":
        return sh(base + ["plan", "-input=false"] + var)
    if action in ("apply", "destroy"):
        return sh(base + [action, "-input=false"] + var + (["-auto-approve"] if args.yes else []))
    if action == "output":
        return sh(base + ["output", "-json"])
    raise SystemExit(f"unknown terraform action {action}")


def cmd_check(args):
    """Environment check: Python, packages, config, Docker and the three service ports."""
    problems = 0

    def report(ok, label, detail=""):
        nonlocal problems
        problems += 0 if ok else 1
        print(f"  [{'ok' if ok else 'FAIL'}] {label}" +
              (f"  {detail}" if detail else ""))

    print("Python and packages")
    report(sys.version_info >= (3, 11),
           f"Python {sys.version.split()[0]}", "(3.11 or newer required)")
    for module in ("boto3", "psycopg", "duckdb", "pyarrow", "pandas", "pydantic_settings", "pandera", "yaml", "faker",
                   "ikidatagen", "Iki_PII_Masker"):
        try:
            importlib.import_module(module)
            report(True, module)
        except ImportError:
            report(False, module, "-> python3 cdc.py install")
    print("Configuration")
    try:
        from src.settings import get_settings
        s = get_settings()
        report(
            True, f"settings loaded (environment={s.environment}, profile={s.scale_profile}, days={s.days_to_simulate})")
    except Exception as e:  # noqa: BLE001 - report any configuration error, do not crash the check
        report(False, "settings", str(e).splitlines()[0])
        return 1
    print("Services")
    report(shutil.which("docker") is not None, "docker CLI")
    targets = {"floci": s.emulator_endpoint, "oltp": s.oltp_dsn.get_secret_value(
    ), "olap": s.olap_dsn.get_secret_value()}
    for name, url in targets.items():
        if not url:
            report(True, name, "(empty: using real AWS)")
            continue
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
        try:
            socket.create_connection((host, port), timeout=2).close()
            report(True, f"{name} {host}:{port}")
        except OSError:
            report(False, f"{name} {host}:{port}", "-> python3 cdc.py up")
    print("\nAll good." if not problems else f"\n{problems} problem(s) found.")
    return 1 if problems else 0


# ----------------------------------------------------------------------------- parser
def build_parser():
    parser = argparse.ArgumentParser(
        prog="python3 cdc.py",
        description="Clinic CDC lakehouse: one entry point for setup, running and operating the pipeline.",
        epilog="Examples:\n"
               "  python3 cdc.py install && python3 cdc.py up && python3 cdc.py check\n"
               "  python3 cdc.py run --profile tiny --days 3\n"
               "  python3 cdc.py run --approve patients.language\n"
               "  python3 cdc.py stage 05 --replay 2026-03-05\n",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(
        dest="command", metavar="<command>", required=True)

    pipeline = argparse.ArgumentParser(add_help=False)
    pipeline.add_argument("--env", dest="environment", choices=ENVIRONMENTS,
                          help="environment (default: from config/settings.toml)")
    pipeline.add_argument("--profile", choices=PROFILES,
                          help="data volume profile")
    pipeline.add_argument("--days", type=int,
                          help="number of simulated business days")
    pipeline.add_argument("--approve", nargs="+", metavar="TABLE.COLUMN",
                          help="approve reviewed schema drift, e.g. patients.language")
    pipeline.add_argument("--no-defects", action="store_true",
                          help="do not inject the test defects")
    pipeline.add_argument("--replay", metavar="YYYY-MM-DD",
                          help="rebuild silver and gold for this simulated date")

    def add(name, func, help_text, parents=(), **kw):
        p = sub.add_parser(name, help=help_text,
                           description=help_text, parents=list(parents), **kw)
        p.set_defaults(func=func)
        return p

    add("install", cmd_install, "install Python dependencies from requirements.txt")
    p = add("up", cmd_up, "start Floci and both PostgreSQL databases (docker compose)")
    p.add_argument("--no-wait", action="store_true",
                   help="do not wait for health checks")
    p = add("down", cmd_down, "stop the containers")
    p.add_argument("-v", "--volumes", action="store_true",
                   help="also delete the database volumes")
    add("status", cmd_status, "show container status")
    p = add("logs", cmd_logs, "follow container logs")
    p.add_argument("service", nargs="?", choices=(
        "floci", "oltp", "olap", "pgadmin"))
    p.add_argument("--tail", type=int, default=100)
    add("check", cmd_check,
        "check Python, packages, configuration, Docker and service ports")
    add("run", cmd_run, "run the whole pipeline (resumable; stops at a quality gate with exit code 2)",
        parents=[pipeline])
    p = add("stage", cmd_stage,
            "run one stage script, e.g. 05, build_silver or 05_build_silver", parents=[pipeline])
    p.add_argument("stage", help="stage number or name")
    p = add("reset", cmd_reset,
            "delete all data of an environment (refuses prod)", parents=[pipeline])
    p.add_argument("--yes", action="store_true",
                   help="do not ask for confirmation")
    add("vocab", cmd_vocab,
        "freeze generator vocabularies into config/reference/ (overwrites those CSV files)")
    add("docs", cmd_docs, "regenerate the Glue table definitions and docs/data-model.md")
    p = add("tf", cmd_tf, "terraform wrapper (runs inside ./terraform)")
    p.add_argument("action", choices=("init", "fmt", "validate",
                   "plan", "apply", "destroy", "output"))
    p.add_argument("--env", dest="environment",
                   choices=ENVIRONMENTS, default="dev")
    p.add_argument("--yes", action="store_true",
                   help="auto-approve apply/destroy")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
