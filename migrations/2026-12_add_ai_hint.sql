-- Run on rpl_activities BEFORE deploying the API that shows hints: it reads this column every time
-- it loads a submission. The previous API ignores it, so it can be added at any time before.
ALTER TABLE activity_submissions
    ADD COLUMN ai_hint TEXT NULL, ALGORITHM=INSTANT;
