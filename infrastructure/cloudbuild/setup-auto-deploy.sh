#!/usr/bin/env bash
#
# One-time setup for automatic deploys on merge to main
# (infrastructure/cloudbuild/deploy.yaml). Run in Cloud Shell from the repo
# root, where the git-ignored deploy settings already exist. See README.md.
#
#   bash infrastructure/cloudbuild/setup-auto-deploy.sh account   # APIs, deploy account, roles
#   bash infrastructure/cloudbuild/setup-auto-deploy.sh secrets   # copy deploy settings into Secret Manager
#   bash infrastructure/cloudbuild/setup-auto-deploy.sh connect   # link GitHub (prints a link to approve)
#   bash infrastructure/cloudbuild/setup-auto-deploy.sh trigger   # create the trigger on main
#
# Re-running a step is safe: existing resources are kept, and "secrets" adds a
# new version of each secret (use it again whenever the deploy settings change).

set -euo pipefail

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-us-central1}"
SA_NAME="${SA_NAME:-m2s-deployer}"
SA="${SA_NAME}@${PROJECT}.iam.gserviceaccount.com"
CONNECTION="${CONNECTION:-m2s-github}"
REPO_OWNER="${REPO_OWNER:-iowait}"
REPO_NAME="${REPO_NAME:-Manage2Soar}"
TRIGGER="${TRIGGER:-m2s-deploy-on-main}"
VAULT_PASS_FILE="${VAULT_PASS_FILE:-$HOME/.ansible_vault_pass}"
ANSIBLE_DIR="infrastructure/ansible"

# secret name -> local file
SECRETS=(
    "m2s-deploy-vault-password:${VAULT_PASS_FILE}"
    "m2s-deploy-inventory:${ANSIBLE_DIR}/inventory/gcp_app.yml"
    "m2s-deploy-vars:${ANSIBLE_DIR}/group_vars/gcp_app/vars.yml"
    "m2s-deploy-vault:${ANSIBLE_DIR}/group_vars/gcp_app/vault.yml"
)

# Least privilege for what deploy.yaml and the gke-deploy playbook do.
PROJECT_ROLES=(
    "roles/container.developer"      # get-credentials; apply/rollout/exec in the cluster
    "roles/compute.networkViewer"    # playbook checks the load balancer's IPs and certificates
    "roles/artifactregistry.writer"  # push the image to gcr.io
    "roles/logging.logWriter"        # build logs
)
BACKUP_ROLE_ID="m2sBackupCreator"    # create Cloud SQL backups, nothing else

[[ -n "$PROJECT" ]] || { echo "No project set (gcloud config set project ...)." >&2; exit 2; }
echo "Project: $PROJECT   Region: $REGION   Deploy account: $SA"

step_account() {
    gcloud services enable cloudbuild.googleapis.com secretmanager.googleapis.com \
        --project "$PROJECT"

    if ! gcloud iam service-accounts describe "$SA" --project "$PROJECT" >/dev/null 2>&1; then
        gcloud iam service-accounts create "$SA_NAME" --project "$PROJECT" \
            --display-name "Manage2Soar automatic deploys"
    fi

    if ! gcloud iam roles describe "$BACKUP_ROLE_ID" --project "$PROJECT" >/dev/null 2>&1; then
        gcloud iam roles create "$BACKUP_ROLE_ID" --project "$PROJECT" \
            --title "Manage2Soar backup creator" \
            --permissions cloudsql.backupRuns.create,cloudsql.backupRuns.get,cloudsql.instances.get
    fi

    for role in "${PROJECT_ROLES[@]}" "projects/${PROJECT}/roles/${BACKUP_ROLE_ID}"; do
        gcloud projects add-iam-policy-binding "$PROJECT" --quiet \
            --member "serviceAccount:${SA}" --role "$role" --condition=None >/dev/null
        echo "   granted $role"
    done
}

