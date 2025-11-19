from django.shortcuts import render, redirect
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.contrib.auth import login, authenticate
from django.contrib import messages
from django.views.decorators.csrf import csrf_exempt
from .models import Question, QuizSession, PlayerScore, CodeSubmission, SessionQuestion
import os
import json
import subprocess
import time
import re

from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Configure Gemini API (optional)
try:
    import google.generativeai as genai
    genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
except ImportError:
    genai = None

def home(request):
    """Home page view"""
    return render(request, 'quiz/home.html')

def single_player(request):
    """Single player quiz view"""
    if request.method == 'POST':
        # Handle quiz submission
        answers = json.loads(request.POST.get('answers', '{}'))
        session_id = request.POST.get('session_id')
        session = QuizSession.objects.get(id=session_id)
        score = 0
        total = len(answers)

        for question_id, answer in answers.items():
            question = Question.objects.get(id=question_id)
            if question.is_correct(answer):
                score += 1

        # Save score
        PlayerScore.objects.create(
            player=request.user if request.user.is_authenticated else None,
            session=session,
            score=score,
            correct_answers=score,
            total_answers=total,
            accuracy=(score/total)*100 if total > 0 else 0
        )

        return JsonResponse({'score': score, 'total': total})

    # Start new session
    session = QuizSession.objects.create(
        session_type='single',
        max_players=1,
        time_limit=15
    )

    # Generate questions
    questions = generate_questions(5)
    question_objects = []
    for q in questions:
        question_obj = Question.objects.create(**q)
        question_objects.append(question_obj)

    # Add questions to session with proper ordering
    for i, question_obj in enumerate(question_objects):
        SessionQuestion.objects.create(session=session, question=question_obj, order=i)

    session.save()

    return render(request, 'quiz/single_player.html', {
        'session': session,
        'questions': question_objects
    })


@csrf_exempt
def start_single_session(request):
    """Start a single-player session via AJAX: accepts JSON with topics and num_questions and returns session id."""
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    num_questions = int(data.get('num_questions', 5))
    topics = data.get('topics', [])
    if isinstance(topics, str):
        topics = [topics]
    time_limit = int(data.get('time_per_question_seconds', 15))

    # Create session
    session = QuizSession.objects.create(
        session_type='single',
        max_players=1,
        time_limit=time_limit,
        status='active'
    )

    # Generate MCQ questions filtered by topics
    questions_data = generate_mcq_questions(num_questions, topics, 'mixed', time_limit)
    question_objects = []
    for q in questions_data:
        # q is dict with payload; map into Question model
        q_text = q.get('payload', {}).get('prompt') or q.get('question_text') or q.get('payload', {}).get('description') or 'Question'
        opts = q.get('payload', {}).get('options') or q.get('options') or []
        # prefer integer correct_answer if provided
        correct = q.get('correct_answer', None)
        # fallback to hidden_answer.correct_option_id which may be a letter like 'A'
        if correct is None:
            letter = q.get('hidden_answer', {}).get('correct_option_id') or q.get('payload', {}).get('correct_option_id')
            if isinstance(letter, str) and len(letter) == 1 and letter.isalpha():
                try:
                    correct = ord(letter.upper()) - 65
                except Exception:
                    correct = None

        question_obj = Question.objects.create(
            question_text=q_text,
            question_type='multiple_choice',
            difficulty=q.get('difficulty', 'medium'),
            options=opts,
            correct_answer=correct,
            explanation=(q.get('hidden_answer', {}).get('explanation') or q.get('explanation') or ''),
            category=q.get('topic') or q.get('category') or 'General',
            is_ai_generated=False
        )
        question_objects.append(question_obj)

    for i, question_obj in enumerate(question_objects):
        SessionQuestion.objects.create(session=session, question=question_obj, order=i)

    session.save()

    # Return session id and total questions
    return JsonResponse({'session_id': session.id, 'total_questions': len(question_objects)})

def multiplayer(request):
    """Multiplayer quiz view"""
    # If POST, create a multiplayer session and return JSON with session details
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
        except Exception:
            return JsonResponse({'error': 'Invalid JSON'}, status=400)

        num_questions = data.get('num_questions', 5)
        players = data.get('players', [])
        time_limit = data.get('time_per_question_seconds', 15)
        topics = data.get('topics', [])

        if not isinstance(players, list) or len(players) < 2:
            return JsonResponse({'error': 'Multiplayer requires at least two players'}, status=400)

        # Create session
        session = QuizSession.objects.create(
            session_type='multiplayer',
            max_players=max(len(players), 2),
            time_limit=time_limit,
            status='waiting'
        )

        # Generate questions (use fallback generator for DB-ready format)
        questions_data = generate_questions(num_questions)
        question_objects = []
        for q in questions_data:
            # q is expected to have fields matching Question model (question_text, options, correct_answer, explanation, category, difficulty)
            question_obj = Question.objects.create(
                question_text=q.get('question_text'),
                question_type=q.get('question_type', 'multiple_choice'),
                difficulty=q.get('difficulty', 'medium'),
                options=q.get('options', []),
                correct_answer=q.get('correct_answer'),
                explanation=q.get('explanation', ''),
                category=q.get('category', ''),
                is_ai_generated=q.get('is_ai_generated', False)
            )
            question_objects.append(question_obj)

        # Add questions to session with ordering
        for i, question_obj in enumerate(question_objects):
            SessionQuestion.objects.create(session=session, question=question_obj, order=i)

        session.save()

        # Build response payload (remove hidden server-only data)
        resp_questions = []
        for q in question_objects:
            resp_questions.append({
                'id': q.id,
                'question_text': q.question_text,
                'options': q.options,
                'time_limit': session.time_limit,
                'difficulty': q.difficulty,
                'category': q.category
            })

        return JsonResponse({
            'session_id': session.id,
            'battle_id': None,
            'questions': resp_questions
        })

    return render(request, 'quiz/multiplayer.html')

