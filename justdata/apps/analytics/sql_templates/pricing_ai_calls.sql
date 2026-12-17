        -- One row per distinct call. The per-call table held every call from
        -- 2026-12-11 more than once (a flush wrote the same buffer twice), so
        -- history is deduplicated here on the call's own fields.
        SELECT
            DATE(TIMESTAMP(timestamp)) AS day,
            model,
            LOWER(COALESCE(NULLIF(app_name, ''), 'unknown')) AS app_name,
            COALESCE(NULLIF(report_type, ''), 'unknown') AS report_type,
            COUNT(*) AS calls,
            SUM(input_tokens) AS input_tokens,
            SUM(output_tokens) AS output_tokens,
            SUM(total_cost_usd) AS cost_usd
        FROM (
            SELECT DISTINCT timestamp, model, input_tokens, output_tokens,
                            app_name, report_type, total_cost_usd
            FROM `justdata-ncrc.firebase_analytics.ai_usage`
            WHERE TIMESTAMP(timestamp) >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL @days DAY)
        )
        GROUP BY day, model, app_name, report_type