step_secrets() {
    for entry in "${SECRETS[@]}"; do
        name="${entry%%:*}"; file="${entry#*:}"
        [[ -f "$file" ]] || { echo "Missing $file; nothing stored." >&2; exit 1; }
    done
    # A key file named in vars.yml is not in the repo, so Cloud Build won't
    # have it. The playbook then skips that step and keeps the cluster's
    # existing gcp-sa-key secret; rotate the key with a manual deploy.
    if grep -Eq '^[[:space:]]*gke_gcp_sa_key_file:[[:space:]]*"?[^"[:space:]]' \
            "${ANSIBLE_DIR}/group_vars/gcp_app/vars.yml"; then
        echo "Note: automatic deploys keep the cluster's current gcp-sa-key secret;"
        echo "      rotate that key with a manual deploy (README: 'Key file')."
    fi
    for entry in "${SECRETS[@]}"; do
        name="${entry%%:*}"; file="${entry#*:}"
        if ! gcloud secrets describe "$name" --project "$PROJECT" >/dev/null 2>&1; then
            gcloud secrets create "$name" --project "$PROJECT" --replication-policy automatic
        fi
        gcloud secrets versions add "$name" --project "$PROJECT" --data-file "$file" >/dev/null
        # Only the deploy account may read it.
        gcloud secrets add-iam-policy-binding "$name" --project "$PROJECT" --quiet \
            --member "serviceAccount:${SA}" --role roles/secretmanager.secretAccessor >/dev/null
        echo "   stored $file as $name"
    done
}

step_connect() {
    # Cloud Build's own service agent stores the GitHub token in Secret
    # Manager. Granted on every run (it's idempotent), so a connection made
    # before this grant existed still completes.
    number=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
    gcloud projects add-iam-policy-binding "$PROJECT" --quiet --condition=None \
        --member "serviceAccount:service-${number}@gcp-sa-cloudbuild.iam.gserviceaccount.com" \
        --role roles/secretmanager.admin >/dev/null
    if gcloud builds connections describe "$CONNECTION" --region "$REGION" \
            --project "$PROJECT" >/dev/null 2>&1; then
        echo "Connection $CONNECTION exists."
    else
        # Prints a link: open it and authorize Cloud Build on GitHub.
        gcloud builds connections create github "$CONNECTION" --region "$REGION" \
            --project "$PROJECT"
    fi
    # The second link, to install the Cloud Build GitHub App, appears only
    # in the connection's installation state. Stop here until it's done.
    read -r stage action < <(gcloud builds connections describe "$CONNECTION" \
        --region "$REGION" --project "$PROJECT" \
        --format='value(installationState.stage,installationState.actionUri)') || true
    if [[ "$stage" != "COMPLETE" ]]; then
        echo "GitHub setup not finished (stage: ${stage:-unknown})."
        if [[ -n "${action:-}" ]]; then
            echo "Open this link, then run 'connect' again:"
            echo "  $action"
            echo "Install the Cloud Build app on ${REPO_OWNER}/${REPO_NAME} only."
        fi
        return 0
    fi
    if ! gcloud builds repositories describe "$REPO_NAME" --connection "$CONNECTION" \
            --region "$REGION" --project "$PROJECT" >/dev/null 2>&1; then
        gcloud builds repositories create "$REPO_NAME" --connection "$CONNECTION" \
            --region "$REGION" --project "$PROJECT" \
            --remote-uri "https://github.com/${REPO_OWNER}/${REPO_NAME}.git"
    fi
}

step_trigger() {
    if gcloud builds triggers describe "$TRIGGER" --region "$REGION" \
            --project "$PROJECT" >/dev/null 2>&1; then
        echo "Trigger $TRIGGER exists."
        return
    fi
    gcloud builds triggers create github --name "$TRIGGER" --region "$REGION" \
        --project "$PROJECT" \
        --repository "projects/${PROJECT}/locations/${REGION}/connections/${CONNECTION}/repositories/${REPO_NAME}" \
        --branch-pattern '^main$' \
        --build-config infrastructure/cloudbuild/deploy.yaml \
        --service-account "projects/${PROJECT}/serviceAccounts/${SA}" \
        --ignored-files 'docs/**,**/*.md' \
        --description "Back up the database, build and deploy on every push to main"
}

case "${1:-}" in
    account) step_account ;;
    secrets) step_secrets ;;
    connect) step_connect ;;
    trigger) step_trigger ;;
    *) echo "Usage: $0 account|secrets|connect|trigger" >&2; exit 2 ;;
esac
