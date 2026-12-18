# Automatic deploys on merge to main

Every push to `main` (each merged PR) runs [`deploy.yaml`](deploy.yaml) in
Cloud Build. It does what the manual Cloud Shell deploy does:

1. **Backs up the database**: a Cloud SQL backup named
   `before-auto-deploy-<short sha>`. If the backup fails, nothing else runs.
2. **Builds and pushes the image** as `gcr.io/<project>/manage2soar:<UTC date-time>-<short sha>`.
3. **Runs the gke-deploy playbook** with that tag: migrations, collectstatic,
   pod restart.

Pushes that change only `docs/**` or Markdown files don't deploy. A deploy
takes about 20 minutes; the build times out after an hour.

The deploy settings that stay out of git (inventory, vars, the vault file and
its password) are kept in Secret Manager. Only the deploy account can read them.

## One-time setup

Run these in Cloud Shell from the repo root, where the deploy settings already
exist (`infrastructure/ansible/inventory/gcp_app.yml`,
`infrastructure/ansible/group_vars/gcp_app/{vars,vault}.yml`, `~/.ansible_vault_pass`):

```bash
bash infrastructure/cloudbuild/setup-auto-deploy.sh account   # APIs, m2s-deployer account, roles
bash infrastructure/cloudbuild/setup-auto-deploy.sh secrets   # deploy settings -> Secret Manager
bash infrastructure/cloudbuild/setup-auto-deploy.sh connect   # link GitHub (repeat until it adds the repo)
bash infrastructure/cloudbuild/setup-auto-deploy.sh trigger   # trigger on ^main$
```

`connect` takes a few runs, each printing what to do next:

1. The first run lets Cloud Build's service agent store the GitHub token in
   Secret Manager, creates the connection and prints a link. Open it and
   authorize Cloud Build on GitHub.
2. The next run prints a second link. Open it and install the Google Cloud
   Build app on `iowait/Manage2Soar` only.
3. The run after that adds the repository.

Each step can be re-run safely.
Override defaults with environment variables (`REGION`, `PROJECT`,
`REPO_OWNER`, `TRIGGER`, ...).

### What the deploy account can do

| Role | Why |
| --- | --- |
| `container.developer` | Cluster credentials; apply manifests, roll out, run migrations |
| `compute.networkViewer` | The playbook checks the load balancer's IPs, certificate and SSL policy |
| `artifactregistry.writer` | Push the image |
| `logging.logWriter` | Build logs |
| custom `m2sBackupCreator` | Create (and read) Cloud SQL backups only |
| `secretmanager.secretAccessor` | On the four `m2s-deploy-*` secrets only |

It can't create load-balancer pieces (static IPs, certificates, SSL policies).
They already exist, so a normal deploy only reads them. If you change those
settings, run that deploy manually from Cloud Shell.

Separately, `connect` gives Google's Cloud Build service agent
(`service-<project number>@gcp-sa-cloudbuild.iam.gserviceaccount.com`) the
Secret Manager Admin role, which it needs to store the GitHub token.

## Everyday use

- **Watch a deploy:** Cloud Console → Cloud Build → History, or
  `gcloud builds list --region us-central1 --limit 5`.
- **Run it again without a new commit:**
  `gcloud builds triggers run m2s-deploy-on-main --region us-central1 --branch main`.
- **Change deploy settings:** edit the files in Cloud Shell as before, then
  `bash infrastructure/cloudbuild/setup-auto-deploy.sh secrets`. Each run adds
  new secret versions; the next deploy uses them.
- **Pause automatic deploys:** Cloud Console → Cloud Build → Triggers →
  `m2s-deploy-on-main` → Disable (Enable to resume). Or from Cloud Shell:
  `gcloud builds triggers describe m2s-deploy-on-main --region us-central1 --format=yaml > trigger.yaml`,
  set `disabled: true` in `trigger.yaml`, then
  `gcloud builds triggers import --region us-central1 --source trigger.yaml`
  (set `disabled: false` to resume). Manual deploys still work.

## Rolling back

Each deploy's image tag is in its build log (`Image tag: ...`).

- **Code only:** redeploy an earlier image from Cloud Shell:
  `ansible-playbook ... -e gke_build_image=false -e gke_push_image=false -e gke_image_tag=<earlier tag>`.
  Or revert the PR on GitHub, which deploys the revert.
- **Database too:** each deploy's backup is listed by
  `gcloud sql backups list --instance m2s-db`; look for
  `before-auto-deploy-<sha>`. Restoring overwrites the whole database.
  Pause the trigger first.

## Things to know

- **Merging two PRs close together** starts two builds. Cloud SQL takes one
  backup at a time, so the second build waits (retrying every minute for up
  to 10 minutes) and then carries on. After that the two builds can overlap,
  and the deploy that finishes last wins. Wait for one deploy to finish before
  merging the next, or re-run the trigger afterwards. If a build gives up at
  the backup step, nothing was deployed: re-run the trigger.
- **Key file:** if `vars.yml` sets `gke_gcp_sa_key_file`, that file isn't in
  the repo, so automatic deploys skip it and keep the cluster's current
  `gcp-sa-key` secret. Rotate that key with a manual deploy.
- **No superuser creation:** automatic deploys pass `gke_create_superuser=false`.
