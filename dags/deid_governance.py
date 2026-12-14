"""Nightly governance checks for the de-identification platform.

* audit chain verified (a broken chain pages the data protection officer, it does not self-heal);
* every study spec re-validated: an IRB approval that expired yesterday blocks its releases today;
* Snowflake tags and masking policies regenerated from the catalog and applied, so a column classified
  today is masked in the warehouse tonight.

Releases themselves are not scheduled: each is a human decision, run from the CLI with the requester's
ticket and recorded in the audit log.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.bash import BashOperator

DEFAULT_ARGS = {"owner": "data-platform", "retries": 1, "retry_delay": timedelta(minutes=10)}

with DAG(
    dag_id="deid_governance",
    start_date=datetime(2025, 1, 1),
    schedule="0 2 * * *",
    catchup=False,
    default_args=DEFAULT_ARGS,
    tags=["phi", "governance"],
) as dag:
    verify_audit = BashOperator(task_id="verify_audit_chain", bash_command="deid verify-audit")
    validate_specs = BashOperator(
        task_id="validate_study_specs",
        bash_command='for f in "$DEID_HOME"/studies/*.yaml; do deid validate "$f" || status=1; done; exit ${status:-0}',
    )
    render = BashOperator(task_id="render_governance_sql", bash_command="deid governance-sql > /tmp/governance.sql")
    apply = BashOperator(
        task_id="apply_governance_sql",
        bash_command="snow sql --connection governance --filename /tmp/governance.sql",
    )
    verify_audit >> validate_specs >> render >> apply
