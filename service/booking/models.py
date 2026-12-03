from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    class Role(models.TextChoices):
        STUDENT = "student", "Студент"
        TEACHER = "teacher", "Преподаватель"

    role = models.CharField(max_length=8, choices=Role, default=Role.STUDENT)

    @property
    def display_name(self):
        return self.get_full_name() or self.username


class Slot(models.Model):
    teacher = models.ForeignKey(User, on_delete=models.CASCADE, related_name="slots",
                                limit_choices_to={"role": User.Role.TEACHER})
    starts_at = models.DateTimeField()

    class Meta:
        ordering = ["starts_at", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["teacher", "starts_at"], name="unique_teacher_time")
        ]


class Booking(models.Model):
    slot = models.OneToOneField(Slot, on_delete=models.CASCADE, related_name="booking")
    student = models.ForeignKey(User, on_delete=models.CASCADE, related_name="bookings",
                                limit_choices_to={"role": User.Role.STUDENT})

    class Meta:
        ordering = ["slot__starts_at", "pk"]
