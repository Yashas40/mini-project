import requests
import json

# Test home page
print("Testing home page...")
r = requests.get('http://127.0.0.1:8000/')
print(f"Status: {r.status_code}")

# Test multiplayer page
print("\nTesting multiplayer page...")
r = requests.get('http://127.0.0.1:8000/multiplayer/')
print(f"Status: {r.status_code}")

# Test coding battle page
print("\nTesting coding battle page...")
r = requests.get('http://127.0.0.1:8000/coding-battle/')
print(f"Status: {r.status_code}")

# Test single player page (should fail due to template issues)
print("\nTesting single player page...")
r = requests.get('http://127.0.0.1:8000/single-player/')
print(f"Status: {r.status_code}")
if r.status_code != 200:
    print(f"Error: {r.text[:200]}")

# Test code submission with CSRF token
print("\nTesting code submission...")
# First get the page to get CSRF token
r = requests.get('http://127.0.0.1:8000/coding-battle/')
csrf_token = None
if 'csrfmiddlewaretoken' in r.text:
    # Extract CSRF token from the form
    import re
    match = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', r.text)
    if match:
        csrf_token = match.group(1)

if csrf_token:
    data = {
        'code': 'print("Hello World")',
        'language': 'python',
        'session_id': '1',
        'csrfmiddlewaretoken': csrf_token
    }
    headers = {
        'Referer': 'http://127.0.0.1:8000/coding-battle/',
        'Cookie': r.headers.get('set-cookie', '')
    }
    r = requests.post('http://127.0.0.1:8000/submit-code/', data=data, headers=headers)
    print(f"Status: {r.status_code}")
    try:
        print(f"Response: {r.json()}")
    except:
        print(f"Response: {r.text[:200]}")
else:
    print("Could not extract CSRF token")

print("\nTesting complete!")
