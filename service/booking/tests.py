from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Booking, Slot, User


class ConsultationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", stdout=StringIO())
        cls.anna = User.objects.get(username="student1")
        cls.ilya = User.objects.get(username="student2")
        cls.teacher = User.objects.get(username="teacher")
        cls.free = Slot.objects.filter(booking__isnull=True).first()
        cls.taken = Booking.objects.get().slot

    def test_booking_from_login_to_teacher_schedule(self):
        login = self.client.post(reverse("login"), {"username": "student1", "password": "StudyDemo42!"},
                                 follow=True)
        self.assertEqual(login.redirect_chain[-1], (reverse("slots"), 302))
        book_url = reverse("book", args=[self.free.pk])
        self.assertContains(login, book_url)
        self.assertNotContains(login, reverse("book", args=[self.taken.pk]))

        result = self.client.post(book_url, {"student": self.ilya.pk}, follow=True)
        self.assertRedirects(result, reverse("student"))
        self.assertContains(result, self.teacher.display_name)
        self.assertEqual([b.slot_id for b in result.context["bookings"]], [self.free.pk])
        self.assertNotContains(self.client.get(reverse("slots")), book_url)

        self.client.post(reverse("logout"))
        self.assertRedirects(self.client.get(reverse("student")), "/login/?next=/student/")
        self.client.force_login(self.ilya)
        self.assertEqual(self.client.post(book_url).status_code, 409)
        self.assertEqual([b.slot_id for b in self.client.get(reverse("student")).context["bookings"]],
                         [self.taken.pk])
        self.assertEqual(Booking.objects.get(slot=self.free).student, self.anna)

        teacher_login = Client().post(reverse("login"), {"username": "teacher", "password": "StudyDemo42!"},
                                      follow=True)
        self.assertEqual(teacher_login.redirect_chain[-1], (reverse("teacher"), 302))
        self.assertContains(teacher_login, self.anna.display_name)
        self.assertContains(teacher_login, self.ilya.display_name)

    def test_staff_only_see_their_consultations(self):
        other = User.objects.create_user(username="other", role=User.Role.TEACHER)
        slot = Slot.objects.create(teacher=other, starts_at=self.free.starts_at)
        Booking.objects.create(student=self.anna, slot=slot)
        self.client.force_login(other)
        schedule = self.client.get(reverse("teacher"))
        self.assertEqual([b.slot_id for b in schedule.context["bookings"]], [slot.pk])
        self.assertNotContains(schedule, self.ilya.display_name)

    def test_authentication_roles_and_request_methods(self):
        book_url = reverse("book", args=[self.free.pk])
        for page in ("slots", "student", "teacher"):
            with self.subTest(page=page):
                self.assertRedirects(self.client.get(reverse(page)), f"/login/?next={reverse(page)}")
        self.assertRedirects(self.client.post(book_url), f"/login/?next={book_url}")
        self.client.force_login(self.teacher)
        for page in ("slots", "student"):
            self.assertEqual(self.client.get(reverse(page)).status_code, 403)
        self.assertEqual(self.client.post(book_url).status_code, 403)
        self.client.force_login(self.anna)
        self.assertEqual(self.client.get(reverse("teacher")).status_code, 403)
        self.assertEqual(self.client.get(book_url).status_code, 405)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.anna)
        self.assertEqual(client.post(book_url).status_code, 403)
        self.assertFalse(Booking.objects.filter(slot=self.free).exists())

    def test_past_slot_is_unavailable(self):
        past = Slot.objects.create(teacher=self.teacher, starts_at=timezone.now() - timedelta(days=1))
        self.client.force_login(self.anna)
        url = reverse("book", args=[past.pk])
        self.assertNotContains(self.client.get(reverse("slots")), url)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertFalse(Booking.objects.filter(slot=past).exists())

    def test_same_student_retry_and_database_uniqueness(self):
        self.client.force_login(self.ilya)
        self.assertEqual(self.client.post(reverse("book", args=[self.taken.pk])).status_code, 409)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Booking.objects.create(slot=self.taken, student=self.anna)
        self.assertEqual(Booking.objects.filter(slot=self.taken).count(), 1)

    def test_demo_can_be_loaded_twice(self):
        call_command("seed_demo", stdout=StringIO())
        self.assertEqual(User.objects.count(), 3)
        self.assertEqual(Slot.objects.count(), 6)
        self.assertEqual(Booking.objects.count(), 1)
        self.assertEqual(self.ilya.bookings.get().slot, self.taken)
