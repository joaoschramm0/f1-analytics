WITH meeting_sessions AS (
    SELECT meeting_key, count(*) AS session_count, max(date_start) AS latest_session_start,
        (array_agg(session_key ORDER BY
            CASE
                WHEN session_name = 'Race' THEN 0
                WHEN session_name = 'Sprint' OR session_type = 'Sprint' THEN 1
                WHEN session_type = 'Race' THEN 0
                ELSE 2
            END,
            date_start DESC NULLS LAST, session_key DESC
        ))[1] AS main_session_key
    FROM core.sessions
    GROUP BY meeting_key
), latest_meeting AS (
    SELECT meeting_key, main_session_key
    FROM meeting_sessions
    ORDER BY latest_session_start DESC NULLS LAST, meeting_key DESC
    LIMIT 1
)
