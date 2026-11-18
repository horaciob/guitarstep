-- auth_attempts: sign-in links asked for and wrong passwords, by the address they came from, so that one
-- address can't send links to many emails or guess the passwords of many accounts. Kept a day.

CREATE TABLE auth_attempts (
    id   bigserial PRIMARY KEY,
    ip   text NOT NULL,
    kind text NOT NULL,                      -- 'link' | 'password'
    at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX auth_attempts_ip ON auth_attempts (ip, kind, at);
