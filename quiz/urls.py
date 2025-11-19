from django.urls import path
from . import views

app_name = 'quiz'  # Add app_name for namespace

urlpatterns = [
    path('', views.home, name='home'),
    path('single-player/', views.single_player, name='single_player'),
    path('multiplayer/', views.multiplayer, name='multiplayer'),
    path('coding-battle/', views.coding_battle, name='coding_battle'),
    path('generate-question/', views.generate_question, name='generate_question'),
    path('start-single-session/', views.start_single_session, name='start_single_session'),
    path('submit-answer/', views.submit_answer, name='submit_answer'),
    path('submit-code/', views.submit_code, name='submit_code'),
    path('get-next-question/<int:session_id>/', views.get_next_question, name='get_next_question'),
    path('generate-quiz-session/', views.generate_quiz_session, name='generate_quiz_session'),
]
