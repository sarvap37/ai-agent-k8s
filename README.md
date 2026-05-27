# AI-Powered Kubernetes GitOps Remediation Agent

Test Addition

A safety-first Python agent that detects unhealthy Kubernetes pods, gathers diagnostics, asks an LLM for one remediation recommendation, and proposes changes via GitHub Pull Request only.

## Safety Model

- No direct `kubectl apply` and no direct cluster mutation.
- One remediation candidate per run.
- Confidence gate: no change if confidence `< 70` (configurable).
- Never deletes resources.
- Never edits CRDs.
- Memory increase capped to `2Gi` (`2048Mi`) for automated changes.
- Never scales to zero.

## Project Files

- `agent.py` - orchestration entrypoint.
- `kubernetes_client.py` - cluster health detection and diagnostics collection.
- `llm.py` - OpenAI call and strict JSON schema validation.
- `gitops.py` - safe manifest patching, branching, commit, push, PR creation.
- `incident_writer.py` - markdown incident report generation.
- `requirements.txt` - dependencies.
- `Dockerfile` - container image definition.

## Prerequisites

- Python 3.11+
- Access to a Kubernetes cluster (kind works)
- Git repository with deployment manifests checked out locally
- Git remote `origin` configured
- GitHub token with repo permissions

## Setup

**Using Makefile (recommended)**

```bash
# Show all available commands
make help

# One-time setup: create venv and install dependencies
make setup

# Configure tokens and cluster connection
make config

# Test with dry-run (no git changes)
make test

# Run agent for real
make run

# Run with ArgoCD validation
make run-argocd
```

**Manual setup**

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Required Environment Variables

```bash
export OPENAI_API_KEY="..."
export GITHUB_TOKEN="..."
export GITHUB_REPO="owner/repo"
```

**Get these tokens:**
- `OPENAI_API_KEY`: https://platform.openai.com/api-keys
- `GITHUB_TOKEN`: GitHub Settings → Developer settings → Personal access tokens (need `repo` scope)
- `GITHUB_REPO`: format is `owner/repo` (e.g., `saravana/sample-app`)

## Optional Environment Variables

```bash
export OPENAI_MODEL="gpt-4.1-mini"
export K8S_NAMESPACE="default"
export CONFIDENCE_THRESHOLD="70"
export GITOPS_REPO_PATH="/path/to/gitops/repo"
export GITHUB_BASE_BRANCH="main"
export INCIDENTS_DIR="incidents"
export ARGOCD_SERVER="https://argocd.example.com"
export ARGOCD_AUTH_TOKEN="..."
export ARGOCD_APP_NAME="my-app"
```

**Get ArgoCD tokens:**
```bash
# Forward ArgoCD API (if in-cluster)
kubectl port-forward svc/argocd-server -n argocd 8081:443

# Generate token for admin account
argocd account generate-token --account admin --server localhost:8081

# Set ARGOCD_SERVER to http://localhost:8081 (or your ArgoCD URL)
# Set ARGOCD_AUTH_TOKEN to the generated token
```

## Run

```bash
python agent.py
```

Dry-run mode (no git changes, no PR creation):

```bash
python agent.py --dry-run
```

Optional namespace override:

```bash
python agent.py --namespace default
```

Limit unhealthy pod candidates scanned (prioritized by highest restart count first):

```bash
python agent.py --max-pods 20
```

Enable ArgoCD pre-flight health validation before remediation:

```bash
python agent.py --argocd
```

Combined example (dry-run with ArgoCD check):

```bash
python agent.py --dry-run --argocd --namespace default --max-pods 10
```

## LLM Output Contract

The LLM must return JSON exactly with these keys:

```json
{
  "root_cause": "...",
  "suggested_fix_type": "resource_limit_increase | replica_scale",
  "target_resource": "deployment name",
  "patch_values": {
    "memory_limit": "256Mi"
  },
  "confidence": 0
}
```

## Incident Output

Each run writes one file:

- `incidents/<timestamp>-<app>.md`

Including:

- Detection details
- Root cause
- Proposed change
- Rollback command

## Container Run

```bash
docker build -t ai-agent-k8s:latest .
docker run --rm \
  -e OPENAI_API_KEY \
  -e GITHUB_TOKEN \
  -e GITHUB_REPO \
  -e GITOPS_REPO_PATH=/app \
  ai-agent-k8s:latest
```

## Notes

- This agent **connects to an existing Kubernetes cluster and ArgoCD instance**. Cluster/ArgoCD setup is handled separately (e.g., in your infrastructure repo).
- For local development: point `GITOPS_REPO_PATH` to your local clone of the application manifests repo.
- Agent updates only `Deployment` manifests and creates PRs; no direct cluster mutations.
- Use `--argocd` flag to enable pre-flight app health validation (blocks remediation if app is not Synced+Healthy).
- Tokens are saved in `.env.local` (git-ignored); never commit secrets.
- **Troubleshooting**: 
  - If agent can't connect to cluster: check `KUBECONFIG` or ensure kubeconfig in `~/.kube/config`.
  - If ArgoCD unreachable: verify `ARGOCD_SERVER` URL and port-forward if in-cluster.
  - If incidents not written: check `INCIDENTS_DIR` has write permissions.

## Local Development Example

```bash
# Prerequisite: k3s cluster + ArgoCD + sample app already deployed elsewhere

# Clone this repo
git clone https://github.com/you/ai-agent-k8s
cd ai-agent-k8s

# First time: setup and configure
make setup
make config
# Follow prompts to enter tokens and cluster info

# Test dry-run (no changes)
make test

# When ready, run for real
make run

# With ArgoCD validation enabled
make run-argocd
```

If `make` is unavailable, use manual setup above and source `.env.local`:
```bash
source .venv/bin/activate
source .env.local
python agent.py --argocd --dry-run
```
