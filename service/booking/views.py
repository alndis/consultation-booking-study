from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Booking, Slot, User


def role_required(role):
    def decorate(view):
        @login_required
        @wraps(view)
        def checked(request, *args, **kwargs):
            if request.user.role != role:
                raise PermissionDenied
            return view(request, *args, **kwargs)
        return checked
    return decorate


@login_required
def home(request):
    return redirect("teacher" if request.user.role == User.Role.TEACHER else "slots")


def available_slots():
    return Slot.objects.filter(starts_at__gt=timezone.now(), booking__isnull=True).select_related("teacher")


@role_required(User.Role.STUDENT)
def slots(request):
    return render(request, "booking/slots.html", {"slots": available_slots()})


@role_required(User.Role.STUDENT)
@require_POST
def book(request, pk):
    slot = get_object_or_404(Slot, pk=pk, starts_at__gt=timezone.now())
    # The unique slot key also decides the winner of simultaneous requests.
    _, created = Booking.objects.get_or_create(slot=slot, defaults={"student": request.user})
    if not created:
        messages.error(request, "Это время уже занято. Выберите другой слот.")
        return render(request, "booking/slots.html", {"slots": available_slots()}, status=409)
    messages.success(request, "Вы записаны на консультацию.")
    return redirect("student")


@role_required(User.Role.STUDENT)
def student(request):
    bookings = request.user.bookings.select_related("slot__teacher")
    return render(request, "booking/bookings.html", {"bookings": bookings})


@role_required(User.Role.TEACHER)
def teacher(request):
    bookings = Booking.objects.filter(slot__teacher=request.user).select_related("slot", "student")
    return render(request, "booking/bookings.html", {"bookings": bookings, "is_teacher": True})
