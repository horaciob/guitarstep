-- jobs zone: the time zone of who asked, so what a job saves goes to their day and not to the server's

ALTER TABLE jobs ADD COLUMN zone text;
