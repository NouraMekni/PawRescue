from rest_framework.test import APITestCase

from accounts.models import User
from notifications.models import Notification
from shelters.models import Refuge

from .models import Animal, AnimalIntakeRequest, AnimalPhoto


class CitizenAnimalIntakeTests(APITestCase):
    def setUp(self):
        self.citizen = User.objects.create_user(
            username="citizen",
            email="citizen@example.test",
            role=User.Role.CITOYEN,
        )
        self.other_citizen = User.objects.create_user(
            username="other-citizen",
            role=User.Role.CITOYEN,
        )
        self.refuge_user = User.objects.create_user(
            username="refuge",
            role=User.Role.REFUGE,
        )
        self.other_refuge_user = User.objects.create_user(
            username="other-refuge",
            role=User.Role.REFUGE,
        )
        self.refuge = Refuge.objects.create(
            user=self.refuge_user,
            name="Refuge Tunis",
        )
        self.other_refuge = Refuge.objects.create(
            user=self.other_refuge_user,
            name="Autre refuge",
        )

    def register_animal(self, **extra):
        self.client.force_authenticate(self.citizen)
        return self.client.post(
            "/api/animals/",
            {"name": "Milo", "breed": "Labrador", **extra},
            format="json",
        )

    def test_citizen_registers_private_animal_without_refuge(self):
        response = self.register_animal(
            refuge=self.other_refuge.pk,
            is_adoptable=True,
            status=Animal.Status.ADOPTED,
        )

        self.assertEqual(response.status_code, 201, response.data)
        animal = Animal.objects.get(pk=response.data["id"])
        self.assertEqual(animal.created_by, self.citizen)
        self.assertIsNone(animal.refuge_id)
        self.assertEqual(animal.status, Animal.Status.OWNED)
        self.assertFalse(animal.is_adoptable)
        self.assertEqual(self.client.get("/api/animals/").data[0]["id"], animal.pk)
        self.assertEqual(self.client.get("/api/animals/adoptable/").data, [])
        self.client.force_authenticate(self.other_refuge_user)
        self.assertEqual(self.client.get(f"/api/animals/{animal.pk}/").status_code, 404)

    def test_refuge_creation_uses_authenticated_refuge_not_submitted_id(self):
        self.client.force_authenticate(self.refuge_user)
        response = self.client.post(
            "/api/animals/",
            {
                "name": "Luna",
                "refuge": self.other_refuge.pk,
                "is_adoptable": True,
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201, response.data)
        animal = Animal.objects.get(pk=response.data["id"])
        self.assertEqual(animal.refuge, self.refuge)
        self.assertEqual(animal.created_by, self.refuge_user)
        self.assertTrue(animal.is_adoptable)

    def test_citizen_can_request_refuge_and_refuge_accepts_intake(self):
        response = self.register_animal(intake_refuge=self.refuge.pk)
        self.assertEqual(response.status_code, 201, response.data)
        animal = Animal.objects.get(pk=response.data["id"])
        AnimalPhoto.objects.create(
            animal=animal,
            image="animals/photos/milo.jpg",
            is_primary=True,
        )
        intake = AnimalIntakeRequest.objects.get(animal=animal)
        self.assertEqual(intake.refuge, self.refuge)
        self.assertEqual(intake.status, AnimalIntakeRequest.Status.PENDING)
        self.assertEqual(
            Notification.objects.get(recipient=self.refuge_user).data[
                "intake_request_id"
            ],
            intake.pk,
        )

        self.client.force_authenticate(self.refuge_user)
        inbox = self.client.get("/api/animals/intake-requests/")
        self.assertEqual(inbox.status_code, 200)
        self.assertEqual(len(inbox.data), 1)
        animal_details = inbox.data[0]["animal_details"]
        self.assertEqual(animal_details["name"], "Milo")
        self.assertEqual(animal_details["breed"], "Labrador")
        self.assertEqual(animal_details["refuge"], None)
        self.assertIn("estimated_age_months", animal_details)
        self.assertIn("behavior", animal_details)
        self.assertEqual(len(animal_details["photos"]), 1)
        self.assertTrue(animal_details["photos"][0]["image"].endswith("milo.jpg"))
        result = self.client.post(
            f"/api/animals/intake-requests/{intake.pk}/accept/",
            {},
            format="json",
        )

        self.assertEqual(result.status_code, 200, result.data)
        animal.refresh_from_db()
        intake.refresh_from_db()
        self.assertEqual(animal.refuge, self.refuge)
        self.assertEqual(animal.status, Animal.Status.IN_SHELTER)
        self.assertFalse(animal.is_adoptable)
        self.assertEqual(intake.status, AnimalIntakeRequest.Status.ACCEPTED)
        self.assertIsNotNone(intake.reviewed_at)
        self.assertEqual(
            Notification.objects.filter(recipient=self.citizen).count(),
            1,
        )

        published = self.client.post(
            f"/api/animals/{animal.pk}/make-adoptable/",
            {},
            format="json",
        )
        self.assertEqual(published.status_code, 200, published.data)
        self.assertTrue(published.data["is_adoptable"])

        self.client.force_authenticate(self.citizen)
        own_adoption = self.client.post(
            "/api/adoptions/",
            {"animal": animal.pk},
            format="json",
        )
        self.assertEqual(own_adoption.status_code, 403)
        self.client.force_authenticate(self.other_citizen)
        other_adoption = self.client.post(
            "/api/adoptions/",
            {"animal": animal.pk},
            format="json",
        )
        self.assertEqual(other_adoption.status_code, 201, other_adoption.data)

    def test_only_target_refuge_can_decide_and_rejected_animal_remains_with_citizen(self):
        response = self.register_animal(intake_refuge=self.refuge.pk)
        animal = Animal.objects.get(pk=response.data["id"])
        intake = AnimalIntakeRequest.objects.get(animal=animal)

        self.client.force_authenticate(self.other_refuge_user)
        self.assertEqual(
            self.client.post(
                f"/api/animals/intake-requests/{intake.pk}/accept/",
                {},
                format="json",
            ).status_code,
            404,
        )
        self.client.force_authenticate(self.refuge_user)
        result = self.client.post(
            f"/api/animals/intake-requests/{intake.pk}/reject/",
            {},
            format="json",
        )
        self.assertEqual(result.status_code, 200, result.data)
        animal.refresh_from_db()
        self.assertIsNone(animal.refuge_id)
        self.assertEqual(animal.status, Animal.Status.OWNED)
        self.assertFalse(animal.is_adoptable)

    def test_citizen_cannot_change_adoption_state_or_create_duplicate_pending_request(self):
        response = self.register_animal(intake_refuge=self.refuge.pk)
        animal_id = response.data["id"]
        self.assertEqual(
            self.client.post(
                "/api/animals/intake-requests/",
                {"animal": animal_id, "refuge": self.other_refuge.pk},
                format="json",
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/animals/{animal_id}/",
                {"is_adoptable": True},
                format="json",
            ).status_code,
            400,
        )
        self.assertEqual(AnimalIntakeRequest.objects.count(), 1)


class MedicalRecordAccessTests(APITestCase):
    def setUp(self):
        from accounts.models import VeterinaireProfile
        from shelters.models import RefugeMembership

        self.refuge_user = User.objects.create_user(username="refuge-med", role=User.Role.REFUGE)
        self.refuge = Refuge.objects.create(user=self.refuge_user, name="Refuge Médical")
        self.other_refuge_user = User.objects.create_user(username="refuge-other", role=User.Role.REFUGE)
        self.other_refuge = Refuge.objects.create(user=self.other_refuge_user, name="Autre")

        self.linked_vet = User.objects.create_user(username="vet-linked", role=User.Role.VETERINAIRE)
        VeterinaireProfile.objects.create(
            user=self.linked_vet,
            verification_status=VeterinaireProfile.VerificationStatus.APPROVED,
        )
        RefugeMembership.objects.create(
            refuge=self.refuge,
            user=self.linked_vet,
            member_type=RefugeMembership.MemberType.VETERINAIRE,
            status=RefugeMembership.Status.ACTIVE,
        )
        self.unlinked_vet = User.objects.create_user(username="vet-unlinked", role=User.Role.VETERINAIRE)
        VeterinaireProfile.objects.create(
            user=self.unlinked_vet,
            verification_status=VeterinaireProfile.VerificationStatus.APPROVED,
        )
        self.pending_member_vet = User.objects.create_user(username="vet-pending", role=User.Role.VETERINAIRE)
        VeterinaireProfile.objects.create(
            user=self.pending_member_vet,
            verification_status=VeterinaireProfile.VerificationStatus.APPROVED,
        )
        RefugeMembership.objects.create(
            refuge=self.refuge,
            user=self.pending_member_vet,
            member_type=RefugeMembership.MemberType.VETERINAIRE,
            status=RefugeMembership.Status.PENDING,
        )
        self.citizen = User.objects.create_user(username="citizen-med", role=User.Role.CITOYEN)

        self.animal = Animal.objects.create(name="Rex", refuge=self.refuge, status=Animal.Status.IN_SHELTER)
        self.owned = Animal.objects.create(name="Mimi", created_by=self.citizen, status=Animal.Status.OWNED)
        self.url = f"/api/animals/{self.animal.pk}/medical/"

    def create_record(self, user):
        self.client.force_authenticate(user)
        return self.client.post(self.url, {"allergies": "Pénicilline"}, format="json")

    def test_shelter_creates_reads_updates_and_adds_entry(self):
        response = self.create_record(self.refuge_user)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["allergies"], "Pénicilline")

        response = self.client.patch(f"{self.url}detail/", {"shelter_notes": "Calme"}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["shelter_notes"], "Calme")

        response = self.client.post(
            f"{self.url}entries/",
            {"entry_type": "vaccine", "title": "Rage", "date": "2026-11-01", "next_due_date": "2027-11-01"},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["performed_by"], self.refuge_user.pk)

        response = self.client.get(f"{self.url}detail/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["entries"]), 1)

        detail = self.client.get(f"/api/animals/{self.animal.pk}/").data
        self.assertTrue(detail["can_manage_medical"])
        self.assertTrue(detail["has_medical_record"])

    def test_linked_vet_can_see_animal_and_manage_record(self):
        self.client.force_authenticate(self.linked_vet)
        detail = self.client.get(f"/api/animals/{self.animal.pk}/")
        self.assertEqual(detail.status_code, 200)
        self.assertTrue(detail.data["can_manage_medical"])
        self.assertFalse(detail.data["has_medical_record"])
        self.assertIn(self.animal.pk, [a["id"] for a in self.client.get("/api/animals/").data])

        self.assertEqual(self.create_record(self.linked_vet).status_code, 201)
        response = self.client.post(
            f"{self.url}entries/",
            {"entry_type": "diagnosis", "title": "Otite", "date": "2026-11-20"},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["performed_by"], self.linked_vet.pk)

    def test_unlinked_or_pending_vet_and_other_shelter_are_refused(self):
        self.create_record(self.refuge_user)
        for user in (self.unlinked_vet, self.pending_member_vet, self.other_refuge_user):
            self.client.force_authenticate(user)
            self.assertEqual(self.client.get(f"{self.url}detail/").status_code, 404, user.username)
            self.assertEqual(self.client.post(self.url, {}, format="json").status_code, 404, user.username)

    def test_adoptable_animal_visible_but_record_forbidden_to_citizen(self):
        self.animal.is_adoptable = True
        self.animal.save()
        self.create_record(self.refuge_user)
        self.client.force_authenticate(self.citizen)
        detail = self.client.get(f"/api/animals/{self.animal.pk}/").data
        self.assertFalse(detail["can_manage_medical"])
        self.assertIsNone(detail["has_medical_record"])
        self.assertEqual(self.client.get(f"{self.url}detail/").status_code, 403)

    def test_owned_animal_has_no_medical_record(self):
        self.client.force_authenticate(self.citizen)
        response = self.client.post(f"/api/animals/{self.owned.pk}/medical/", {}, format="json")
        self.assertEqual(response.status_code, 403)

    def test_missing_record_returns_404_not_500(self):
        self.client.force_authenticate(self.refuge_user)
        self.assertEqual(self.client.get(f"{self.url}detail/").status_code, 404)
        response = self.client.post(
            f"{self.url}entries/",
            {"entry_type": "note", "title": "x", "date": "2026-11-20"},
            format="json",
        )
        self.assertEqual(response.status_code, 404)

    def test_second_record_is_rejected(self):
        self.assertEqual(self.create_record(self.refuge_user).status_code, 201)
        self.assertEqual(self.create_record(self.refuge_user).status_code, 400)

    def test_list_flags_animals_whose_record_user_can_manage(self):
        other_animal = Animal.objects.create(
            name="Nala",
            refuge=self.other_refuge,
            status=Animal.Status.IN_SHELTER,
            is_adoptable=True,
        )
        self.client.force_authenticate(self.linked_vet)
        rows = {row["id"]: row for row in self.client.get("/api/animals/").data}
        self.assertTrue(rows[self.animal.pk]["can_manage_medical"])
        self.assertFalse(rows[other_animal.pk]["can_manage_medical"])

        self.client.force_authenticate(self.unlinked_vet)
        rows = {row["id"]: row for row in self.client.get("/api/animals/").data}
        self.assertNotIn(self.animal.pk, rows)
        self.assertFalse(rows[other_animal.pk]["can_manage_medical"])
