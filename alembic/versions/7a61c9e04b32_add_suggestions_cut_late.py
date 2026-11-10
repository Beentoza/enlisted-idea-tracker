from alembic import op
import sqlalchemy as sa


revision = "7a61c9e04b32"
down_revision = "fe5ddacb63f9"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "suggestions",
        sa.Column("cut_late", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade():
    op.drop_column("suggestions", "cut_late")
