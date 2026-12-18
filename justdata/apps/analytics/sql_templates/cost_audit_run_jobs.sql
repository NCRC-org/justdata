        -- BigQuery's own record of what each labelled run spent, for the cost audit.
        -- shared/utils/query_context.py puts the run's id in the 'job' label of every job
        -- the run submits, so this sums bytes billed per run exactly.
        SELECT
            (SELECT value FROM UNNEST(labels) WHERE key = 'job' LIMIT 1) AS run_label,
            (SELECT value FROM UNNEST(labels) WHERE key = 'app' LIMIT 1) AS label_app,
            COALESCE((SELECT value FROM UNNEST(labels) WHERE key = 'env' LIMIT 1), 'unlabeled') AS label_env,
            COUNT(*) AS jobs,
            IFNULL(SUM(total_bytes_billed), 0) AS billed,
            MAX(creation_time) AS last_job_at
        FROM `{project}`.`{region}`.INFORMATION_SCHEMA.JOBS_BY_PROJECT
        WHERE creation_time >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL @days DAY)
            AND job_type = 'QUERY' AND state = 'DONE' AND error_result IS NULL
            AND EXISTS (SELECT 1 FROM UNNEST(labels) WHERE key = 'job')
            AND (@env = 'all' OR COALESCE((SELECT value FROM UNNEST(labels) WHERE key = 'env' LIMIT 1), 'unlabeled') = @env)
        GROUP BY run_label, label_app, label_env
