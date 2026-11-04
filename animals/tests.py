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
