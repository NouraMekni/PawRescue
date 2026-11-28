from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from accounts.models import User, VeterinaireProfile
from notifications.models import Notification
from notifications.services import notify
from shelters.models import Refuge, RefugeMembership

from .models import (
    Animal,
    AnimalIntakeRequest,
    AnimalPhoto,
    MedicalRecord,
    MedicalEntry,
)


@transaction.atomic
def create_animal(
    *,
    creator,
    validated_data,
):
    intake_refuge = validated_data.pop("intake_refuge", None)
    intake_message = validated_data.pop("intake_message", "")
    if creator.role == User.Role.CITOYEN:
        animal = Animal.objects.create(
            created_by=creator,
            refuge=None,
            status=Animal.Status.OWNED,
            **validated_data,
        )
        if intake_refuge is not None:
            intake_request = AnimalIntakeRequest.objects.create(
                animal=animal,
                refuge=intake_refuge,
                message=intake_message,
            )
            notify(
                recipient=intake_refuge.user,
                type=Notification.Type.OTHER,
                title="Nouvelle demande de prise en charge",
                body=f"Un citoyen demande la prise en charge de {animal.name}.",
                data={
                    "intake_request_id": intake_request.pk,
                    "animal_id": animal.pk,
                },
            )
        return animal

    if creator.role == User.Role.REFUGE:
        try:
            refuge = creator.refuge
        except Refuge.DoesNotExist as error:
            raise ValidationError(
                "Votre compte n'est pas associé à un refuge."
            ) from error
        validated_data.setdefault("is_adoptable", False)
        return Animal.objects.create(
            created_by=creator,
            refuge=refuge,
            status=Animal.Status.IN_SHELTER,
            **validated_data,
        )

    raise ValidationError(
        "Seuls les citoyens et les refuges peuvent ajouter un animal."
    )


@transaction.atomic
def create_intake_request(*, animal, citizen, refuge, message=""):
    animal = Animal.objects.select_for_update().get(pk=animal.pk)
    if animal.created_by_id != citizen.pk or citizen.role != User.Role.CITOYEN:
        raise ValidationError("Vous ne pouvez demander la prise en charge que de votre animal.")
    if animal.refuge_id is not None or animal.status != Animal.Status.OWNED:
        raise ValidationError("Cet animal n'est plus chez un citoyen.")
    if AnimalIntakeRequest.objects.filter(
        animal=animal,
        status=AnimalIntakeRequest.Status.PENDING,
    ).exists():
        raise ValidationError("Une demande de prise en charge est déjà en attente.")
    intake_request = AnimalIntakeRequest.objects.create(
        animal=animal,
        refuge=refuge,
        message=message,
    )
    notify(
        recipient=refuge.user,
        type=Notification.Type.OTHER,
        title="Nouvelle demande de prise en charge",
        body=f"Un citoyen demande la prise en charge de {animal.name}.",
        data={
            "intake_request_id": intake_request.pk,
            "animal_id": animal.pk,
        },
    )
    return intake_request


@transaction.atomic
def decide_intake_request(*, intake_request, reviewer, accepted):
    intake_request = AnimalIntakeRequest.objects.select_for_update(of=("self",)).select_related(
        "animal",
        "refuge__user",
        "animal__created_by",
    ).get(pk=intake_request.pk)
    if reviewer.role != User.Role.REFUGE or intake_request.refuge.user_id != reviewer.pk:
        raise ValidationError("Vous ne pouvez pas traiter cette demande.")
    if intake_request.status != AnimalIntakeRequest.Status.PENDING:
        raise ValidationError("Cette demande n'est plus en attente.")

    animal = Animal.objects.select_for_update().get(pk=intake_request.animal_id)
    intake_request.reviewed_at = timezone.now()
    if accepted:
        animal.refuge = intake_request.refuge
        animal.status = Animal.Status.IN_SHELTER
        animal.is_adoptable = False
        animal.save(
            update_fields=["refuge", "status", "is_adoptable", "updated_at"]
        )
        intake_request.status = AnimalIntakeRequest.Status.ACCEPTED
        title = "Le refuge a accepté la prise en charge"
        body = f"Le refuge {intake_request.refuge.name} a accepté de prendre en charge {animal.name}."
    else:
        intake_request.status = AnimalIntakeRequest.Status.REJECTED
        title = "Le refuge a refusé la prise en charge"
        body = f"Le refuge {intake_request.refuge.name} ne peut pas prendre en charge {animal.name}."
    intake_request.save(update_fields=["status", "reviewed_at"])
    if animal.created_by_id:
        notify(
            recipient=animal.created_by,
            type=Notification.Type.OTHER,
            title=title,
            body=body,
            data={
                "intake_request_id": intake_request.pk,
                "animal_id": animal.pk,
                "status": intake_request.status,
            },
        )

    return intake_request


@transaction.atomic
def update_animal(
    *,
    animal,
    validated_data,
):
    """
    Update an animal.
    """

    for field, value in validated_data.items():
        setattr(
            animal,
            field,
            value,
        )

    animal.save()

    return animal


