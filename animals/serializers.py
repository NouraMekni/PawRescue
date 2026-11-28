from rest_framework import serializers

from accounts.models import User
from shelters.models import Refuge

from .models import (
    Animal,
    AnimalIntakeRequest,
    AnimalPhoto,
    MedicalRecord,
    MedicalEntry,
)
from .services import can_manage_medical_record, medical_refuge_ids_for_vet


class AnimalPhotoSerializer(serializers.ModelSerializer):
    class Meta:
        model = AnimalPhoto
        fields = [
            "id",
            "image",
            "is_primary",
            "order",
            "created_at",
        ]
        read_only_fields = [
            "id",
            "created_at",
        ]


class AnimalListSerializer(serializers.ModelSerializer):
    refuge_name = serializers.CharField(
        source="refuge.name",
        read_only=True,
        allow_null=True,
    )
    intake_request_status = serializers.SerializerMethodField()
    intake_refuge_name = serializers.SerializerMethodField()
    is_mine = serializers.SerializerMethodField()
    can_manage_medical = serializers.SerializerMethodField()

    primary_photo = serializers.SerializerMethodField()

    status_display = serializers.CharField(
        source="get_status_display",
        read_only=True,
    )

    sex_display = serializers.CharField(
        source="get_sex_display",
        read_only=True,
    )

    size_display = serializers.CharField(
        source="get_size_display",
        read_only=True,
    )

    class Meta:
        model = Animal
        fields = [
            "id",
            "name",

            "breed",
            "estimated_age_months",
            "sex",
            "sex_display",
            "weight_kg",
            "color",
            "behavior",
            "size",
            "size_display",

            "status",
            "status_display",
            "is_adoptable",

            "refuge",
            "refuge_name",
            "is_mine",
            "intake_request_status",
            "intake_refuge_name",
            "can_manage_medical",

            "primary_photo",

            "created_at",
            "updated_at",
        ]

    def get_can_manage_medical(self, obj):
        request = self.context.get("request")
        if request is None:
            return False
        user = request.user
        vet_refuge_ids = None
        if user.role == User.Role.VETERINAIRE:
            # With many=True this child serializer is reused for every row,
            # so the vet's shelters are looked up once per response.
            if not hasattr(self, "_vet_refuge_ids"):
                self._vet_refuge_ids = medical_refuge_ids_for_vet(user)
            vet_refuge_ids = self._vet_refuge_ids
        return can_manage_medical_record(user, obj, vet_refuge_ids)

    def _latest_intake_request(self, obj):
        requests = getattr(obj, "intake_requests", None)
        if requests is None:
            return obj.intake_requests.order_by("-created_at").first()
        return next(iter(requests.all()), None)

    def get_intake_request_status(self, obj):
        if obj.created_by_id != getattr(
            getattr(self.context.get("request"), "user", None),
            "id",
            None,
        ):
            return None
        request = self._latest_intake_request(obj)
        return request.status if request else None

    def get_intake_refuge_name(self, obj):
        if obj.created_by_id != getattr(
            getattr(self.context.get("request"), "user", None),
            "id",
            None,
        ):
            return None
        request = self._latest_intake_request(obj)
        return request.refuge.name if request else None

    def get_is_mine(self, obj):
        request = self.context.get("request")
        return bool(request and obj.created_by_id == request.user.pk)

    def get_primary_photo(self, obj):
        photo = obj.photos.filter(
            is_primary=True
        ).first()

        if photo is None:
            photo = obj.photos.first()

        if photo is None:
            return None

        request = self.context.get("request")

        if request:
            return request.build_absolute_uri(
                photo.image.url
            )

        return photo.image.url


class AnimalDetailSerializer(serializers.ModelSerializer):
    refuge_name = serializers.CharField(
        source="refuge.name",
        read_only=True,
        allow_null=True,
    )

    photos = AnimalPhotoSerializer(
        many=True,
        read_only=True,
    )

    status_display = serializers.CharField(
        source="get_status_display",
        read_only=True,
    )

    sex_display = serializers.CharField(
        source="get_sex_display",
        read_only=True,
    )

    size_display = serializers.CharField(
        source="get_size_display",
        read_only=True,
    )
    is_mine = serializers.SerializerMethodField()
    intake_request_status = serializers.SerializerMethodField()
    intake_refuge_name = serializers.SerializerMethodField()
    can_manage_medical = serializers.SerializerMethodField()
    has_medical_record = serializers.SerializerMethodField()

    class Meta:
        model = Animal
        fields = [
            "id",
            "name",

            "breed",
            "estimated_age_months",
            "sex",
            "sex_display",

            "weight_kg",
            "color",
            "behavior",

            "size",
            "size_display",

            "status",
            "status_display",

            "is_adoptable",

            "refuge",
            "refuge_name",
            "is_mine",
            "intake_request_status",
            "intake_refuge_name",
            "can_manage_medical",
            "has_medical_record",

            "source_report",

            "photos",

            "created_at",
            "updated_at",
        ]

        read_only_fields = [
            "id",
            "created_at",
            "updated_at",
        ]

    def get_is_mine(self, obj):
        request = self.context.get("request")
        return bool(request and obj.created_by_id == request.user.pk)

    def _latest_intake_request(self, obj):
        return next(iter(obj.intake_requests.all()), None)

    def get_intake_request_status(self, obj):
        if not self.get_is_mine(obj):
            return None
        intake_request = self._latest_intake_request(obj)
        return intake_request.status if intake_request else None

    def get_intake_refuge_name(self, obj):
        if not self.get_is_mine(obj):
            return None
        intake_request = self._latest_intake_request(obj)
        return intake_request.refuge.name if intake_request else None

    def get_can_manage_medical(self, obj):
        request = self.context.get("request")
        return bool(request and can_manage_medical_record(request.user, obj))

    def get_has_medical_record(self, obj):
        if not self.get_can_manage_medical(obj):
            return None
        return MedicalRecord.objects.filter(animal=obj).exists()


