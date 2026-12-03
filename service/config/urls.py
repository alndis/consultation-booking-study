from django.contrib.auth import views as auth
from django.urls import path

from booking import views

urlpatterns = [
    path("", views.home, name="home"),
    path("login/", auth.LoginView.as_view(template_name="booking/login.html",
                                          redirect_authenticated_user=True), name="login"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("slots/", views.slots, name="slots"),
    path("slots/<int:pk>/book/", views.book, name="book"),
    path("student/", views.student, name="student"),
    path("teacher/", views.teacher, name="teacher"),
]
