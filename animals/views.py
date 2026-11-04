from django.db.models import Q
from django.shortcuts import get_object_or_404

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import User
from accounts.permissions import IsRefuge, IsVeterinaire

from .models import Animal, AnimalIntakeRequest

from .serializers import (
    AnimalListSerializer,
    AnimalDetailSerializer,
    AnimalCreateSerializer,
    AnimalIntakeRequestCreateSerializer,
    AnimalIntakeRequestSerializer,
    AnimalUpdateSerializer,
    AnimalPhotoSerializer,
    MedicalRecordSerializer,
    MedicalEntrySerializer,
)

from .services import (
    animal_queryset,
    adoptable_animals_queryset,
    create_animal,
    create_intake_request,
    decide_intake_request,
    update_animal,
    delete_animal,
    set_animal_adoptable,
    remove_animal_from_adoption,
    add_animal_photo,
    create_medical_record,
    add_medical_entry,
)


def visible_animals(user):
    queryset = animal_queryset()
    if user.role == User.Role.ADMIN:
        return queryset
    filters = Q(
        is_adoptable=True,
        status=Animal.Status.IN_SHELTER,
    )
    if user.role == User.Role.CITOYEN:
        filters |= Q(created_by=user)
    elif user.role == User.Role.REFUGE:
        filters |= Q(refuge__user=user)
    return queryset.filter(filters).distinct()


def can_manage_animal(user, animal):
    if user.role == User.Role.ADMIN:
        return True
    if user.role == User.Role.CITOYEN:
        return animal.created_by_id == user.pk and animal.refuge_id is None
    if user.role == User.Role.REFUGE:
        return animal.refuge_id is not None and animal.refuge.user_id == user.pk
    return False