def coding_battle(request):
    """Coding battle view"""
    if request.method == 'POST':
        code = request.POST.get('code')
        language = request.POST.get('language', 'python')
        session_id = request.POST.get('session_id')

        # Run code and evaluate
        result = run_code(code, language)

        # Save submission
        CodeSubmission.objects.create(
            player=request.user if request.user.is_authenticated else None,
            session_id=session_id,
            code=code,
            language=language,
            status=result['status'],
            execution_time=result['time'],
            output=result['output'],
            error_message=result.get('error', '')
        )

        return JsonResponse(result)

    return render(request, 'quiz/coding_battle.html')

def generate_question(request):
    """API endpoint to generate a question using Gemini"""
    try:
        model = genai.GenerativeModel('gemini-pro')
        prompt = "Generate a multiple choice quiz question about programming or computer science. Return in JSON format with keys: question_text, options (array of 4 strings), correct_answer (index 0-3), explanation, category, difficulty (easy/medium/hard)"

        response = model.generate_content(prompt)
        question_data = json.loads(response.text)

        question = Question.objects.create(
            question_text=question_data['question_text'],
            question_type='multiple_choice',
            difficulty=question_data['difficulty'],
            options=question_data['options'],
            correct_answer=question_data['correct_answer'],
            explanation=question_data['explanation'],
            category=question_data['category'],
            is_ai_generated=True
        )

        return JsonResponse({
            'id': question.id,
            'question_text': question.question_text,
            'options': question.options,
            'time_limit': 15
        })

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)

def submit_answer(request):
    """API endpoint to submit answer"""
    if request.method == 'POST':
        question_id = request.POST.get('question_id')
        answer = request.POST.get('answer')
        session_id = request.POST.get('session_id')

        question = Question.objects.get(id=question_id)
        is_correct = question.is_correct(answer)

        # Create or get anonymous user for non-authenticated users
        if not request.user.is_authenticated:
            from .models import CustomUser
            user, created = CustomUser.objects.get_or_create(
                username='anonymous',
                defaults={'email': 'anonymous@example.com'}
            )
        else:
            user = request.user

        # Update player score
        score, created = PlayerScore.objects.get_or_create(
            player=user,
            session_id=session_id,
            defaults={'score': 0, 'correct_answers': 0, 'total_answers': 0}
        )

        score.total_answers += 1
        if is_correct:
            score.correct_answers += 1
            score.score += 1

        score.save()

        # Advance to next question and prepare minimal response (do NOT reveal correctness/explanation here)
        session = QuizSession.objects.get(id=session_id)
        next_q = session.next_question()
        session.save()

        # Build a minimal acknowledgement; we will reveal details only at the end of the session
        response = {
            'status': 'ok',
            'score': score.score
        }

        # If there is no next question, finalize session and return summary including per-question keys
        if next_q is None:
            session.end_session()
            # Build per-question summary (so client can reveal incorrect answers and explanations at the end)
            per_question = []
            for sq in session.sessionquestion_set.order_by('order'):
                q = sq.question
                # determine correct index if possible
                correct_idx = None
                if isinstance(q.correct_answer, int):
                    correct_idx = q.correct_answer
                elif isinstance(q.correct_answer, str) and q.correct_answer.isdigit():
                    try:
                        correct_idx = int(q.correct_answer)
                    except Exception:
                        correct_idx = None

                per_question.append({
                    'question_id': q.id,
                    'question_text': q.question_text,
                    'options': q.options,
                    'correct_index': correct_idx,
                    'explanation': q.explanation or ''
                })

            response['session_finished'] = True
            response['final_summary'] = {
                'total_questions': score.total_answers,
                'correct_answers': score.correct_answers,
                'incorrect_answers': score.total_answers - score.correct_answers,
                'score': score.score,
                'accuracy': score.accuracy,
                'per_question_summary': per_question
            }

        return JsonResponse(response)

    return JsonResponse({'error': 'Invalid request'}, status=400)

def submit_code(request):
    """API endpoint to submit code"""
    if request.method == 'POST':
        code = request.POST.get('code')
        language = request.POST.get('language', 'python')
        session_id = request.POST.get('session_id')

        result = run_code(code, language)

        if result is None:
            result = {
                'status': 'error',
                'error': 'Code execution failed',
                'time': 0,
                'output': ''
            }

        # Create a dummy user if not authenticated for demo purposes
        if not request.user.is_authenticated:
            from .models import CustomUser
            user, created = CustomUser.objects.get_or_create(
                username='anonymous',
                defaults={'email': 'anonymous@example.com'}
            )
        else:
            user = request.user

        # Get session and current question
        try:
            session = QuizSession.objects.get(id=session_id)
            question = session.get_current_question()
            if not question:
                return JsonResponse({'error': 'No current question available'}, status=400)
        except QuizSession.DoesNotExist:
            return JsonResponse({'error': 'Session not found'}, status=404)

        CodeSubmission.objects.create(
            player=user,
            session=session,
            question=question,
            code=code,
            language=language,
            status=result['status'],
            execution_time=result['time'],
            output=result['output'],
            error_message=result.get('error', '')
        )

        return JsonResponse(result)

    return JsonResponse({'error': 'Invalid request'}, status=400)

import random
import uuid
import json
from validators.blackbox_validator import validate_blackbox_payload

