-- jobs seen: a running job's worker says it's there every minute, so a job whose worker died is tried again in
-- minutes, and one that takes long isn't run twice (see guitarr/jobs.py)

ALTER TABLE jobs ADD COLUMN seen_at timestamptz;
