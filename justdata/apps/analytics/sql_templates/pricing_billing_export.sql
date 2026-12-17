        -- Standard Cloud Billing export columns: service.description,
        -- sku.description, cost, credits (negative amounts), usage_start_time,
        -- project.id. The table name is checked before it is placed here.
        SELECT
            service.description AS service,
            sku.description AS sku,
            SUM(cost) AS cost,
            SUM(IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) AS c), 0)) AS credits
        FROM `{table}`
        WHERE project.id = @project
            AND usage_start_time >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL @days DAY)
        GROUP BY service, sku