@csrf_exempt
def generate_quiz_session(request):
    """
    API endpoint to generate a complete quiz session with questions.
    Accepts JSON input and returns structured quiz data.
    """
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    # Validate incoming payload (GENERATE or EDIT) early to give clear errors
    try:
        valid, validation_error = validate_blackbox_payload(data)
    except Exception as e:
        return JsonResponse({'error': f'Validator error: {str(e)}'}, status=500)

    if not valid:
        return JsonResponse({'error': validation_error}, status=400)

    # Extract input parameters
    mode = data.get('mode', 'single')
    session_id = data.get('session_id', str(uuid.uuid4()))
    battle_id = data.get('battle_id') if mode == 'multiplayer' else None
    players = data.get('players', []) if mode == 'multiplayer' else []
    num_questions = data.get('num_questions', 5)
    topics = data.get('topics', [])
    difficulty = data.get('difficulty', 'mixed')
    format_type = data.get('format', 'mcq')
    mix = data.get('mix', {'mcq_percent': 80, 'coding_percent': 20})
    time_per_question = data.get('time_per_question_seconds', 30)
    seed = data.get('seed')

    # Set up random seed for reproducibility
    if seed is not None:
        random.seed(seed)
    else:
        seed = random.randint(0, 1000000)
        random.seed(seed)

    # Generate questions based on format
    questions = []
    if format_type == 'mcq':
        questions = generate_mcq_questions(num_questions, topics, difficulty, time_per_question)
    elif format_type == 'coding':
        questions = generate_coding_questions(num_questions, topics, difficulty, time_per_question)
    elif format_type == 'mixed':
        mcq_count = int(num_questions * (mix.get('mcq_percent', 80) / 100))
        coding_count = num_questions - mcq_count
        mcq_questions = generate_mcq_questions(mcq_count, topics, difficulty, time_per_question)
        coding_questions = generate_coding_questions(coding_count, topics, difficulty, time_per_question)
        questions = mcq_questions + coding_questions
        random.shuffle(questions)  # Shuffle to mix MCQ and coding

    # Scoring rules
    scoring_rules = {
        "base_points_correct": 10,
        "time_bonus_per_second": 1,
        "penalty_incorrect": 0
    }

    # Build response
    response = {
        "mode": mode,
        "session_id": session_id,
        "battle_id": battle_id,
        "seed_used": seed,
        "scoring_rules": scoring_rules,
        "questions": questions,
        "final_instructions": "After answering all questions, review your performance and explanations.",
        "per_question_feedback_template": {
            "q_id": "string",
            "user_answer": "string or code",
            "is_correct": True,
            "explanation": "reason why",
            "suggestion": "short tip"
        },
        "final_summary_template": {
            "session_id": session_id,
            "total_questions": num_questions,
            "correct_answers": 0,
            "incorrect_answers": 0,
            "score": 0,
            "per_question_summary": [],
            "overall_advice": "Keep practicing to improve your skills!"
        }
    }

    # For multiplayer, remove hidden_answer from payload
    if mode == 'multiplayer':
        for question in response['questions']:
            if 'hidden_answer' in question:
                del question['hidden_answer']

    return JsonResponse(response)

def generate_mcq_questions(count, topics, difficulty, time_limit):
    """Generate MCQ questions"""
    questions = []

    # Topic filtering
    available_questions = []
    if topics and len(topics) > 0 and topics != ['']:
        # Filter by topics if specified
        for q in get_all_mcq_questions():
            if any(topic.lower() in q.get('category', '').lower() for topic in topics):
                available_questions.append(q)
    else:
        available_questions = get_all_mcq_questions()

    # Difficulty filtering
    if difficulty != 'mixed':
        available_questions = [q for q in available_questions if q.get('difficulty') == difficulty]

    # Select questions
    selected_questions = random.sample(available_questions, min(count, len(available_questions)))

    for i, q_data in enumerate(selected_questions):
        opts = q_data.get('options', []) or []
        # build option ids dynamically in case some questions have !=4 options
        option_ids = [chr(65 + idx) for idx in range(len(opts))]

        # normalize correct answer to an index if possible
        correct_idx = q_data.get('correct_answer', None)
        if isinstance(correct_idx, str):
            if correct_idx.isdigit():
                try:
                    correct_idx = int(correct_idx)
                except Exception:
                    correct_idx = None
            elif len(correct_idx) == 1 and correct_idx.isalpha():
                correct_idx = ord(correct_idx.upper()) - 65
            else:
                correct_idx = None

        # ensure integer index or None
        if isinstance(correct_idx, (int,)):
            try:
                # keep within bounds
                if correct_idx < 0 or correct_idx >= len(opts):
                    correct_idx = None
            except Exception:
                correct_idx = None

        question = {
            "q_id": f"mcq_{uuid.uuid4().hex[:8]}",
            "type": "mcq",
            "topic": q_data.get('category', 'General'),
            "difficulty": q_data.get('difficulty', 'medium'),
            "time_limit_seconds": time_limit,
            "payload": {
                "prompt": q_data.get('question_text'),
                "options": opts,
                "option_ids": option_ids,
            },
            "reveal_after_submission": True,
            "hidden_answer": {
                "correct_option_id": (chr(65 + correct_idx) if isinstance(correct_idx, int) else None),
                "explanation": q_data.get('explanation', 'No explanation available.')
            }
        }
        questions.append(question)

    return questions

def generate_coding_questions(count, topics, difficulty, time_limit):
    """Generate coding questions"""
    questions = []

    # Get available coding questions
    available_questions = get_all_coding_questions()

    # Topic filtering
    if topics and len(topics) > 0 and topics != ['']:
        available_questions = [q for q in available_questions
                             if any(topic.lower() in q.get('topic', '').lower() for topic in topics)]

    # Difficulty filtering
    if difficulty != 'mixed':
        available_questions = [q for q in available_questions if q.get('difficulty') == difficulty]

    # Select questions
    selected_questions = random.sample(available_questions, min(count, len(available_questions)))

    for i, q_data in enumerate(selected_questions):
        question = {
            "q_id": f"coding_{uuid.uuid4().hex[:8]}",
            "type": "coding",
            "topic": q_data.get('topic', 'Programming'),
            "difficulty": q_data.get('difficulty', 'medium'),
            "time_limit_seconds": time_limit,
            "payload": {
                "description": q_data['description'],
                "input_description": q_data.get('input_description', ''),
                "output_description": q_data.get('output_description', ''),
                "constraints": q_data.get('constraints', ''),
                "function_signature": q_data.get('function_signature'),
                "allowed_languages": q_data.get('allowed_languages', ["python", "javascript"]),
                "sample_tests": q_data.get('sample_tests', [])
            },
            "reveal_after_submission": True,
            "hidden_answer": {
                "reference_solution_notes": q_data.get('reference_solution_notes', ''),
                "canonical_tests": q_data.get('canonical_tests', []),
                "hidden_tests": q_data.get('hidden_tests', [])
            }
        }
        questions.append(question)

    return questions

