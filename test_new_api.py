import requests
import json

# Test the new API endpoint
url = 'http://127.0.0.1:8000/generate-quiz-session/'

# Test 1: Single player MCQ
print("=== Test 1: Single Player MCQ ===")
data = {
    'mode': 'single',
    'num_questions': 3,
    'format': 'mcq',
    'difficulty': 'easy',
    'topics': ['Programming'],
    'time_per_question_seconds': 30
}

response = requests.post(url, json=data)
print(f'Status: {response.status_code}')
if response.status_code == 200:
    result = response.json()
    print('Success! Response structure:')
    print(f'Mode: {result.get("mode")}')
    print(f'Session ID: {result.get("session_id")}')
    print(f'Number of questions: {len(result.get("questions", []))}')
    if result.get("questions"):
        q = result["questions"][0]
        print(f'First question type: {q.get("type")}')
        print(f'First question has hidden_answer: {"hidden_answer" in q}')
        print(f'Question structure: {list(q.keys())}')
else:
    print(f'Error: {response.text}')

print("\n=== Test 2: Multiplayer MCQ ===")
data = {
    'mode': 'multiplayer',
    'num_questions': 2,
    'format': 'mcq',
    'difficulty': 'medium',
    'topics': ['Algorithms'],
    'time_per_question_seconds': 45
}

response = requests.post(url, json=data)
print(f'Status: {response.status_code}')
if response.status_code == 200:
    result = response.json()
    print('Success!')
    print(f'Mode: {result.get("mode")}')
    if result.get("questions"):
        q = result["questions"][0]
        print(f'First question has hidden_answer: {"hidden_answer" in q}')
else:
    print(f'Error: {response.text}')

print("\n=== Test 3: Coding Questions ===")
data = {
    'mode': 'single',
    'num_questions': 1,
    'format': 'coding',
    'difficulty': 'easy',
    'topics': ['String Manipulation'],
    'time_per_question_seconds': 60
}

response = requests.post(url, json=data)
print(f'Status: {response.status_code}')
if response.status_code == 200:
    result = response.json()
    print('Success!')
    if result.get("questions"):
        q = result["questions"][0]
        print(f'Question type: {q.get("type")}')
        print(f'Has payload: {"payload" in q}')
        print(f'Has hidden_answer: {"hidden_answer" in q}')
        if "payload" in q:
            print(f'Payload keys: {list(q["payload"].keys())}')
else:
    print(f'Error: {response.text}')

print("\n=== Test 4: Mixed Format ===")
data = {
    'mode': 'single',
    'num_questions': 4,
    'format': 'mixed',
    'mix': {'mcq_percent': 50, 'coding_percent': 50},
    'difficulty': 'mixed',
    'time_per_question_seconds': 30
}

response = requests.post(url, json=data)
print(f'Status: {response.status_code}')
if response.status_code == 200:
    result = response.json()
    print('Success!')
    print(f'Total questions: {len(result.get("questions", []))}')
    types = [q.get("type") for q in result.get("questions", [])]
    print(f'Question types: {types}')
else:
    print(f'Error: {response.text}')

print("\nTesting complete!")
