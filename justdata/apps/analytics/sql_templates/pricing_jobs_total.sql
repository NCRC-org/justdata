        -- Every finished query job in the project, labels first. The env label
        -- is set by shared/utils/query_context.py; jobs without one are 'unlabeled'.
        WITH jobs AS (
            SELECT
                total_bytes_billed,
                (SELECT value FROM UNNEST(labels) WHERE key = 'app' LIMIT 1) AS label_app,
                COALESCE((SELECT value FROM UNNEST(labels) WHERE key = 'env' LIMIT 1), 'unlabeled') AS env_label
            FROM `{project}`.`{region}`.INFORMATION_SCHEMA.JOBS_BY_PROJECT
            WHERE creation_time >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL @days DAY)
                AND job_type = 'QUERY' AND state = 'DONE' AND error_result IS NULL
        )
        SELECT
            COUNT(*) AS jobs,
            IFNULL(SUM(total_bytes_billed), 0) AS billed,
            IFNULL(SUM(IF(label_app IS NOT NULL, total_bytes_billed, 0)), 0) AS labeled_billed
        FROM jobs
        WHERE @env = 'all' OR env_label = @env