def get_all_mcq_questions():
    """Get all available MCQ questions (fallback + AI generated)"""
    fallback_questions = [
        {
            'question_text': 'What is Python?',
            'options': ['A programming language', 'A snake', 'A database', 'A web framework'],
            'correct_answer': 0,
            'explanation': 'Python is a high-level programming language.',
            'category': 'Programming',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What does HTML stand for?',
            'options': ['HyperText Markup Language', 'High Tech Modern Language', 'Home Tool Markup Language', 'Hyperlink and Text Markup Language'],
            'correct_answer': 0,
            'explanation': 'HTML stands for HyperText Markup Language, the standard markup language for creating web pages.',
            'category': 'Web Development',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is the time complexity of binary search?',
            'options': ['O(1)', 'O(log n)', 'O(n)', 'O(n²)'],
            'correct_answer': 1,
            'explanation': 'Binary search has a time complexity of O(log n) because it divides the search space in half with each comparison.',
            'category': 'Algorithms',
            'difficulty': 'medium'
        },
        {
            'question_text': 'Which of the following is NOT a programming paradigm?',
            'options': ['Object-oriented', 'Functional', 'Procedural', 'Database'],
            'correct_answer': 3,
            'explanation': 'Database is not a programming paradigm; it is a data storage system. The others are programming paradigms.',
            'category': 'Programming Concepts',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What does the "git commit" command do?',
            'options': ['Upload code to GitHub', 'Save changes to the local repository', 'Merge branches', 'Create a new branch'],
            'correct_answer': 1,
            'explanation': 'The "git commit" command saves changes to the local Git repository, creating a snapshot of the current state.',
            'category': 'Version Control',
            'difficulty': 'easy'
        }
    ]

    # Try to get questions from database
    try:
        from .models import Question
        db_questions = Question.objects.filter(question_type='multiple_choice')
        for q in db_questions:
            fallback_questions.append({
                'question_text': q.question_text,
                'options': q.options,
                'correct_answer': q.correct_answer,
                'explanation': q.explanation or 'No explanation available.',
                'category': q.category or 'General',
                'difficulty': q.difficulty
            })
    except:
        pass

    return fallback_questions

def get_all_coding_questions():
    """Get all available coding questions"""
    coding_questions = [
        {
            'description': 'Write a function that reverses a string.',
            'input_description': 'A string s',
            'output_description': 'The reversed string',
            'constraints': '1 <= len(s) <= 1000',
            'function_signature': 'def reverse_string(s: str) -> str:',
            'allowed_languages': ['python', 'javascript'],
            'topic': 'String Manipulation',
            'difficulty': 'easy',
            'sample_tests': [
                {'input': '"hello"', 'expected_output': '"olleh"'},
                {'input': '"world"', 'expected_output': '"dlrow"'}
            ],
            'canonical_tests': [
                {'input': '"hello"', 'expected_output': '"olleh"'},
                {'input': '"world"', 'expected_output': '"dlrow"'},
                {'input': '"a"', 'expected_output': '"a"'}
            ],
            'hidden_tests': [
                {'input': '"racecar"', 'expected_output': '"racecar"'},
                {'input': '"12345"', 'expected_output': '"54321"'}
            ],
            'reference_solution_notes': 'Use string slicing with [::-1] in Python or a loop to reverse characters.'
        },
        {
            'description': 'Write a function that checks if a number is prime.',
            'input_description': 'An integer n',
            'output_description': 'True if prime, False otherwise',
            'constraints': '1 <= n <= 100000',
            'function_signature': 'def is_prime(n: int) -> bool:',
            'allowed_languages': ['python', 'javascript'],
            'topic': 'Mathematics',
            'difficulty': 'medium',
            'sample_tests': [
                {'input': '7', 'expected_output': 'True'},
                {'input': '10', 'expected_output': 'False'}
            ],
            'canonical_tests': [
                {'input': '7', 'expected_output': 'True'},
                {'input': '10', 'expected_output': 'False'},
                {'input': '2', 'expected_output': 'True'},
                {'input': '1', 'expected_output': 'False'}
            ],
            'hidden_tests': [
                {'input': '17', 'expected_output': 'True'},
                {'input': '25', 'expected_output': 'False'},
                {'input': '997', 'expected_output': 'True'}
            ],
            'reference_solution_notes': 'Check divisibility from 2 to sqrt(n). Handle edge cases for 1 and 2.'
        },
        {
            'description': 'Implement a function to find the maximum subarray sum.',
            'input_description': 'A list of integers nums',
            'output_description': 'The maximum sum of any contiguous subarray',
            'constraints': '1 <= len(nums) <= 10000, -10000 <= nums[i] <= 10000',
            'function_signature': 'def max_subarray_sum(nums: List[int]) -> int:',
            'allowed_languages': ['python', 'javascript'],
            'topic': 'Algorithms',
            'difficulty': 'hard',
            'sample_tests': [
                {'input': '[-2,1,-3,4,-1,2,1,-5,4]', 'expected_output': '6'},
                {'input': '[1]', 'expected_output': '1'}
            ],
            'canonical_tests': [
                {'input': '[-2,1,-3,4,-1,2,1,-5,4]', 'expected_output': '6'},
                {'input': '[1]', 'expected_output': '1'},
                {'input': '[-1]', 'expected_output': '-1'}
            ],
            'hidden_tests': [
                {'input': '[5,4,-1,7,8]', 'expected_output': '23'},
                {'input': '[-2,-1]', 'expected_output': '-1'}
            ],
            'reference_solution_notes': 'Use Kadane\'s algorithm to find the maximum subarray sum in O(n) time.'
        }
    ]

    return coding_questions

