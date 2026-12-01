#!/usr/bin/env bash
# Copies Terraform outputs into GitHub Actions variables. Run from the repo root after `make tf-apply`.
set -euo pipefail
command -v gh >/dev/null || { echo "Install the GitHub CLI first: brew install gh"; exit 1; }
REPO="$(gh repo view --json nameWithOwner -q .nameWithOwner)"
TFVARS_REPO="$(sed -n 's/^github_repo *= *"\(.*\)"/\1/p' infra/terraform/terraform.tfvars)"
if [ "$REPO" != "$TFVARS_REPO" ]; then
  echo "❌ github_repo in infra/terraform/terraform.tfvars is '$TFVARS_REPO' but this repository is '$REPO'."
  echo "   Set github_repo = \"$REPO\", run 'make tf-apply', then run this again."
  exit 1
fi
echo "==> Setting Actions variables on $REPO"
terraform -chdir=infra/terraform output -json github_variables \
  | python3 -c 'import json,sys; [print(f"{k}\t{v}") for k, v in json.load(sys.stdin).items()]' \
  | while IFS=$'\t' read -r key value; do
      gh variable set "$key" --body "$value" --repo "$REPO" >/dev/null && echo "  $key"
    done
echo "Done. Check with: gh variable list"
