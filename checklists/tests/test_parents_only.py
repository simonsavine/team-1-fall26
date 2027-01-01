"""A checklist never opens up to kids because it lost its event."""

from django.urls import reverse

from accounts.services import remove_member
from calendars.models import CalendarConnection
from events.models import Event

from ..models import Checklist, ChecklistItem
from .test_hardening import HardeningBase


class ParentsOnlyBase(HardeningBase):
    def linked(self, event, title="Gift ideas"):
        return Checklist.objects.create(
            title=title,
            workspace=self.workspace,
            created_by=self.parent,
            event=event,
        )

    def google_event(self, owner, **kwargs):
        connection, _ = CalendarConnection.objects.get_or_create(
            user=owner, provider="google", defaults={"workspace": self.workspace}
        )
        return self.event(
            created_by=owner,
            source=Event.Source.GOOGLE,
            calendar_connection=connection,
            external_id=f"ext-{Event.objects.count()}",
            **kwargs,
        )

    def kid_status(self, checklist):
        self.client.force_login(self.kid)
        url = reverse("checklists:detail", args=[checklist.pk])
        return self.client.get(url).status_code

    def assertPrivate(self, checklist):
        checklist.refresh_from_db()
        self.assertIsNone(checklist.event_id)
        self.assertTrue(checklist.parents_only)
        self.assertEqual(self.kid_status(checklist), 404)
        page = self.client.get(reverse("checklists:list", args=[self.workspace.pk]))
        self.assertNotContains(page, reverse("checklists:detail", args=[checklist.pk]))


class LostEventTests(ParentsOnlyBase):
    def test_deleting_a_parents_event_keeps_its_list_from_kids(self):
        event = self.event()
        event.participants.set([self.parent, self.parent2])
        checklist = self.linked(event)
        item = ChecklistItem.objects.create(checklist=checklist, description="Ring")
        version = checklist.version
        self.assertEqual(self.kid_status(checklist), 404)

        self.client.force_login(self.parent)
        self.client.post(
            reverse("events:delete", args=[event.pk]), {"action": "delete"}
        )

        self.assertFalse(Event.objects.filter(pk=event.pk).exists())
        self.assertPrivate(checklist)
        self.assertGreater(checklist.version, version)
        for name, data in (
            ("item_toggle", {}),
            ("item_edit", {"description": "x"}),
            ("item_delete", {}),
        ):
            url = reverse(f"checklists:{name}", args=[item.pk])
            self.assertEqual(self.client.post(url, data).status_code, 404, name)
        url = reverse("checklists:item_add", args=[checklist.pk])
        self.assertEqual(self.client.post(url, {"description": "x"}).status_code, 404)

        self.client.force_login(self.parent2)
        page = self.client.get(reverse("checklists:detail", args=[checklist.pk]))
        self.assertContains(page, "Only parents can see this list")

    def test_a_list_every_kid_could_see_stays_open(self):
        whole_family = self.event(title="Picnic")
        kids_own = self.event(title="Soccer")
        kids_own.participants.set([self.kid])
        lists = [self.linked(whole_family, "Food"), self.linked(kids_own, "Kit")]

        whole_family.delete()
        kids_own.delete()

        for checklist in lists:
            checklist.refresh_from_db()
            self.assertFalse(checklist.parents_only)
            self.assertEqual(self.kid_status(checklist), 200)

    def test_bulk_delete_sorts_private_and_open_lists(self):
        private = self.event()
        private.participants.set([self.parent])
        hidden, shown = self.linked(private, "Hidden"), self.linked(
            self.event(), "Open"
        )

        Event.objects.filter(workspace=self.workspace).delete()

        self.assertPrivate(hidden)
        self.assertEqual(self.kid_status(shown), 200)

    def test_a_removed_google_event_keeps_its_list_from_kids(self):
        event = self.google_event(self.parent)
        checklist = self.linked(event)

        # What the import runs when Google no longer lists an event.
        event.calendar_connection.events.filter(pk=event.pk).delete()

        self.assertPrivate(checklist)

    def test_disconnecting_google_keeps_the_lists_from_kids(self):
        event = self.google_event(self.parent)
        checklist = self.linked(event)

        event.calendar_connection.delete()

        self.assertPrivate(checklist)

    def test_removing_a_parent_keeps_lists_on_their_google_events_from_kids(self):
        checklist = self.linked(self.google_event(self.parent2))
        membership = self.workspace.memberships.get(user=self.parent2)

        remove_member(
            workspace=self.workspace,
            removed_by=self.parent,
            membership_id=membership.pk,
        )

        self.assertPrivate(checklist)

    def test_a_plan_kept_after_its_person_left_stays_private(self):
        event = self.event(private_after_removal=True)
        checklist = self.linked(event)

        event.delete()

        self.assertPrivate(checklist)


