# enrich_users.py

Has 2 modes: full and weekly

Full (`--all`) - goes through all users in the database, that is, everyone who has written something,
and updates `hidden` (hidden profile), `last_seen_at` and `created_at`

Weekly (no flag) - goes through all users who visited the forum in the last month (the forum lets you view them).
A month, so that no data is lost if for some reason the run was not started one week.
Then, if the user is in the database, `hidden`, `created_at` and `last_seen_at` are updated.
Users who are not in the database are skipped

Dates:
- `created_at` - the earliest of the profile date, the value already in the database and the user's oldest post
- `last_seen_at` - the latest of the profile date, the value already in the database and the user's newest post

If the profile is hidden, the forum doesn't return the dates, so they come from the posts

Run topic.py first, otherwise new authors are not in the database yet and get skipped

# topic.py

Goes through topics and messages and adds them to the database. Message authors are added to `users` here

By default only changed topics are read (newer `last_posted_at`). It stops after `TOPICS_PAGE_LIST` unchanged topics in a row.
Full pass: `topic_searching(full=True)`

English forum: `python -m forum.topic --forum en`

Full English pass: `python -m forum.topic --forum en --full`

Russian forum: `python -m forum.topic --forum ru` (the default).

Both forums use the same crawler. Topics, messages and message authors are saved
with their source forum; matching external IDs from different forums stay separate.
The first English pass reads the available topic history. Subsequent passes use
the same changed-topic rule as the Russian forum. A full pass disables that stop rule.
This command only collects forum data. It does not enrich profiles or run AI stages.
Failed topics are rolled back and counted; the command exits with code 1 if any failed.

# add_user_manual.py

A script for manually adding users whose account is unavailable, by a link to any of their posts

It was made for the Keofox account: it is unavailable, but the forum doesn't consider it deleted

# api.py

Requests to the forum: timeout, retries, and on 429 it waits as long as the forum asks.
Requests are not too frequent (`minimal_timesleep`), so they are not counted as spam

# dates.py

Converts forum time into a normal datetime for the database

# post_parse.py

Text formatting. The forum returns raw HTML (`cooked`), and the task of this file is to convert it.
It removes quotes and leaves clean text

There is also a function that keeps text and images

It also finds the number of likes
