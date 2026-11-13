-- passwords: an account can also sign in with a password (set with `guitarr user password`, make user).
-- Only a scrypt hash is stored. Failed attempts are counted to slow down guessing.

ALTER TABLE users ADD COLUMN password_hash text;
ALTER TABLE users ADD COLUMN failed_logins integer NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN failed_at timestamptz;
