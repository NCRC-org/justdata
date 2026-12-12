        SELECT
            timestamp, app_name, user_type,
            TO_JSON_STRING(parameters_json) AS parameters,
            response_time_ms, bigquery_cost_usd, ai_cost_usd,
            cache_hit, error_message, job_id
        FROM `justdata-ncrc.{dataset}.usage_log`
        WHERE timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL @days DAY)
            AND app_name IN UNNEST(@apps)
            AND cache_hit IS NOT TRUE
        ORDER BY timestamp DESC
        LIMIT 20000
