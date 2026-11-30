"""Script 00: build the pipeline image from docker/, create the ECR repository, tag with the short commit id, push, and save the image address to .state/image.json."""

from __future__ import annotations

import json
import subprocess

from ..aws import client
from ..runner import Ctx
from ..settings import ROOT, STATE_DIR

REPO = "clinic-pipeline"


def sh(*args: str) -> str:
    r = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(
            f"{' '.join(args[:3])} failed: {(r.stderr or r.stdout).strip()[-400:]}")
    return r.stdout.strip()


def main(ctx: Ctx) -> str:
    try:
        sha = sh("git", "rev-parse", "--short", "HEAD")
    except Exception:
        sha = "local"
    sh("docker", "build", "-t", f"{REPO}:{sha}",
       "-f", "docker/Dockerfile", ".")
    ecr = client("ecr", ctx.s)
    try:
        uri = ecr.describe_repositories(repositoryNames=[REPO])[
            "repositories"][0]["repositoryUri"]
    except Exception:
        uri = ecr.create_repository(repositoryName=REPO)[
            "repository"]["repositoryUri"]
    sh("docker", "tag", f"{REPO}:{sha}", f"{uri}:{sha}")
    sh("docker", "push", f"{uri}:{sha}")
    STATE_DIR.mkdir(exist_ok=True)
    (STATE_DIR /
     "image.json").write_text(json.dumps({"image": f"{uri}:{sha}", "tag": sha}))
    return f"Image {REPO}:{sha} pushed."