def generate_questions(count=5):
    """Generate multiple questions using fallback"""
    fallback_questions = [
        {
            'question_text': 'What is Python?',
            'options': ['A programming language', 'A snake', 'A database', 'A web framework'],
            'correct_answer': 0,
            'explanation': 'Python is a high-level programming language.',
            'category': 'Programming',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What does HTML stand for?',
            'options': ['HyperText Markup Language', 'High Tech Modern Language', 'Home Tool Markup Language', 'Hyperlink and Text Markup Language'],
            'correct_answer': 0,
            'explanation': 'HTML stands for HyperText Markup Language, the standard markup language for creating web pages.',
            'category': 'Web Development',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is the time complexity of binary search?',
            'options': ['O(1)', 'O(log n)', 'O(n)', 'O(n²)'],
            'correct_answer': 1,
            'explanation': 'Binary search has a time complexity of O(log n) because it divides the search space in half with each comparison.',
            'category': 'Algorithms',
            'difficulty': 'medium'
        },
        {
            'question_text': 'Which of the following is NOT a programming paradigm?',
            'options': ['Object-oriented', 'Functional', 'Procedural', 'Database'],
            'correct_answer': 3,
            'explanation': 'Database is not a programming paradigm; it is a data storage system. The others are programming paradigms.',
            'category': 'Programming Concepts',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is the purpose of the "git commit" command?',
            'options': ['To upload code to GitHub', 'To save changes to the local repository', 'To merge branches', 'To create a new branch'],
            'correct_answer': 1,
            'explanation': 'The "git commit" command saves changes to the local Git repository, creating a snapshot of the current state.',
            'category': 'Version Control',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is a variable in programming?',
            'options': ['A fixed value', 'A container for storing data', 'A type of loop', 'A function definition'],
            'correct_answer': 1,
            'explanation': 'A variable is a container that holds data values that can be changed during program execution.',
            'category': 'Programming',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What does CSS stand for?',
            'options': ['Computer Style Sheets', 'Cascading Style Sheets', 'Creative Style Sheets', 'Colorful Style Sheets'],
            'correct_answer': 1,
            'explanation': 'CSS stands for Cascading Style Sheets, used for describing the presentation of a document written in HTML.',
            'category': 'Web Development',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is the difference between == and === in JavaScript?',
            'options': ['No difference', '== compares values, === compares values and types', '=== compares values, == compares types', 'Both compare types only'],
            'correct_answer': 1,
            'explanation': '== performs type coercion before comparison, while === compares both value and type without coercion.',
            'category': 'JavaScript',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is recursion in programming?',
            'options': ['A loop structure', 'A function that calls itself', 'A data structure', 'A sorting algorithm'],
            'correct_answer': 1,
            'explanation': 'Recursion is a programming technique where a function calls itself to solve a problem by breaking it down into smaller instances.',
            'category': 'Programming Concepts',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is the purpose of the "git push" command?',
            'options': ['To download changes from remote', 'To upload local commits to remote repository', 'To merge branches', 'To create a new branch'],
            'correct_answer': 1,
            'explanation': 'The "git push" command uploads local repository content to a remote repository.',
            'category': 'Version Control',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is an API?',
            'options': ['Application Programming Interface', 'Advanced Programming Interface', 'Automated Programming Interface', 'Application Process Interface'],
            'correct_answer': 0,
            'explanation': 'API stands for Application Programming Interface, a set of rules and protocols for accessing a software application.',
            'category': 'Web Development',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is the time complexity of linear search?',
            'options': ['O(1)', 'O(log n)', 'O(n)', 'O(n²)'],
            'correct_answer': 2,
            'explanation': 'Linear search has a time complexity of O(n) because it may need to check every element in the worst case.',
            'category': 'Algorithms',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is inheritance in object-oriented programming?',
            'options': ['A way to create objects', 'A mechanism to reuse code by creating new classes from existing ones', 'A method to destroy objects', 'A type of variable'],
            'correct_answer': 1,
            'explanation': 'Inheritance allows a new class to inherit properties and methods from an existing class, promoting code reuse.',
            'category': 'Object-Oriented Programming',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What does SQL stand for?',
            'options': ['Simple Query Language', 'Structured Query Language', 'Standard Query Language', 'System Query Language'],
            'correct_answer': 1,
            'explanation': 'SQL stands for Structured Query Language, used for managing and manipulating relational databases.',
            'category': 'Databases',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is a closure in JavaScript?',
            'options': ['A way to close a function', 'A function that has access to variables in its outer scope', 'A method to end a loop', 'A type of error'],
            'correct_answer': 1,
            'explanation': 'A closure is a function that remembers and has access to variables from its lexical scope even when executed outside that scope.',
            'category': 'JavaScript',
            'difficulty': 'hard'
        },
        {
            'question_text': 'What is the purpose of the "git merge" command?',
            'options': ['To create a new branch', 'To combine changes from different branches', 'To delete a branch', 'To rename a branch'],
            'correct_answer': 1,
            'explanation': 'The "git merge" command combines changes from different branches into the current branch.',
            'category': 'Version Control',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is polymorphism in programming?',
            'options': ['Multiple forms of the same operation', 'Multiple variables in one function', 'Multiple classes in one file', 'Multiple methods with same name'],
            'correct_answer': 0,
            'explanation': 'Polymorphism allows objects of different classes to be treated as objects of a common superclass, enabling different behaviors.',
            'category': 'Object-Oriented Programming',
            'difficulty': 'hard'
        },
        {
            'question_text': 'What is the difference between a list and a tuple in Python?',
            'options': ['No difference', 'Lists are mutable, tuples are immutable', 'Tuples are mutable, lists are immutable', 'Lists are faster than tuples'],
            'correct_answer': 1,
            'explanation': 'Lists are mutable (can be changed), while tuples are immutable (cannot be changed after creation).',
            'category': 'Python',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is the purpose of the "try-except" block in Python?',
            'options': ['To create loops', 'To handle exceptions/errors', 'To define functions', 'To import modules'],
            'correct_answer': 1,
            'explanation': 'The try-except block is used to catch and handle exceptions that may occur during program execution.',
            'category': 'Python',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is Big O notation used for?',
            'options': ['Measuring code execution time', 'Describing algorithm complexity', 'Counting lines of code', 'Measuring memory usage'],
            'correct_answer': 1,
            'explanation': 'Big O notation is used to describe the upper bound of an algorithm\'s time or space complexity.',
            'category': 'Algorithms',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is a framework in programming?',
            'options': ['A type of database', 'A pre-written code structure', 'A programming language', 'A version control system'],
            'correct_answer': 1,
            'explanation': 'A framework is a pre-written code structure that provides a foundation for developing software applications.',
            'category': 'Programming Concepts',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What does IDE stand for?',
            'options': ['Integrated Development Environment', 'Internet Data Exchange', 'Interactive Design Editor', 'Internal Database Engine'],
            'correct_answer': 0,
            'explanation': 'IDE stands for Integrated Development Environment, a software application that provides comprehensive facilities for software development.',
            'category': 'Tools',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is the purpose of the "git clone" command?',
            'options': ['To create a new repository', 'To copy a repository from remote to local', 'To delete a repository', 'To merge repositories'],
            'correct_answer': 1,
            'explanation': 'The "git clone" command creates a copy of an existing repository.',
            'category': 'Version Control',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is encapsulation in object-oriented programming?',
            'options': ['Hiding internal details', 'Creating multiple objects', 'Inheriting from multiple classes', 'Overriding methods'],
            'correct_answer': 0,
            'explanation': 'Encapsulation is the bundling of data and methods that operate on that data within a single unit, hiding internal details.',
            'category': 'Object-Oriented Programming',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is the difference between a compiler and an interpreter?',
            'options': ['No difference', 'Compiler translates all code at once, interpreter translates line by line', 'Interpreter is faster', 'Compiler is for web development only'],
            'correct_answer': 1,
            'explanation': 'A compiler translates the entire program at once, while an interpreter translates and executes code line by line.',
            'category': 'Programming Concepts',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is a database index?',
            'options': ['A type of database', 'A data structure to improve query performance', 'A backup of the database', 'A database user'],
            'correct_answer': 1,
            'explanation': 'A database index is a data structure that improves the speed of data retrieval operations on a database table.',
            'category': 'Databases',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What does MVC stand for in web development?',
            'options': ['Model View Controller', 'Multiple View Components', 'Main Virtual Container', 'Managed Version Control'],
            'correct_answer': 0,
            'explanation': 'MVC stands for Model-View-Controller, a design pattern commonly used in web development.',
            'category': 'Web Development',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is the purpose of the "break" statement in loops?',
            'options': ['To start a loop', 'To exit a loop prematurely', 'To skip an iteration', 'To restart a loop'],
            'correct_answer': 1,
            'explanation': 'The "break" statement is used to exit a loop before it has completed all its iterations.',
            'category': 'Programming',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is a REST API?',
            'options': ['A type of database', 'An architectural style for web services', 'A programming language', 'A version control system'],
            'correct_answer': 1,
            'explanation': 'REST (Representational State Transfer) is an architectural style for designing networked applications.',
            'category': 'Web Development',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is the time complexity of quicksort in the average case?',
            'options': ['O(1)', 'O(log n)', 'O(n)', 'O(n log n)'],
            'correct_answer': 3,
            'explanation': 'Quicksort has an average time complexity of O(n log n), making it efficient for large datasets.',
            'category': 'Algorithms',
            'difficulty': 'hard'
        },
        {
            'question_text': 'What is a lambda function in Python?',
            'options': ['A type of loop', 'An anonymous function', 'A built-in function', 'A recursive function'],
            'correct_answer': 1,
            'explanation': 'A lambda function is a small anonymous function defined with the lambda keyword.',
            'category': 'Python',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is the purpose of the "finally" block in try-except?',
            'options': ['To handle exceptions', 'To execute code regardless of exceptions', 'To raise exceptions', 'To ignore exceptions'],
            'correct_answer': 1,
            'explanation': 'The "finally" block executes code regardless of whether an exception was raised or not.',
            'category': 'Python',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is a primary key in a database?',
            'options': ['The main database user', 'A unique identifier for a record', 'The first column in a table', 'A type of index'],
            'correct_answer': 1,
            'explanation': 'A primary key is a unique identifier for each record in a database table.',
            'category': 'Databases',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What does DOM stand for in JavaScript?',
            'options': ['Document Object Model', 'Dynamic Object Management', 'Data Output Method', 'Digital Object Module'],
            'correct_answer': 0,
            'explanation': 'DOM stands for Document Object Model, a programming interface for HTML and XML documents.',
            'category': 'JavaScript',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is the purpose of the "git pull" command?',
            'options': ['To push changes to remote', 'To fetch and merge changes from remote', 'To create a new branch', 'To delete a branch'],
            'correct_answer': 1,
            'explanation': 'The "git pull" command fetches changes from a remote repository and merges them into the current branch.',
            'category': 'Version Control',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is abstraction in programming?',
            'options': ['Writing detailed code', 'Hiding complex implementation details', 'Creating multiple copies', 'Using only basic operations'],
            'correct_answer': 1,
            'explanation': 'Abstraction is the process of hiding complex implementation details and showing only the necessary features.',
            'category': 'Programming Concepts',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is the difference between HTTP and HTTPS?',
            'options': ['No difference', 'HTTPS is secure with encryption', 'HTTP is faster', 'HTTPS is only for images'],
            'correct_answer': 1,
            'explanation': 'HTTPS is the secure version of HTTP that uses encryption to protect data transmission.',
            'category': 'Web Development',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is a stack data structure?',
            'options': ['A type of database', 'LIFO (Last In, First Out) structure', 'A sorting algorithm', 'A type of loop'],
            'correct_answer': 1,
            'explanation': 'A stack is a linear data structure that follows the LIFO (Last In, First Out) principle.',
            'category': 'Data Structures',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is the purpose of the "continue" statement?',
            'options': ['To exit a loop', 'To skip current iteration and continue', 'To restart a loop', 'To end a program'],
            'correct_answer': 1,
            'explanation': 'The "continue" statement skips the current iteration of a loop and continues with the next iteration.',
            'category': 'Programming',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is a foreign key in a database?',
            'options': ['A key from another country', 'A field that references a primary key in another table', 'The main key of a table', 'A backup key'],
            'correct_answer': 1,
            'explanation': 'A foreign key is a field in one table that refers to the primary key in another table.',
            'category': 'Databases',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is event bubbling in JavaScript?',
            'options': ['Creating bubbles on screen', 'Event propagation from child to parent elements', 'A type of loop', 'Error handling'],
            'correct_answer': 1,
            'explanation': 'Event bubbling is the process where an event propagates from the target element up through its ancestors.',
            'category': 'JavaScript',
            'difficulty': 'hard'
        },
        {
            'question_text': 'What is the time complexity of bubble sort?',
            'options': ['O(1)', 'O(log n)', 'O(n)', 'O(n²)'],
            'correct_answer': 3,
            'explanation': 'Bubble sort has a time complexity of O(n²) in the worst and average cases.',
            'category': 'Algorithms',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is a queue data structure?',
            'options': ['A type of database', 'FIFO (First In, First Out) structure', 'A sorting algorithm', 'A type of variable'],
            'correct_answer': 1,
            'explanation': 'A queue is a linear data structure that follows the FIFO (First In, First Out) principle.',
            'category': 'Data Structures',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is the purpose of the "pass" statement in Python?',
            'options': ['To exit a function', 'To do nothing (placeholder)', 'To raise an exception', 'To import modules'],
            'correct_answer': 1,
            'explanation': 'The "pass" statement is a null operation used as a placeholder when no action is required.',
            'category': 'Python',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is normalization in databases?',
            'options': ['Making data smaller', 'Organizing data to reduce redundancy', 'Encrypting data', 'Backing up data'],
            'correct_answer': 1,
            'explanation': 'Database normalization is the process of organizing data to minimize redundancy and improve data integrity.',
            'category': 'Databases',
            'difficulty': 'hard'
        },
        {
            'question_text': 'What is a callback function in JavaScript?',
            'options': ['A function that calls itself', 'A function passed as an argument to another function', 'A built-in function', 'A recursive function'],
            'correct_answer': 1,
            'explanation': 'A callback function is a function that is passed as an argument to another function and executed later.',
            'category': 'JavaScript',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is the purpose of the "git branch" command?',
            'options': ['To delete files', 'To create and manage branches', 'To merge files', 'To clone repositories'],
            'correct_answer': 1,
            'explanation': 'The "git branch" command is used to create, list, and manage branches in a Git repository.',
            'category': 'Version Control',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is method overriding in OOP?',
            'options': ['Creating new methods', 'Redefining a method in a subclass', 'Hiding methods', 'Deleting methods'],
            'correct_answer': 1,
            'explanation': 'Method overriding allows a subclass to provide a specific implementation of a method already defined in its superclass.',
            'category': 'Object-Oriented Programming',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is the difference between a class and an object?',
            'options': ['No difference', 'Class is a blueprint, object is an instance', 'Object is a blueprint, class is an instance', 'Both are the same'],
            'correct_answer': 1,
            'explanation': 'A class is a blueprint or template for creating objects, while an object is an instance of a class.',
            'category': 'Object-Oriented Programming',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is a linked list?',
            'options': ['A type of database', 'A linear data structure with nodes', 'A sorting algorithm', 'A programming language'],
            'correct_answer': 1,
            'explanation': 'A linked list is a linear data structure where each element (node) contains data and a reference to the next node.',
            'category': 'Data Structures',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is the purpose of the "return" statement?',
            'options': ['To exit a program', 'To send a value back from a function', 'To print output', 'To declare variables'],
            'correct_answer': 1,
            'explanation': 'The "return" statement is used to exit a function and optionally return a value to the caller.',
            'category': 'Programming',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is a binary tree?',
            'options': ['A tree with two leaves', 'A tree data structure with at most two children per node', 'A type of algorithm', 'A database structure'],
            'correct_answer': 1,
            'explanation': 'A binary tree is a tree data structure in which each node has at most two children, referred to as the left and right child.',
            'category': 'Data Structures',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is the time complexity of merge sort?',
            'options': ['O(1)', 'O(log n)', 'O(n)', 'O(n log n)'],
            'correct_answer': 3,
            'explanation': 'Merge sort has a time complexity of O(n log n) in all cases (worst, average, and best).',
            'category': 'Algorithms',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is a constructor in OOP?',
            'options': ['A method to destroy objects', 'A special method called when an object is created', 'A method to copy objects', 'A method to compare objects'],
            'correct_answer': 1,
            'explanation': 'A constructor is a special method that is automatically called when an object of a class is instantiated.',
            'category': 'Object-Oriented Programming',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is the purpose of the "elif" statement in Python?',
            'options': ['To create loops', 'To handle multiple conditions in if statements', 'To define functions', 'To import modules'],
            'correct_answer': 1,
            'explanation': 'The "elif" statement allows checking multiple conditions in sequence, providing an alternative to nested if statements.',
            'category': 'Python',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is a hash table?',
            'options': ['A type of database', 'A data structure that maps keys to values', 'A sorting algorithm', 'A type of tree'],
            'correct_answer': 1,
            'explanation': 'A hash table is a data structure that implements an associative array, mapping keys to values using a hash function.',
            'category': 'Data Structures',
            'difficulty': 'hard'
        },
        {
            'question_text': 'What is the difference between GET and POST HTTP methods?',
            'options': ['No difference', 'GET requests data, POST submits data', 'POST is faster', 'GET is more secure'],
            'correct_answer': 1,
            'explanation': 'GET is used to request data from a server, while POST is used to submit data to be processed.',
            'category': 'Web Development',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is recursion depth?',
            'options': ['How deep a function calls itself', 'The number of parameters in a function', 'The length of a function name', 'The number of return statements'],
            'correct_answer': 0,
            'explanation': 'Recursion depth refers to how many times a function calls itself before reaching the base case.',
            'category': 'Programming Concepts',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is a binary search tree?',
            'options': ['A tree with binary data', 'A binary tree where left child < parent < right child', 'A tree for searching files', 'A type of database'],
            'correct_answer': 1,
            'explanation': 'A binary search tree is a binary tree where each node has a key greater than all keys in its left subtree and less than all keys in its right subtree.',
            'category': 'Data Structures',
            'difficulty': 'hard'
        },
        {
            'question_text': 'What is the purpose of the "super()" function in Python?',
            'options': ['To create supercomputers', 'To call methods from parent class', 'To create global variables', 'To handle exceptions'],
            'correct_answer': 1,
            'explanation': 'The "super()" function is used to call methods from a parent class in inheritance.',
            'category': 'Python',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is a graph data structure?',
            'options': ['A visual representation of data', 'A collection of nodes connected by edges', 'A type of chart', 'A database table'],
            'correct_answer': 1,
            'explanation': 'A graph is a data structure consisting of a set of nodes (vertices) connected by edges.',
            'category': 'Data Structures',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is the time complexity of accessing an element in an array?',
            'options': ['O(1)', 'O(log n)', 'O(n)', 'O(n²)'],
            'correct_answer': 0,
            'explanation': 'Accessing an element in an array by index has O(1) time complexity.',
            'category': 'Data Structures',
            'difficulty': 'easy'
        },
        {
            'question_text': 'What is method overloading in OOP?',
            'options': ['Having multiple methods with the same name but different parameters', 'Overriding parent methods', 'Creating too many methods', 'Deleting methods'],
            'correct_answer': 0,
            'explanation': 'Method overloading allows multiple methods with the same name but different parameter lists in the same class.',
            'category': 'Object-Oriented Programming',
            'difficulty': 'medium'
        },
        {
            'question_text': 'What is the purpose of the "async" keyword in JavaScript?',
            'options': ['To make functions synchronous', 'To define asynchronous functions', 'To create loops', 'To handle errors'],
            'correct_answer': 1,
            'explanation': 'The "async" keyword is used to define asynchronous functions that return promises.',
            'category': 'JavaScript',
            'difficulty': 'hard'
        },
        {
            'question_text': 'What is a heap data structure?',
            'options': ['A memory management system', 'A specialized tree-based structure', 'A type of database', 'A sorting algorithm'],
            'correct_answer': 1,
            'explanation': 'A heap is a specialized tree-based data structure that satisfies the heap property, where each node is greater than or equal to its children.',
            'category': 'Data Structures',
            'difficulty': 'medium'
        }
    ]

    # Try to use Gemini API first
    if genai:
        try:
            questions = []
            for _ in range(count):
                model = genai.GenerativeModel('gemini-pro')
                prompt = "Generate a multiple choice quiz question about programming or computer science. Return in JSON format with keys: question_text, options (array of 4 strings), correct_answer (index 0-3), explanation, category, difficulty (easy/medium/hard)"

                response = model.generate_content(prompt)
                question_data = json.loads(response.text)
                questions.append(question_data)

            return questions
        except Exception as e:
            print(f"Gemini API failed: {e}")

    # Fallback to static questions
    if len(fallback_questions) >= count:
        return random.sample(fallback_questions, count)
    else:
        return fallback_questions


