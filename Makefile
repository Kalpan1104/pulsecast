# make help -> list commands. Cloud values come from Terraform outputs.
REGION ?= us-east1
PY      = python
TF      = terraform -chdir=infra/terraform
OUT     = scripts/tf_output.sh
JOB     = pulsecast-daily

.PHONY: help venv test train day week bad flu clinic report retrain clean-local tf-init tf-plan tf-apply \
        github-setup release cloud-day cloud-week cloud-bad cloud-flu cloud-clinic cloud-report forecasts \
        quarantine logs tf-destroy

help:          ## list commands
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

# ---------------- local (files in store/ and reports/) ----------------
venv:          ## create .venv (Python 3.12+)
	python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt && pip install --no-deps -e .

test:          ## run the tests
	pytest

train:         ## train + backtest gate -> artifacts/
	$(PY) -m pulsecast.train

day:           ## run the daily pipeline for 1 new day
	$(PY) -m pulsecast.pipeline

week:          ## run the daily pipeline for 7 new days in one go
	$(PY) -m pulsecast.pipeline --days 7

bad:           ## 1 new day plus some bad records (see the quarantine)
	$(PY) -m pulsecast.pipeline --inject-bad

flu:           ## 10 daily runs of a flu outbreak
	@for i in 1 2 3 4 5 6 7 8 9 10; do $(PY) -m pulsecast.pipeline --scenario flu_outbreak > /dev/null; done
	@cat reports/daily/latest.md

clinic:        ## 10 daily runs after a new clinic opens near H2
	@for i in 1 2 3 4 5 6 7 8 9 10; do $(PY) -m pulsecast.pipeline --scenario new_clinic > /dev/null; done
	@cat reports/daily/latest.md

report:        ## show the latest local report
	@cat reports/daily/latest.md

retrain:       ## retrain with the actuals collected locally
	$(PY) -m pulsecast.export --out data/actuals.csv
	$(PY) -m pulsecast.train --actuals data/actuals.csv

clean-local:   ## start the local simulation from scratch
	rm -rf store reports data/actuals.csv

# ---------------- Google Cloud ----------------
tf-init:       ## download the Terraform provider
	$(TF) init

tf-plan:       ## preview the infrastructure
	$(TF) plan

tf-apply:      ## create or update the infrastructure
	$(TF) apply

github-setup:  ## copy Terraform outputs to GitHub Actions variables
	bash scripts/github_setup.sh

release:       ## GitHub: build (train + gate) and point the job at the new image
	gh workflow run Release && sleep 5 && gh run watch $$(gh run list --workflow=Release -L1 --json databaseId -q '.[0].databaseId')

cloud-day:     ## run the daily job now (1 new day) and print the report
	gcloud run jobs execute $(JOB) --region=$(REGION) --wait
	@$(MAKE) --no-print-directory cloud-report

cloud-week:    ## run the job with 7 new days
	gcloud run jobs execute $(JOB) --region=$(REGION) --update-env-vars=SIMULATE_DAYS=7 --wait
	@$(MAKE) --no-print-directory cloud-report

cloud-bad:     ## 1 new day plus bad records
	gcloud run jobs execute $(JOB) --region=$(REGION) --update-env-vars=INJECT_BAD=1 --wait
	@$(MAKE) --no-print-directory cloud-report

cloud-flu:     ## 10 new days of a flu outbreak (one job run per day)
	@for i in 1 2 3 4 5 6 7 8 9 10; do gcloud run jobs execute $(JOB) --region=$(REGION) --update-env-vars=SCENARIO=flu_outbreak --wait --quiet > /dev/null 2>&1; echo "day $$i done"; done
	@$(MAKE) --no-print-directory cloud-report

cloud-clinic:  ## 10 new days after a clinic opens near H2
	@for i in 1 2 3 4 5 6 7 8 9 10; do gcloud run jobs execute $(JOB) --region=$(REGION) --update-env-vars=SCENARIO=new_clinic --wait --quiet > /dev/null 2>&1; echo "day $$i done"; done
	@$(MAKE) --no-print-directory cloud-report

cloud-report:  ## print the latest report from Cloud Storage
	@gcloud storage cat gs://$$($(OUT) BUCKET)/reports/daily/latest.md

forecasts:     ## latest 14-day forecast from BigQuery
	@bq query --use_legacy_sql=false --format=pretty "SELECT hospital, target_date, ROUND(p10) AS low, ROUND(p50) AS forecast, ROUND(p90) AS high FROM \`$$($(OUT) FORECASTS_TABLE)\` WHERE run_id = (SELECT run_id FROM \`$$($(OUT) FORECASTS_TABLE)\` ORDER BY made_at DESC LIMIT 1) ORDER BY hospital, target_date"

quarantine:    ## records rejected by the data-quality checks
	@bq query --use_legacy_sql=false --format=pretty "SELECT hospital, date, visits, reason, ingested_at FROM \`$$($(OUT) QUARANTINE_TABLE)\` ORDER BY ingested_at DESC LIMIT 20"

logs:          ## recent logs of the daily job
	gcloud logging read 'resource.type="cloud_run_job" AND resource.labels.job_name="$(JOB)"' --limit=20 --format='value(timestamp,jsonPayload.message,textPayload)'

tf-destroy:    ## delete everything Terraform created
	$(TF) destroy
