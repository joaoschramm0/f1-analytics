WITH meeting_sessions AS (
    SELECT s.meeting_key, count(*) AS session_count, max(s.date_start) AS latest_session_start,
        (array_agg(s.session_key ORDER BY s.date_start DESC NULLS LAST, s.session_key DESC)
            FILTER (WHERE s.session_name = 'Sprint' OR s.session_type = 'Sprint'))[1] AS sprint_session_key,
        (array_agg(s.session_key ORDER BY
            CASE
                WHEN s.session_name = 'Race' THEN 0
                WHEN s.session_name = 'Sprint' OR s.session_type = 'Sprint' THEN 1
                WHEN s.session_type = 'Race' THEN 0
                ELSE 2
            END,
            s.date_start DESC NULLS LAST, s.session_key DESC
        ))[1] AS main_session_key
    FROM core.sessions s
    LEFT JOIN core.meetings m ON m.meeting_key = s.meeting_key
    WHERE coalesce(m.meeting_name, '') NOT ILIKE '%Testing%'
    GROUP BY s.meeting_key
), latest_meeting AS (
    SELECT meeting_key, main_session_key
    FROM meeting_sessions
    ORDER BY latest_session_start DESC NULLS LAST, meeting_key DESC
    LIMIT 1
)