def get_next_question(request, session_id):
    """Get the next question for a session"""
    try:
        session = QuizSession.objects.get(id=session_id)
        question = session.get_current_question()

        if question:
            # Do NOT expose correct_answer to the client-side. Return only data needed to render the question.
            return JsonResponse({
                'id': question.id,
                'question_text': question.question_text,
                'options': question.options,
                'time_limit': session.time_limit,
                'difficulty': question.difficulty,
                'category': question.category
            })
        else:
            return JsonResponse({'error': 'No more questions available'})

    except QuizSession.DoesNotExist:
        return JsonResponse({'error': 'Session not found'}, status=404)
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)

def run_code(code, language='python'):
    """Run code and return result"""
    start_time = time.time()

    try:
        if language == 'python':
            # Simple execution for demo
            result = subprocess.run(
                ['python', '-c', code],
                capture_output=True,
                text=True,
                timeout=10
            )

            execution_time = time.time() - start_time

            if result.returncode == 0:
                return {
                    'status': 'success',
                    'output': result.stdout.strip() if result.stdout else 'No output',
                    'time': execution_time
                }
            else:
                return {
                    'status': 'error',
                    'error': result.stderr.strip() if result.stderr else 'Unknown error',
                    'time': execution_time
                }

        elif language == 'javascript':
            # For JavaScript, we need Node.js
            try:
                result = subprocess.run(
                    ['node', '-e', code],
                    capture_output=True,
                    text=True,
                    timeout=10
                )

                execution_time = time.time() - start_time

                if result.returncode == 0:
                    return {
                        'status': 'success',
                        'output': result.stdout.strip() if result.stdout else 'No output',
                        'time': execution_time
                    }
                else:
                    return {
                        'status': 'error',
                        'error': result.stderr.strip() if result.stderr else 'Unknown error',
                        'time': execution_time
                    }
            except FileNotFoundError:
                return {
                    'status': 'error',
                    'error': 'Node.js is not installed. Please install Node.js to run JavaScript code.',
                    'time': time.time() - start_time
                }

    except subprocess.TimeoutExpired:
        return {
            'status': 'timeout',
            'error': 'Code execution timed out (10 seconds limit)',
            'time': time.time() - start_time
        }
    except Exception as e:
        return {
            'status': 'error',
            'error': f'Execution error: {str(e)}',
            'time': time.time() - start_time
        }
