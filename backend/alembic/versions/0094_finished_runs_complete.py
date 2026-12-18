"""Mark finished workflow runs complete that were saved as cancelled.

When a contract workflow's last step finished, closing its request called
cancel_runs_for_request, which (the session does not autoflush) still saw the run as
running and saved it as cancelled. A signed request then read "Workflow cancelled" and
"In progress". The code is fixed; this repairs the runs already saved that way.

Only cancel_runs_for_request cancels a run, and only a running or waiting one, so a
cancelled run whose current_index is past its last step can only have come from this bug.

Revision ID: 0094_finished_runs_complete
Revises: 0093_intake_comment
"""
from alembic import op

revision = "0094_finished_runs_complete"
down_revision = "0093_intake_comment"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE workflow_run SET status = 'complete' "
        "WHERE status = 'cancelled' AND current_index >= jsonb_array_length(steps::jsonb)"
    )


def downgrade() -> None:
    # Nothing to undo: putting the wrong "cancelled" back would only restore the bug's damage.
    pass
