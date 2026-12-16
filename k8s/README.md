# Kubernetes (Minikube) deployment

Namespace `banking` contains two single-pod workloads:

| Workload | Kind | Image | Storage | Service |
|---|---|---|---|---|
| `postgres` | Deployment (Recreate) | `postgres:16-alpine` | PVC `postgres-data` (1Gi, mounted at `/var/lib/postgresql/data`) | `postgres:5432` (ClusterIP) |
| `banking-app` | Deployment (Gunicorn) | `banking-server:a4` | none | `banking-app:8000` (NodePort `30081`) |

Configuration is injected through the ConfigMap `banking-config`
(`DB_HOST`, `DB_PORT`, `MAX_CONCURRENT_CLIENTS`, Gunicorn tuning, `DEBUG`,
`ALLOWED_HOSTS`) and the Secret `postgres-secret` (`POSTGRES_USER`,
`POSTGRES_PASSWORD`, `POSTGRES_DB`). The secret in `01-secret.yaml` holds
development-only credentials; see the comment in that file for creating a real one.

On start the container waits for Postgres to accept connections, runs
`python manage.py migrate --noinput`, then launches Gunicorn. The application
user owns `/app`; the image excludes `.env`, logs, tests client and `.git`.

## Deploy

```bash
# 1. Build the image and make it available to Minikube
docker build -t banking-server:a4 .
minikube image load banking-server:a4
# (on Linux/macOS `minikube image build -t banking-server:a4 .` also works)

# 2. Apply manifests (numbered so order is deterministic)
kubectl apply -f k8s/

# 3. Wait for both pods
kubectl -n banking rollout status deployment/postgres --timeout=180s
kubectl -n banking rollout status deployment/banking-app --timeout=180s

# 4. Seed 2000 accounts (A1001-A3000, 1000.00 each) with the one-off Job
kubectl apply -f k8s/08-seed-job.yaml
kubectl -n banking wait --for=condition=complete job/seed-accounts --timeout=180s
kubectl -n banking logs job/seed-accounts
# (alternative without a Job: kubectl -n banking exec deploy/banking-app -- python manage.py seed_accounts)
```

`seed_accounts` options: `--count` (default 2000), `--start` (default 1001),
`--prefix` (default `A`), `--balance` (default `1000.00`), `--batch-size`
(default 500), `--reset` (delete existing accounts first). Re-running it is
safe: existing accounts are upserted back to the seeded balance.

## Use

```bash
kubectl -n banking port-forward svc/banking-app 8000:8000
# in another terminal:
curl http://127.0.0.1:8000/api/accounts/
curl -X POST http://127.0.0.1:8000/api/accounts/A1001/transfer/ \
     -H "Content-Type: application/json" \
     -d '{"to_account":"A1002","amount":100}'
```

The NodePort is additionally reachable at `http://$(minikube ip):30081`
(depending on the driver, `minikube service -n banking banking-app` opens a tunnel).

## Notes

- `MAX_CONCURRENT_CLIENTS` is enforced per Gunicorn process; the default
  single-worker/32-thread layout keeps the limit global for this single pod.
- Postgres uses the `Recreate` strategy so two pods never mount the same
  ReadWriteOnce volume.
- All logging goes to the console: Gunicorn access/error logs and structured
  transaction lines are on stdout/stderr, viewable with
  `kubectl -n banking logs deploy/banking-app -f`. No log file is written to
  the container filesystem or to the repository.
