from sqlalchemy import Column, Date, Integer, MetaData, Table

# Materialized view created in migration c41d7e9a5b20, mapped read-only for queries.
# It has its own MetaData on purpose: Base.metadata is what alembic autogenerate compares,
# and it would see this as a missing table and propose CREATE TABLE over the view.
user_month_stats = Table(
    "user_month_stats",
    MetaData(),
    Column("user_id", Integer, primary_key=True),
    Column("month", Date, primary_key=True), # first day of the month, UTC like the forum chart
    Column("posts", Integer),
    Column("topics", Integer), # every category, the lounge (49) included
    Column("kind_posts", Integer), # posts.tag friendly + deescalate
    Column("tagged_posts", Integer), # all posts with a tag, the denominator for kind_posts
    Column("replies", Integer), # posts with post_number > 1
    Column("reply_likes", Integer), # likes on those replies
    Column("likes", Integer), # likes on every post, the opening one included
)
