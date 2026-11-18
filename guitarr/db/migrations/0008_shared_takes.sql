-- shared_takes: a student shares one of their recorded takes with a teacher of theirs, with a note; take_comments:
-- what either of them says about it, at a bar or about the whole take. Ending the class deletes them.

CREATE TABLE shared_takes (
    id         bigserial PRIMARY KEY,
    student_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    teacher_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    take       text NOT NULL,                -- the file name in the student's takes folder
    note       text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX shared_takes_pair ON shared_takes (teacher_id, student_id);

CREATE TABLE take_comments (
    id         bigserial PRIMARY KEY,
    shared_id  bigint NOT NULL REFERENCES shared_takes (id) ON DELETE CASCADE,
    author_id  uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    bar        integer,                       -- null: about the whole take
    text       text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX take_comments_shared ON take_comments (shared_id, id);