class EditTests(ParentsOnlyBase):
    def edit(self, user, checklist, **data):
        self.client.force_login(user)
        url = reverse("checklists:edit", args=[checklist.pk])
        page = self.client.get(url)
        form = page.context["form"]
        posted = {
            "title": checklist.title,
            "event": form["event"].value() or "",
            "version": form["version"].value(),
            **data,
        }
        # A menu can only send back a choice it shows.
        choices = {str(value) for value, _ in form.fields["event"].choices}
        if str(posted["event"]) not in choices:
            posted["event"] = ""
        return self.client.post(url, posted, follow=True)

    def test_another_parent_renaming_a_list_keeps_its_google_event(self):
        event = self.google_event(self.parent)
        checklist = self.linked(event)

        self.edit(self.parent2, checklist, title="Better name")

        checklist.refresh_from_db()
        self.assertEqual(checklist.title, "Better name")
        self.assertEqual(checklist.event_id, event.pk)
        self.assertEqual(self.kid_status(checklist), 404)

    def test_other_google_events_are_still_not_offered(self):
        checklist = self.linked(self.google_event(self.parent))
        other = self.google_event(self.parent, title="Dentist")
        self.client.force_login(self.parent2)

        page = self.client.get(reverse("checklists:edit", args=[checklist.pk]))

        self.assertNotIn(other, page.context["form"].fields["event"].queryset)

    def test_unlinking_a_private_event_keeps_the_list_private_and_says_so(self):
        event = self.event()
        event.participants.set([self.parent])
        checklist = self.linked(event)

        response = self.edit(self.parent, checklist, event="")

        self.assertContains(response, "only parents can see this")
        self.assertPrivate(checklist)

    def test_a_parent_can_open_the_list_again(self):
        checklist = self.linked(None)
        checklist.parents_only = True
        checklist.save()
        self.assertEqual(self.kid_status(checklist), 404)

        self.edit(self.parent, checklist)

        checklist.refresh_from_db()
        self.assertFalse(checklist.parents_only)
        self.assertEqual(self.kid_status(checklist), 200)

    def test_an_old_edit_page_cannot_open_a_list_that_became_private(self):
        event = self.event()
        event.participants.set([self.parent])
        checklist = self.linked(event)
        old_version = checklist.version
        event.delete()

        self.client.force_login(self.parent2)
        response = self.client.post(
            reverse("checklists:edit", args=[checklist.pk]),
            {"title": "Renamed", "event": "", "version": old_version},
        )

        self.assertEqual(response.status_code, 409)
        self.assertPrivate(checklist)

    def test_a_parent_can_make_a_list_private(self):
        self.edit(self.parent, self.checklist, parents_only="on")

        self.assertPrivate(self.checklist)

    def test_the_box_is_laid_out_like_the_event_forms_checkboxes(self):
        self.client.force_login(self.parent)
        page = self.client.get(reverse("checklists:edit", args=[self.checklist.pk]))

        # paint.css styles ".check label"; a label that is itself ".check" misses it.
        self.assertContains(
            page,
            '<div class="check">'
            '<input type="checkbox" name="parents_only" id="id_parents_only">'
            '<label for="id_parents_only">Only parents can see this list</label>'
            "</div>",
            html=True,
        )
