#!/usr/bin/env bash
# Prints one value from Terraform's github_variables output, e.g.  scripts/tf_output.sh BUCKET
terraform -chdir="$(dirname "$0")/../infra/terraform" output -json github_variables \
  | python3 -c "import json,sys; print(json.load(sys.stdin)['$1'])"
