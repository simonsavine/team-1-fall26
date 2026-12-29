from django.db import migrations, models

import checklists.models


class Migration(migrations.Migration):
    """A list that loses its event no longer opens up to kids who couldn't see that
    event. The new column has a database default, so adding it doesn't rewrite the
    table; the change to `event` is in Python only.

    Lists that lost their event before this migration can't be told apart from lists
    that never had one, so they stay as they are. A parent can tick "Only parents can
    see this list" on them."""

    dependencies = [
        ("checklists", "0005_validate_checks"),
        ("events", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="checklist",
            name="parents_only",
            field=models.BooleanField(
                db_default=False,
                default=False,
                verbose_name="Only parents can see this list",
            ),
        ),
        migrations.AlterField(
            model_name="checklist",
            name="event",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=checklists.models.unlink_from_event,
                related_name="checklists",
                to="events.event",
            ),
        ),
    ]