@transaction.atomic
def delete_animal(
    *,
    animal,
):
    """
    Delete an animal.
    """

    animal.delete()


def animal_queryset():
    """
    Optimized queryset for animals.
    """

    return (
        Animal.objects
        .select_related(
            "refuge",
            "source_report",
            "created_by",
        )
        .prefetch_related(
            "photos",
            "intake_requests__refuge",
        )
    )


def linked_veterinaire_filter(user, prefix="refuge__"):
    """
    Q-style lookups matching shelters where `user` is an active vet member.
    """

    return {
        f"{prefix}memberships__user": user,
        f"{prefix}memberships__member_type": RefugeMembership.MemberType.VETERINAIRE,
        f"{prefix}memberships__status": RefugeMembership.Status.ACTIVE,
    }


def medical_refuge_ids_for_vet(user):
    """
    Ids of the shelters whose medical records this vet may manage:
    empty unless the vet is approved, then every shelter with an active
    vet membership.
    """

    profile = getattr(user, "veterinaire_profile", None)
    if (
        profile is None
        or profile.verification_status
        != VeterinaireProfile.VerificationStatus.APPROVED
    ):
        return set()
    return set(
        Refuge.objects.filter(
            **linked_veterinaire_filter(user, prefix=""),
        ).values_list("pk", flat=True)
    )


def can_manage_medical_record(user, animal, vet_refuge_ids=None):
    """
    Medical records exist only for shelter animals. They are managed by the
    shelter holding the animal, admins, and approved vets with an active
    membership in that shelter.

    `vet_refuge_ids` lets list views pass medical_refuge_ids_for_vet(user)
    once instead of querying for every animal.
    """

    if animal.refuge_id is None:
        return False
    if user.role == User.Role.ADMIN:
        return True
    if user.role == User.Role.REFUGE:
        return animal.refuge.user_id == user.pk
    if user.role == User.Role.VETERINAIRE:
        if vet_refuge_ids is None:
            vet_refuge_ids = medical_refuge_ids_for_vet(user)
        return animal.refuge_id in vet_refuge_ids
    return False


def adoptable_animals_queryset():
    """
    Return animals currently available for adoption.
    """

    return (
        animal_queryset()
        .filter(
            status=Animal.Status.IN_SHELTER,
            is_adoptable=True,
            refuge__isnull=False,
        )
    )


def get_animal_for_adoption(
    *,
    animal_id,
):
    """
    Return an animal that is currently available
    for adoption.
    """

    try:
        return adoptable_animals_queryset().get(
            pk=animal_id
        )
    except Animal.DoesNotExist:
        raise ValidationError(
            "Cet animal n'est pas disponible à l'adoption."
        )


@transaction.atomic
def set_animal_adoptable(
    *,
    animal,
):
    """
    Make an animal available for adoption.
    """

    if animal.refuge is None:
        raise ValidationError(
            "L'animal doit être associé à un refuge."
        )

    if animal.status != Animal.Status.IN_SHELTER:
        raise ValidationError(
            "L'animal doit être dans un refuge "
            "pour être disponible à l'adoption."
        )

    animal.is_adoptable = True

    animal.save(
        update_fields=[
            "is_adoptable",
            "updated_at",
        ]
    )

    return animal


@transaction.atomic
def remove_animal_from_adoption(
    *,
    animal,
):
    """
    Remove an animal from adoption availability.

    Existing pending adoption requests are not
    automatically deleted here.
    """

    animal.is_adoptable = False

    animal.save(
        update_fields=[
            "is_adoptable",
            "updated_at",
        ]
    )

    return animal


@transaction.atomic
def add_animal_photo(
    *,
    animal,
    image,
    is_primary=False,
    order=0,
):
    """
    Add a photo to an animal.
    """

    if is_primary:
        AnimalPhoto.objects.filter(
            animal=animal,
            is_primary=True,
        ).update(
            is_primary=False
        )

    return AnimalPhoto.objects.create(
        animal=animal,
        image=image,
        is_primary=is_primary,
        order=order,
    )


@transaction.atomic
def create_medical_record(
    *,
    animal,
    allergies="",
    shelter_notes="",
    next_appointment=None,
):
    """
    Create the medical record for an animal.
    """

    if MedicalRecord.objects.filter(
        animal=animal
    ).exists():
        raise ValidationError(
            "Cet animal possède déjà un dossier médical."
        )

    return MedicalRecord.objects.create(
        animal=animal,
        allergies=allergies,
        shelter_notes=shelter_notes,
        next_appointment=next_appointment,
    )


@transaction.atomic
def add_medical_entry(
    *,
    medical_record,
    performed_by,
    validated_data,
):
    """
    Add a medical entry to an animal's record.
    """

    return MedicalEntry.objects.create(
        medical_record=medical_record,
        performed_by=performed_by,
        **validated_data,
    )