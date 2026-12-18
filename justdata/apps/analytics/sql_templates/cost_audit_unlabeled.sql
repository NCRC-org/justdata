        -- BigQuery spend with no app label: queries no report run claims. Grouped by day and
        -- the querying service account (an app's own account, never an end user) so a new
        -- source of unmetered spend shows up by name.
        SELECT
            DATE(creation_time) AS day,
            -- A service account is an app's own identity. Anything else is a person, and is not shown.
            IF(user_email LIKE '%gserviceaccount.com', user_email, 'a person (not shown)') AS account,
            COUNT(*) AS jobs,
            IFNULL(SUM(total_bytes_billed), 0) AS billed
        FROM `{project}`.`{region}`.INFORMATION_SCHEMA.JOBS_BY_PROJECT
        WHERE creation_time >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL @days DAY)
            AND job_type = 'QUERY' AND state = 'DONE' AND error_result IS NULL
            AND NOT EXISTS (SELECT 1 FROM UNNEST(labels) WHERE key = 'app')
            -- A job that lost its whole context has no env label either, so it belongs to every view.
            AND (@env = 'all' OR COALESCE((SELECT value FROM UNNEST(labels) WHERE key = 'env' LIMIT 1), 'unlabeled') IN (@env, 'unlabeled'))
        GROUP BY day, account
        HAVING billed > 0
        ORDER BY day DESC, billed DESC
