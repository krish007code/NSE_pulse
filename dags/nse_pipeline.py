from datetime import timedelta

from airflow.decorators import dag, task
from airflow.operators.bash import BashOperator
import pendulum


DBT_PROJECT_DIR = "/opt/airflow/dbt_project/nse_pulse_dbt"
DBT_COMMAND = (
    "/opt/airflow/dbt-venv/bin/dbt {action} "
    f"--project-dir {DBT_PROJECT_DIR} --profiles-dir {DBT_PROJECT_DIR}"
)
DBT_ENV = {
    "DBT_TARGET_PATH": "/tmp/nse-pulse-dbt/target",
    "DBT_LOG_PATH": "/tmp/nse-pulse-dbt/logs",
}


def log_task_failure(context):
    task_instance = context["ti"]
    task_instance.log.error(
        "NSE Pulse task failed: dag=%s task=%s run=%s. Review the task log.",
        task_instance.dag_id,
        task_instance.task_id,
        task_instance.run_id,
    )


@dag(
    schedule="@daily",
    start_date=pendulum.datetime(2026, 6, 1, tz="UTC"),
    catchup=False,
    max_active_runs=1,
    default_args={
        "retries": 2,
        "retry_delay": timedelta(minutes=5),
        "on_failure_callback": log_task_failure,
    },
    tags=["nse-pulse"],
)
def nse_pipeline():
    @task
    def upload():
        import sys

        sys.path.append("/opt/airflow/scripts")
        from upload_minio import daily

        return daily()

    @task
    def load(object_name):
        import sys

        sys.path.append("/opt/airflow/scripts")
        from load_clickhouse import everyday

        everyday(object_name)

    dbt_run = BashOperator(
        task_id="dbt_run",
        bash_command=DBT_COMMAND.format(action="run"),
        env=DBT_ENV,
        append_env=True,
    )
    dbt_test = BashOperator(
        task_id="dbt_test",
        bash_command=DBT_COMMAND.format(action="test"),
        env=DBT_ENV,
        append_env=True,
    )

    load(upload()) >> dbt_run >> dbt_test


nse_pipeline()
