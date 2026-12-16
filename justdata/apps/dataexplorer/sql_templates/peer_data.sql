        SELECT 
            CAST(c.cbsa_code AS STRING) as cbsa_code,
            c.CBSA as cbsa_name,
            h.activity_year as year,
            MAX(l.respondent_name) as lender_name,
            h.lei,
            COUNT(*) as applications
        FROM `{PROJECT_ID}.shared.de_hmda` h
        -- geoid5 already holds the Connecticut planning region. Old county rows
        -- (09001 to 09015) in cbsa_to_county are excluded so they never match.
        LEFT JOIN `{PROJECT_ID}.shared.cbsa_to_county` c
            ON h.geoid5 = CAST(c.geoid5 AS STRING)
            AND NOT (c.geoid5 BETWEEN '09001' AND '09015')
        LEFT JOIN `{PROJECT_ID}.lendsight.lenders18` l
            ON h.lei = l.lei
        WHERE CAST(c.geoid5 AS STRING) IN ('{counties_list}')
          AND h.lei IN ('{peer_leis_str}')
          AND h.activity_year IN ({years_int_str})
          AND {action_taken_clause}
          AND {occupancy_clause}
          AND {total_units_clause}
          AND {construction_clause}
          AND {loan_type_clause}
          AND {reverse_clause}
          AND {lien_clause}
          AND {purpose_clause}
          AND c.cbsa_code IS NOT NULL
          AND c.CBSA IS NOT NULL
        GROUP BY cbsa_code, cbsa_name, year, h.lei
        ORDER BY cbsa_name, year, lender_name
