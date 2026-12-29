import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from syncmily.locking import VersionedModel
from syncmily import constraints
from syncmily.safety import CleanCharField, CleanTextQuerySet
from syncmily.text import clean_visible_text

# The shared normalizer, under the name the checklist forms already use.
clean_text = clean_visible_text
DUPLICATE_TITLE_ERROR = "A checklist with this name already exists in this family."


def unlink_from_event(collector, field, sub_objs, using):
    """on_delete for Checklist.event. The list outlives its event, but losing the link
    must not show it to a kid who couldn't see that event: such a list becomes
    parents-only. This runs for every way an event goes (the delete page, a Google
    import, a disconnected calendar, a member who leaves), before anything is deleted.
    """
    from events.access import events_hidden_from_a_kid

    models.SET_NULL(collector, field, sub_objs, using)
    events = dict(sub_objs.values_list("pk", "event_id"))
    hidden = events_hidden_from_a_kid(set(events.values()))
    private = [
        checklist for checklist in sub_objs if events.get(checklist.pk) in hidden
    ]
    if private:
        collector.add_field_update(
            Checklist._meta.get_field("parents_only"), True, private
        )
        # An edit page opened before this must not switch it back unseen.
        collector.add_field_update(
            Checklist._meta.get_field("version"), models.F("version") + 1, private
        )


class Checklist(VersionedModel):
    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )

    workspace = models.ForeignKey(
        "accounts.Workspace",
        on_delete=models.CASCADE,
        related_name="checklists",
    )

    event = models.ForeignKey(
        "events.Event",
        on_delete=unlink_from_event,
        null=True,
        blank=True,
        related_name="checklists",
    )

    # Kids never see the list, whatever it is linked to. Parents choose it on the form;
    # it is also set when a list loses an event that some kid couldn't see.
    parents_only = models.BooleanField(
        "Only parents can see this list", default=False, db_default=False
    )

    title = CleanCharField(max_length=150, policy="TITLE")

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_checklists",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = CleanTextQuerySet.as_manager()

    class Meta:
        constraints = [
            constraints.not_blank("checklist", "title"),
            constraints.clean_text("checklist", "title"),
        ]

    def clean(self):
        super().clean()

        raw_title = self.title
        self.title = clean_text(raw_title)
        errors = {}

        # A blank title already failed the field check; don't report it twice.
        if raw_title and not self.title:
            errors["title"] = "Checklist title cannot be empty."

        if self.event_id and self.workspace_id:
            from events.models import Event

            if not Event.objects.filter(
                pk=self.event_id,
                workspace_id=self.workspace_id,
            ).exists():
                errors["event"] = "The event must belong to this workspace."

        if self.workspace_id and self.title and "title" not in errors:
            existing_title = None
            if not self._state.adding and self.pk:
                existing_title = (
                    Checklist.objects.filter(pk=self.pk)
                    .values_list("title", flat=True)
                    .first()
                )
            if (
                existing_title is None
                or existing_title.casefold() != self.title.casefold()
            ):
                conflict = Checklist.objects.filter(
                    workspace_id=self.workspace_id,
                    title__iexact=self.title,
                )
                if self.pk:
                    conflict = conflict.exclude(pk=self.pk)
                if conflict.exists():
                    errors["title"] = DUPLICATE_TITLE_ERROR

        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.title


class ChecklistItem(VersionedModel):
    checklist = models.ForeignKey(
        Checklist,
        on_delete=models.CASCADE,
        related_name="items",
    )

    description = CleanCharField(max_length=255, policy="TITLE")

    is_completed = models.BooleanField(default=False)

    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="completed_checklist_items",
    )

    completed_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    position = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    objects = CleanTextQuerySet.as_manager()

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            constraints.not_blank("checklistitem", "description"),
            constraints.clean_text("checklistitem", "description"),
        ]

    def __str__(self):
        return self.description
