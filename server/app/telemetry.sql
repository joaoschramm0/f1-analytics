SELECT json_agg(json_build_array(
        round(extract(epoch FROM (t.recorded_at - l.date_start)), 3),
        t.track_position, t.speed, t.gear, t.throttle, t.brake, round(t.rpm)::integer
    ) ORDER BY t.recorded_at)
FROM sessions_laps l
JOIN mart.driver_track_metrics t USING (session_key, driver_number, lap_number)
JOIN core.driver_entries d USING (session_key, driver_number)
WHERE l.total >= 1 AND l.lap_number = $3
    AND t.recorded_at BETWEEN l.date_start AND l.date_start + l.lap_duration * interval '1 second'
    AND t.join_quality = 'matched' AND t.map_match_quality = 'matched'
    AND t.track_position BETWEEN 0 AND 1
    AND t.speed >= 0 AND t.speed < 'Infinity'::double precision
HAVING count(*) >= 2
