SELECT COALESCE(
    json_agg(
        json_build_object(
            'sessionKey', session_key,
            'type', session_type,
            'name', session_name,
            'dateStart', date_start,
            'circuit', circuit_short_name
        ) ORDER BY date_start, session_key
    ),
    '[]'::json
)
FROM core.sessions
WHERE meeting_key = coalesce($1::bigint, (SELECT meeting_key FROM latest_meeting))
