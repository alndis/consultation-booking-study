from datetime import datetime, time, timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from booking.models import Booking, Slot, User


class Command(BaseCommand):
    help = "Загрузить синтетическое расписание и демонстрационные учётные записи."

    @transaction.atomic
    def handle(self, *args, **options):
        accounts = []
        for login, first, last, role in (
            ("student1", "Анна", "Соколова", User.Role.STUDENT),
            ("student2", "Илья", "Морозов", User.Role.STUDENT),
            ("teacher", "Мария", "Волкова", User.Role.TEACHER),
        ):
            user, created = User.objects.get_or_create(
                username=login, defaults={"first_name": first, "last_name": last, "role": role}
            )
            if created:
                user.set_password("StudyDemo42!")
                user.save(update_fields=["password"])
            accounts.append(user)
        _, student2, teacher = accounts
        first_slot = teacher.slots.first()
        start = (timezone.localdate(first_slot.starts_at) if first_slot
                 else timezone.localdate() + timedelta(days=1))
        for day, hour, minute in [(0, 9, 0), (0, 10, 30), (0, 14, 0),
                                  (1, 11, 0), (1, 15, 30), (3, 10, 0)]:
            timestamp = datetime.combine(start + timedelta(days=day), time(hour, minute))
            slot, _ = Slot.objects.get_or_create(teacher=teacher, starts_at=timezone.make_aware(timestamp))
            if (day, hour, minute) == (0, 9, 0):
                Booking.objects.get_or_create(slot=slot, defaults={"student": student2})
        self.stdout.write(self.style.SUCCESS("Демонстрационные данные готовы."))
