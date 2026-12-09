SELECT coalesce(json_agg(json_build_object(
    'meetingKey', m.meeting_key,
    'year', m.year,
    'name', m.meeting_name,
    'officialName', m.meeting_official_name,
    'location', m.location,
    'country', m.country_name,
    'circuit', m.circuit_short_name,
    'dateStart', m.date_start,
    'dateEnd', m.date_end,
    'sessionCount', s.session_count,
    'raceSessionKey', s.main_session_key,
    'hasSprint', s.sprint_session_key IS NOT NULL,
    'sprintSessionKey', s.sprint_session_key
) ORDER BY coalesce(m.date_start, s.latest_session_start) DESC NULLS LAST, m.meeting_key DESC), '[]'::json)
FROM core.meetings m
JOIN meeting_sessions s USING (meeting_key)
WHERE ($1::integer IS NULL OR m.year = $1)