class AnimalListCreateView(APIView):
    """
    GET:
        Return adoptable animals plus the current user's own animals.

    POST:
        Citizens register an owned animal; refuges register an animal to their refuge.
    """

    permission_classes = [
        IsAuthenticated,
    ]

    def get(self, request):

        queryset = visible_animals(request.user)

        serializer = AnimalListSerializer(
            queryset,
            many=True,
            context={
                "request": request,
            },
        )

        return Response(
            serializer.data,
            status=status.HTTP_200_OK,
        )

    def post(self, request):
        if request.user.role not in (User.Role.CITOYEN, User.Role.REFUGE):
            return Response(
                {"detail": "Seuls les citoyens et les refuges peuvent ajouter un animal."},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = AnimalCreateSerializer(
            data=request.data,
            context={
                "request": request,
            },
        )

        serializer.is_valid(
            raise_exception=True
        )

        animal = create_animal(
            creator=request.user,
            validated_data=serializer.validated_data,
        )

        animal = animal_queryset().get(
            pk=animal.pk
        )

        response_serializer = AnimalDetailSerializer(
            animal,
            context={
                "request": request,
            },
        )

        return Response(
            response_serializer.data,
            status=status.HTTP_201_CREATED,
        )


class AnimalIntakeRequestListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.user.role == User.Role.CITOYEN:
            queryset = AnimalIntakeRequest.objects.filter(
                animal__created_by=request.user
            )
        elif request.user.role == User.Role.REFUGE:
            queryset = AnimalIntakeRequest.objects.filter(
                refuge__user=request.user
            )
        elif request.user.role == User.Role.ADMIN:
            queryset = AnimalIntakeRequest.objects.all()
        else:
            return Response(
                {"detail": "Vous ne pouvez pas consulter ces demandes."},
                status=status.HTTP_403_FORBIDDEN,
            )
        queryset = queryset.select_related(
            "animal",
            "animal__created_by",
            "refuge",
        ).prefetch_related(
            "animal__photos",
            "animal__intake_requests__refuge",
        )
        return Response(
            AnimalIntakeRequestSerializer(
                queryset,
                many=True,
                context={"request": request},
            ).data
        )

    def post(self, request):
        serializer = AnimalIntakeRequestCreateSerializer(
            data=request.data,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        intake_request = create_intake_request(
            animal=serializer.validated_data["animal"],
            citizen=request.user,
            refuge=serializer.validated_data["refuge"],
            message=serializer.validated_data.get("message", ""),
        )
        return Response(
            AnimalIntakeRequestSerializer(
                intake_request,
                context={"request": request},
            ).data,
            status=status.HTTP_201_CREATED,
        )


class AnimalIntakeRequestDecisionView(APIView):
    permission_classes = [IsAuthenticated, IsRefuge]

    def post(self, request, pk, action):
        if action not in ("accept", "reject"):
            return Response(
                {"detail": "Action invalide."},
                status=status.HTTP_404_NOT_FOUND,
            )
        intake_request = get_object_or_404(
            AnimalIntakeRequest.objects.select_related("refuge"),
            pk=pk,
            refuge__user=request.user,
        )
        intake_request = decide_intake_request(
            intake_request=intake_request,
            reviewer=request.user,
            accepted=action == "accept",
        )
        return Response(
            AnimalIntakeRequestSerializer(
                intake_request,
                context={"request": request},
            ).data,
            status=status.HTTP_200_OK,
        )


class AdoptableAnimalListView(APIView):
    """
    GET:
        Return animals currently available
        for adoption.
    """

    permission_classes = [
        IsAuthenticated,
    ]

    def get(self, request):

        queryset = adoptable_animals_queryset()

        serializer = AnimalListSerializer(
            queryset,
            many=True,
            context={
                "request": request,
            },
        )

        return Response(
            serializer.data,
            status=status.HTTP_200_OK,
        )


class AnimalDetailView(APIView):
    """
    GET:
        Any authenticated user can view an animal.

    PUT/PATCH:
        The citizen who registered an unassigned animal or its refuge can update it.

    DELETE:
        The registering citizen or responsible refuge can delete it.
    """

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated()]

        if self.request.method in ["PUT", "PATCH", "DELETE"]:
            return [IsAuthenticated()]

        return [IsAuthenticated()]

    def get_object(self, pk):
        return get_object_or_404(
            visible_animals(self.request.user),
            pk=pk,
        )

    def get(self, request, pk):
        animal = self.get_object(pk)

        serializer = AnimalDetailSerializer(
            animal,
            context={
                "request": request,
            },
        )

        return Response(
            serializer.data,
            status=status.HTTP_200_OK,
        )

    def put(self, request, pk):
        animal = self.get_object(pk)
        if not can_manage_animal(request.user, animal):
            return Response({"detail": "Vous ne pouvez pas modifier cet animal."}, status=403)
        if request.user.role == User.Role.CITOYEN and (
            "status" in request.data or "is_adoptable" in request.data
        ):
            return Response(
                {"detail": "Un citoyen ne peut pas modifier le statut d'adoption."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = AnimalUpdateSerializer(
            animal,
            data=request.data,
            context={
                "request": request,
            },
        )

        serializer.is_valid(raise_exception=True)

        animal = update_animal(
            animal=animal,
            validated_data=serializer.validated_data,
        )

        animal = animal_queryset().get(
            pk=animal.pk
        )

        response_serializer = AnimalDetailSerializer(
            animal,
            context={
                "request": request,
            },
        )

        return Response(
            response_serializer.data,
            status=status.HTTP_200_OK,
        )

    def patch(self, request, pk):
        animal = self.get_object(pk)
        if not can_manage_animal(request.user, animal):
            return Response({"detail": "Vous ne pouvez pas modifier cet animal."}, status=403)
        if request.user.role == User.Role.CITOYEN and (
            "status" in request.data or "is_adoptable" in request.data
        ):
            return Response(
                {"detail": "Un citoyen ne peut pas modifier le statut d'adoption."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = AnimalUpdateSerializer(
            animal,
            data=request.data,
            partial=True,
            context={
                "request": request,
            },
        )

        serializer.is_valid(raise_exception=True)

        animal = update_animal(
            animal=animal,
            validated_data=serializer.validated_data,
        )

        animal = animal_queryset().get(
            pk=animal.pk
        )

        response_serializer = AnimalDetailSerializer(
            animal,
            context={
                "request": request,
            },
        )

        return Response(
            response_serializer.data,
            status=status.HTTP_200_OK,
        )

    def delete(self, request, pk):
        animal = self.get_object(pk)
        if not can_manage_animal(request.user, animal):
            return Response({"detail": "Vous ne pouvez pas supprimer cet animal."}, status=403)

        delete_animal(
            animal=animal,
        )

        return Response(
            status=status.HTTP_204_NO_CONTENT,
        )

class AnimalMakeAdoptableView(APIView):
    """
    POST:
        Make an animal available for adoption.
        only refuges can make an animal adoptable.
    """

    permission_classes = [
       IsAuthenticated,
       IsRefuge,
    ]

    def post(self, request, pk):

        animal = get_object_or_404(
            visible_animals(request.user),
            pk=pk,
        )
        if not can_manage_animal(request.user, animal) or request.user.role != User.Role.REFUGE:
            return Response({"detail": "Seul le refuge responsable peut publier cet animal."}, status=403)

        animal = set_animal_adoptable(
            animal=animal,
        )

        animal = animal_queryset().get(
            pk=animal.pk
        )

        serializer = AnimalDetailSerializer(
            animal,
            context={
                "request": request,
            },
        )

        return Response(
            serializer.data,
            status=status.HTTP_200_OK,
        )


class AnimalRemoveFromAdoptionView(APIView):
    """
    POST:
        Remove an animal from adoption availability.

    """

    permission_classes = [
        IsAuthenticated,
        IsRefuge,
    ]

    def post(self, request, pk):

        animal = get_object_or_404(
            visible_animals(request.user),
            pk=pk,
        )
        if not can_manage_animal(request.user, animal) or request.user.role != User.Role.REFUGE:
            return Response({"detail": "Seul le refuge responsable peut gérer cet animal."}, status=403)

        animal = remove_animal_from_adoption(
            animal=animal,
        )

        animal = animal_queryset().get(
            pk=animal.pk
        )

        serializer = AnimalDetailSerializer(
            animal,
            context={
                "request": request,
            },
        )

        return Response(
            serializer.data,
            status=status.HTTP_200_OK,
        )


class AnimalPhotoCreateView(APIView):
    """
    POST:
        Add a photo to an animal.
    """

    permission_classes = [
        IsAuthenticated,
    ]

    def post(self, request, pk):

        animal = get_object_or_404(
            visible_animals(request.user),
            pk=pk,
        )
        if not can_manage_animal(request.user, animal):
            return Response({"detail": "Vous ne pouvez pas ajouter une photo à cet animal."}, status=403)

        image = request.FILES.get("image")

        if image is None:
            return Response(
                {
                    "detail": "Une image est obligatoire."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        is_primary = request.data.get(
            "is_primary",
            False,
        )

        if isinstance(is_primary, str):
            is_primary = (
                is_primary.lower()
                in ["true", "1", "yes"]
            )

        order = request.data.get(
            "order",
            0,
        )

        photo = add_animal_photo(
            animal=animal,
            image=image,
            is_primary=is_primary,
            order=order,
        )

        serializer = AnimalPhotoSerializer(
            photo,
            context={
                "request": request,
            },
        )

        return Response(
            serializer.data,
            status=status.HTTP_201_CREATED,
        )


class AnimalMedicalRecordCreateView(APIView):
    """
    POST:
        Create a medical record for an animal.
    """

    permission_classes = [
        IsAuthenticated,
        IsRefuge,
        IsVeterinaire,
    ]

    def post(self, request, pk):

        animal = get_object_or_404(
            visible_animals(request.user),
            pk=pk,
        )
        if not can_manage_animal(request.user, animal):
            return Response({"detail": "Vous ne pouvez pas créer un dossier médical pour cet animal."}, status=403)

        record = create_medical_record(
            animal=animal,
            allergies=request.data.get(
                "allergies",
                "",
            ),
            shelter_notes=request.data.get(
                "shelter_notes",
                "",
            ),
            next_appointment=request.data.get(
                "next_appointment",
            ),
        )

        serializer = MedicalRecordSerializer(
            record,
            context={
                "request": request,
            },
        )

        return Response(
            serializer.data,
            status=status.HTTP_201_CREATED,
        )


class AnimalMedicalRecordDetailView(APIView):
    """
    GET:
        View the medical record of an animal.
    """

    permission_classes = [
        IsAuthenticated,
    ]

    def get(self, request, pk):

        animal = get_object_or_404(
            visible_animals(request.user),
            pk=pk,
        )

        record = get_object_or_404(
            animal.medical_record,
        )
        if not can_manage_animal(request.user, animal):
            return Response({"detail": "Vous ne pouvez pas consulter ce dossier médical."}, status=403)

        serializer = MedicalRecordSerializer(
            record,
            context={
                "request": request,
            },
        )

        return Response(
            serializer.data,
            status=status.HTTP_200_OK,
        )


class MedicalEntryCreateView(APIView):
    """
    POST:
        Add a medical entry.
    """

    permission_classes = [
        IsAuthenticated,
        IsRefuge,
        IsVeterinaire,
    ]

    def post(self, request, pk):

        animal = get_object_or_404(
            visible_animals(request.user),
            pk=pk,
        )
        if not can_manage_animal(request.user, animal):
            return Response({"detail": "Vous ne pouvez pas ajouter une entrée médicale."}, status=403)

        record = get_object_or_404(
            animal.medical_record,
        )

        serializer = MedicalEntrySerializer(
            data=request.data,
        )

        serializer.is_valid(
            raise_exception=True
        )

        entry = add_medical_entry(
            medical_record=record,
            performed_by=request.user,
            validated_data=serializer.validated_data,
        )

        response_serializer = MedicalEntrySerializer(
            entry,
            context={
                "request": request,
            },
        )

        return Response(
            response_serializer.data,
            status=status.HTTP_201_CREATED,
        )