class AnimalCreateSerializer(serializers.ModelSerializer):
    intake_refuge = serializers.PrimaryKeyRelatedField(
        queryset=Refuge.objects.all(),
        write_only=True,
        required=False,
    )
    intake_message = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=True,
    )

    class Meta:
        model = Animal
        fields = [
            "name",
            "breed",
            "estimated_age_months",
            "sex",
            "weight_kg",
            "color",
            "behavior",
            "size",
            "is_adoptable",
            "intake_refuge",
            "intake_message",
        ]

    def validate(self, attrs):
        role = self.context["request"].user.role
        if role == User.Role.CITOYEN:
            attrs["is_adoptable"] = False
        elif role == User.Role.REFUGE:
            attrs["is_adoptable"] = attrs.get("is_adoptable", False)
            if "intake_refuge" in attrs:
                raise serializers.ValidationError(
                    {"intake_refuge": "Seul un citoyen peut demander une prise en charge."}
                )
        else:
            raise serializers.ValidationError(
                {"detail": "Seuls les citoyens et les refuges peuvent ajouter un animal."}
            )

        return attrs


class AnimalUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Animal
        fields = [
            "name",
            "breed",
            "estimated_age_months",
            "sex",
            "weight_kg",
            "color",
            "behavior",
            "status",
            "size",
            "is_adoptable",
        ]

    def validate(self, attrs):

        instance = self.instance

        status = attrs.get(
            "status",
            instance.status,
        )

        is_adoptable = attrs.get(
            "is_adoptable",
            instance.is_adoptable,
        )

        refuge = instance.refuge

        if is_adoptable:

            if status != Animal.Status.IN_SHELTER:
                raise serializers.ValidationError(
                    {
                        "is_adoptable": (
                            "Un animal disponible à "
                            "l'adoption doit être "
                            "dans un refuge."
                        )
                    }
                )

            if refuge is None:
                raise serializers.ValidationError(
                    {
                        "refuge": (
                            "Un animal disponible à "
                            "l'adoption doit être "
                            "associé à un refuge."
                        )
                    }
                )

        if status == Animal.Status.ADOPTED:
            if is_adoptable:
                raise serializers.ValidationError(
                    {
                        "is_adoptable": (
                            "Un animal adopté ne peut "
                            "pas être disponible à l'adoption."
                        )
                    }
                )

        return attrs


class AnimalIntakeRequestSerializer(serializers.ModelSerializer):
    animal_details = AnimalDetailSerializer(source="animal", read_only=True)
    animal_name = serializers.CharField(source="animal.name", read_only=True)
    animal_breed = serializers.CharField(source="animal.breed", read_only=True)
    refuge_name = serializers.CharField(source="refuge.name", read_only=True)
    citizen_name = serializers.SerializerMethodField()

    class Meta:
        model = AnimalIntakeRequest
        fields = [
            "id",
            "animal",
            "animal_name",
            "animal_breed",
            "animal_details",
            "refuge",
            "refuge_name",
            "citizen_name",
            "status",
            "message",
            "created_at",
            "reviewed_at",
        ]
        read_only_fields = fields

    def get_citizen_name(self, obj):
        creator = obj.animal.created_by
        if creator is None:
            return ""
        return creator.get_full_name().strip() or creator.username


class AnimalIntakeRequestCreateSerializer(serializers.Serializer):
    animal = serializers.PrimaryKeyRelatedField(queryset=Animal.objects.all())
    refuge = serializers.PrimaryKeyRelatedField(queryset=Refuge.objects.all())
    message = serializers.CharField(required=False, allow_blank=True)

    def validate(self, attrs):
        user = self.context["request"].user
        animal = attrs["animal"]
        if user.role != User.Role.CITOYEN or animal.created_by_id != user.pk:
            raise serializers.ValidationError(
                {"animal": "Vous ne pouvez demander la prise en charge que de votre animal."}
            )
        return attrs


class MedicalEntrySerializer(serializers.ModelSerializer):
    entry_type_display = serializers.CharField(
        source="get_entry_type_display",
        read_only=True,
    )

    performed_by_username = serializers.CharField(
        source="performed_by.username",
        read_only=True,
        allow_null=True,
    )

    class Meta:
        model = MedicalEntry
        fields = [
            "id",
            "entry_type",
            "entry_type_display",
            "title",
            "description",
            "date",
            "next_due_date",
            "performed_by",
            "performed_by_username",
            "created_at",
        ]

        read_only_fields = [
            "id",
            "performed_by",
            "created_at",
        ]


class MedicalRecordSerializer(serializers.ModelSerializer):
    entries = MedicalEntrySerializer(
        many=True,
        read_only=True,
    )

    class Meta:
        model = MedicalRecord
        fields = [
            "id",
            "animal",
            "allergies",
            "shelter_notes",
            "next_appointment",
            "entries",
            "updated_at",
        ]

        read_only_fields = [
            "id",
            "animal",
            "updated_at",
        ]