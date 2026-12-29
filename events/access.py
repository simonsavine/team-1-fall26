from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db.models import Exists, F, OuterRef, Q
from django.shortcuts import get_object_or_404

from accounts.models import Membership, Workspace

from .models import Event


def family_workspaces(user, *, caregivers_only=False):
    if not user.is_authenticated or not user.is_active:
        return Workspace.objects.none()

    membership = Q(
        memberships__user=user,
        memberships__accepted_at__isnull=False,
    )
    if caregivers_only:
        membership &= Q(memberships__role=Membership.Role.PARENT)

    return Workspace.objects.filter(Q(primary_admin=user) | membership).distinct()


def is_caregiver(user, workspace):
    """True for the primary admin and the parents of this family."""
    return (
        family_workspaces(user, caregivers_only=True).filter(pk=workspace.pk).exists()
    )


def caregiver_workspace_or_deny(user, workspace_id):
    """The family a parent manages, for a page only parents may use.

    A family the user isn't in answers 404, so its existence stays hidden. A family
    the user belongs to but can't manage (a kid's) answers 403, so the kid reads
    "no access" rather than a broken link (#192).
    """
    workspace = get_object_or_404(family_workspaces(user), pk=workspace_id)
    if not is_caregiver(user, workspace):
        raise PermissionDenied("Only parents can do this.")
    return workspace


def manageable_event_or_deny(user, pk, events=None):
    """An event a parent may change, from `events` (default: every event).

    A family event the user can see but isn't a parent for (a kid's) answers 403, so
    the kid reads "no access" rather than a broken link (#192). Anything else they
    can't change answers 404: an event they can't see, so its existence stays hidden,
    or one that isn't a family event at all.
    """
    events = Event.objects.all() if events is None else events
    caregiver = family_workspaces(user, caregivers_only=True)
    if (
        family_events(user).filter(pk=pk, workspace__isnull=False).exists()
        and not Event.objects.filter(pk=pk, workspace__in=caregiver).exists()
    ):
        raise PermissionDenied("Only parents can change this plan.")
    return get_object_or_404(events.filter(workspace__in=caregiver), pk=pk)


def kid_workspaces(user):
    """The families this person is a kid in."""
    return Workspace.objects.filter(
        memberships__user=user,
        memberships__role=Membership.Role.KID,
        memberships__accepted_at__isnull=False,
    ).exclude(primary_admin=user)


def events_hidden_from_a_kid(event_ids):
    """The ids among these family plans that at least one kid can't open (the rules of
    family_events below). A plan for named people counts even in a family with no kids
    yet, because one may join later."""
    events = list(
        Event.objects.filter(pk__in=event_ids, workspace__isnull=False).only(
            "pk", "workspace_id", "source", "private_after_removal"
        )
    )
    going, kids = {}, {}
    for event_id, user_id in Event.participants.through.objects.filter(
        event_id__in=[event.pk for event in events]
    ).values_list("event_id", "user_id"):
        going.setdefault(event_id, set()).add(user_id)
    for workspace_id, user_id in (
        Membership.objects.filter(
            workspace_id__in={event.workspace_id for event in events},
            role=Membership.Role.KID,
            accepted_at__isnull=False,
        )
        .exclude(user_id=F("workspace__primary_admin_id"))
        .values_list("workspace_id", "user_id")
    ):
        kids.setdefault(workspace_id, set()).add(user_id)

    def every_kid_sees(event):
        people = going.get(event.pk)
        if not people:
            return (
                event.source != Event.Source.GOOGLE and not event.private_after_removal
            )
        family_kids = kids.get(event.workspace_id)
        return bool(family_kids) and family_kids <= people

    return {event.pk for event in events if not every_kid_sees(event)}


def family_events(user):
    if not user.is_authenticated or not user.is_active:
        return Event.objects.none()

    events = Event.objects.filter(
        Q(workspace__in=family_workspaces(user))
        | Q(workspace__isnull=True, created_by=user)
    )

    # Kids see their own plans and whole-family ones, not what the parents have on.
    kid_in = kid_workspaces(user)
    if not kid_in.exists():
        return events

    attendance = Event.participants.through.objects
    # Correlated EXISTS checks, so the planner uses the event_id index per row and
    # never builds the whole attendance table in memory (a NOT IN over it took seconds
    # at 400,000 rows).
    involves_kid = Exists(attendance.filter(event_id=OuterRef("pk"), user=user))
    has_participants = Exists(attendance.filter(event_id=OuterRef("pk")))
    # No participants means the whole family, except a Google import, which belongs
    # to the account it came from (the same rule the week and day lanes use), and a
    # plan whose people were all removed, which only parents still see.
    whole_family = (
        ~has_participants
        & ~Q(private_after_removal=True)
        & ~(Q(source=Event.Source.GOOGLE) & ~Q(created_by=user))
    )
    return events.exclude(Q(workspace__in=kid_in) & ~(involves_kid | whole_family))


def event_drivers(workspace):
    if workspace is None:
        return get_user_model().objects.none()

    return (
        get_user_model()
        .objects.filter(is_active=True)
        .filter(
            Q(pk=workspace.primary_admin_id)
            | Q(
                memberships__workspace=workspace,
                memberships__role=Membership.Role.PARENT,
                memberships__accepted_at__isnull=False,
            )
        )
        .distinct()
        .order_by("username", "pk")
    )


def event_participants(workspace):
    if workspace is None:
        return get_user_model().objects.none()

    return (
        get_user_model()
        .objects.filter(is_active=True)
        .filter(
            Q(pk=workspace.primary_admin_id)
            | Q(
                memberships__workspace=workspace, memberships__accepted_at__isnull=False
            )
        )
        .distinct()
        .order_by("username", "pk")
    )
