        -- Runs for the cost audit: only the columns the audit needs. No user id, email,
        -- IP address or browser string is selected.
        SELECT
            timestamp, app_name, job_id, cache_hit, error_message,
            bigquery_cost_usd, ai_cost_usd, total_cost_usd,
            TO_JSON_STRING(parameters_json) AS parameters
        FROM `justdata-ncrc.{dataset}.usage_log`
        WHERE timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL @days DAY)
            AND cache_hit IS NOT TRUE
            AND job_id IS NOT NULL
        ORDER BY timestamp DESC
        LIMIT 20000
