-- Daily active users per plan, last 30 days
SELECT u.plan,
       date_trunc('day', e.created_at) AS day,
       count(DISTINCT e.user_id) AS dau
FROM events e
JOIN users u ON u.id = e.user_id
WHERE e.created_at > now() - interval '30 days'
  AND e.kind = 'session_start'
GROUP BY 1, 2
ORDER BY 2, 1;
