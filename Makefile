.PHONY: help setup install config test run clean

VENV := .venv
PYTHON := python3
ENV_FILE := .env.local

help:
	@echo "AI Agent k8s - Kubernetes GitOps Remediation Agent"
	@echo ""
	@echo "Usage:"
	@echo "  make setup       Create venv and install dependencies"
	@echo "  make config      Prompt for and save cluster/API tokens to .env.local"
	@echo "  make test        Run agent in dry-run mode (no git changes)"
	@echo "  make run         Run agent for real (creates PR if confident)"
	@echo "  make run-argocd  Run agent with ArgoCD health validation"
	@echo "  make clean       Delete venv and .env.local"
	@echo ""
	@echo "Quick start:"
	@echo "  make setup && make config && make test"

setup: $(VENV)/bin/python
	@echo "✓ Virtual environment ready"

$(VENV)/bin/python:
	@echo "Creating virtual environment..."
	$(PYTHON) -m venv $(VENV)
	$(VENV)/bin/pip install --upgrade pip
	$(VENV)/bin/pip install -r requirements.txt
	@echo "✓ Dependencies installed"

config:
	@echo "Configure agent tokens and cluster info"
	@echo ""
	@read -p "Enter OPENAI_API_KEY: " OPENAI_API_KEY && \
	read -p "Enter GITHUB_TOKEN: " GITHUB_TOKEN && \
	read -p "Enter GITHUB_REPO (owner/repo): " GITHUB_REPO && \
	read -p "Enter GITOPS_REPO_PATH (local app repo): " GITOPS_REPO_PATH && \
	read -p "Enter ARGOCD_SERVER (http://localhost:8081): " ARGOCD_SERVER && \
	read -p "Enter ARGOCD_AUTH_TOKEN: " ARGOCD_AUTH_TOKEN && \
	read -p "Enter ARGOCD_APP_NAME: " ARGOCD_APP_NAME && \
	read -p "Enter K8S_NAMESPACE (default: default): " K8S_NAMESPACE && \
	echo "" && \
	echo "export OPENAI_API_KEY=\"$$OPENAI_API_KEY\"" > $(ENV_FILE) && \
	echo "export GITHUB_TOKEN=\"$$GITHUB_TOKEN\"" >> $(ENV_FILE) && \
	echo "export GITHUB_REPO=\"$$GITHUB_REPO\"" >> $(ENV_FILE) && \
	echo "export GITOPS_REPO_PATH=\"$$GITOPS_REPO_PATH\"" >> $(ENV_FILE) && \
	echo "export ARGOCD_SERVER=\"$$ARGOCD_SERVER\"" >> $(ENV_FILE) && \
	echo "export ARGOCD_AUTH_TOKEN=\"$$ARGOCD_AUTH_TOKEN\"" >> $(ENV_FILE) && \
	echo "export ARGOCD_APP_NAME=\"$$ARGOCD_APP_NAME\"" >> $(ENV_FILE) && \
	echo "export K8S_NAMESPACE=\"$$K8S_NAMESPACE\"" >> $(ENV_FILE) && \
	echo "✓ Config saved to .env.local"
	@echo ""
	@echo "Load config: source .env.local"

test: setup
	@if [ ! -f $(ENV_FILE) ]; then \
		echo "Error: .env.local not found. Run 'make config' first."; \
		exit 1; \
	fi
	@source $(ENV_FILE) && \
	source $(VENV)/bin/activate && \
	echo "Running agent in dry-run mode..." && \
	python agent.py --dry-run

run: setup
	@if [ ! -f $(ENV_FILE) ]; then \
		echo "Error: .env.local not found. Run 'make config' first."; \
		exit 1; \
	fi
	@source $(ENV_FILE) && \
	source $(VENV)/bin/activate && \
	echo "Running agent (LIVE - will create PR if confident >= 70)..." && \
	python agent.py

run-argocd: setup
	@if [ ! -f $(ENV_FILE) ]; then \
		echo "Error: .env.local not found. Run 'make config' first."; \
		exit 1; \
	fi
	@source $(ENV_FILE) && \
	source $(VENV)/bin/activate && \
	echo "Running agent with ArgoCD validation..." && \
	python agent.py --argocd

clean:
	@echo "Cleaning up..."
	rm -rf $(VENV)
	rm -f $(ENV_FILE)
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete
	@echo "✓ Clean"
