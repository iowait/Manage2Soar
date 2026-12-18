"""Checks on the automatic-deploy Cloud Build config and its setup script."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CLOUDBUILD = ROOT / "infrastructure" / "cloudbuild"
DEPLOY = yaml.safe_load((CLOUDBUILD / "deploy.yaml").read_text())
SETUP = (CLOUDBUILD / "setup-auto-deploy.sh").read_text()


def _steps():
    return {step["id"]: step for step in DEPLOY["steps"]}


def test_backup_runs_first_and_everything_waits_for_it():
    ids = [step["id"] for step in DEPLOY["steps"]]
    assert ids[0] == "backup"
    assert ids == ["backup", "tag", "build", "deploy"]
    # No step may start early in parallel with the backup.
    assert all("waitFor" not in step for step in DEPLOY["steps"])
    assert "gcloud sql backups create" in _steps()["backup"]["script"]


def test_backup_waits_for_another_backup_instead_of_failing():
    # Two merges close together: Cloud SQL refuses a second concurrent backup.
    script = _steps()["backup"]["script"]
    assert "another operation" in script
    assert "sleep" in script
    assert "exit 1" in script  # any other error still stops the build


def test_cluster_credentials_come_before_the_playbook():
    # Multi-tenant mode runs kubectl before the role fetches credentials,
    # and a fresh build has no kubeconfig.
    script = _steps()["deploy"]["script"]
    creds = script.index("clusters get-credentials")
    assert creds < script.index("ansible-playbook")


def test_deploy_names_its_ansible_config():
    # Ansible ignores ansible.cfg in a world-writable directory; roles_path
    # comes from it, so the playbook couldn't find gke-deploy without it.
    assert 'export ANSIBLE_CONFIG="$PWD/ansible.cfg"' in _steps()["deploy"]["script"]


def test_build_has_room_for_a_full_deploy():
    seconds = int(DEPLOY["timeout"].rstrip("s"))
    assert seconds >= 2400


def test_secrets_match_the_setup_script():
    secrets = DEPLOY["availableSecrets"]["secretManager"]
    names = {
        re.search(r"/secrets/([^/]+)/versions/", s["versionName"]).group(1)
        for s in secrets
    }
    envs = {s["env"] for s in secrets}

    stored = set(re.findall(r'"(m2s-deploy-[a-z-]+):', SETUP))
    assert names == stored
    assert set(_steps()["deploy"]["secretEnv"]) == envs
    # Only the deploy step sees the secrets.
    assert [s["id"] for s in DEPLOY["steps"] if "secretEnv" in s] == ["deploy"]


def test_deploy_uses_the_built_image_and_never_creates_a_superuser():
    script = _steps()["deploy"]["script"]
    assert "-e gke_build_image=false" in script
    assert "-e gke_push_image=false" in script
    assert 'gke_image_tag="$(cat /workspace/image_tag)"' in script
    assert "-e gke_create_superuser=false" in script
    assert "umask 077" in script


def test_scripts_fail_fast():
    for step in DEPLOY["steps"]:
        assert "set -euo pipefail" in step["script"], step["id"]


def test_trigger_only_deploys_main_and_skips_doc_changes():
    assert "--branch-pattern '^main$'" in SETUP
    assert "--build-config infrastructure/cloudbuild/deploy.yaml" in SETUP
    assert "--ignored-files 'docs/**,**/*.md'" in SETUP
    assert "--service-account" in SETUP


def test_deploy_account_is_not_given_broad_roles():
    granted = set(re.findall(r'"(roles/[a-zA-Z.]+)"', SETUP))
    for broad in ("roles/owner", "roles/editor", "roles/cloudsql.admin"):
        assert broad not in granted
